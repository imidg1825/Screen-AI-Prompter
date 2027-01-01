"""Local tests: key handling, stream parsing, and no secret leakage. Uses a fake key only."""

from __future__ import annotations

import fnmatch
import io
import json
import ssl
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import groq_stand as stand
from groq_stand import (
    MODEL,
    SERIES_PROMPTS,
    SHORT_SYSTEM,
    StandError,
    assert_no_secret,
    build_chat_payload,
    build_ssl_context,
    content_from_event,
    extract_api_key_from_file,
    load_api_key,
    parse_rate_limit_headers,
    parse_sse_events,
    redact,
    stream_chat,
    usage_from_event,
)

FAKE_KEY = "gsk_test_fake_key_do_not_leak_0123456789"
STAND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = STAND_DIR.parent.parent
GIGACHAT_PROMPTS = (
    "В Python аргументы функций передаются по значению или по ссылке? Объясни подвох.",
    "HTTP 200 означает, что бизнес-операция точно выполнена успешно?",
    "Если элемент Playwright виден на странице, означает ли это, что по нему уже можно кликнуть?",
    "Чем LEFT JOIN отличается от INNER JOIN и что произойдёт при фильтрации правой таблицы в WHERE?",
    "У нас есть RAG с поиском по документам. Почему он всё равно может выдавать неверные ответы?",
)
GIGACHAT_SYSTEM = (
    "Отвечай по-русски, сразу по существу, максимум 2–3 коротких предложения. "
    "Учитывай возможный подвох в вопросе"
)


def _docx_bytes(text: str) -> bytes:
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("[Content_Types].xml", "<Types></Types>")
    return buffer.getvalue()


def _gitignore_matches(name: str) -> bool:
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    patterns = []
    for raw in gitignore.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(line)
    for pattern in patterns:
        if fnmatch.fnmatch(name, pattern):
            return True
        if pattern.endswith("/") and fnmatch.fnmatch(name + "/", pattern):
            return True
    return False


class ExtractorTests(unittest.TestCase):
    def test_extracts_key_from_docx_without_printing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Groq ключ.docx"
            path.write_bytes(_docx_bytes(f"Groq API key: {FAKE_KEY}"))
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                key = extract_api_key_from_file(path)
            self.assertEqual(key, FAKE_KEY)
            self.assertNotIn(FAKE_KEY, stdout.getvalue())
            self.assertNotIn(FAKE_KEY, stderr.getvalue())

    def test_extracts_utf16_key_from_ole_like_bytes(self) -> None:
        blob = b"\xd0\xcf\x11\xe0" + FAKE_KEY.encode("utf-16le") + b"\x00\x00junk"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Groq ключ.doc"
            path.write_bytes(blob)
            key = extract_api_key_from_file(path)
            self.assertEqual(key, FAKE_KEY)

    def test_missing_file(self) -> None:
        with self.assertRaises(StandError) as ctx:
            extract_api_key_from_file(Path("missing-groq-key-file.docx"))
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_file_without_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.docx"
            path.write_bytes(_docx_bytes("no authorization material here"))
            with self.assertRaises(StandError):
                extract_api_key_from_file(path)

    def test_real_local_file_extracts_without_printing(self) -> None:
        present = [path for path in stand.KEY_FILE_CANDIDATES if path.is_file()]
        if not present:
            self.skipTest("local Groq key file is absent")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            key = load_api_key()
        self.assertTrue(stand.looks_like_api_key(key))
        combined = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(key, combined)
        self.assertEqual(combined, "")


class RequestShapeTests(unittest.TestCase):
    def test_series_uses_same_five_questions_as_gigachat_ultra(self) -> None:
        self.assertEqual(SERIES_PROMPTS, GIGACHAT_PROMPTS)

    def test_short_system_prompt_matches_gigachat_ultra_series(self) -> None:
        self.assertEqual(SHORT_SYSTEM, GIGACHAT_SYSTEM)

    def test_payload_streams_oss_120b_with_low_reasoning(self) -> None:
        payload = build_chat_payload(GIGACHAT_PROMPTS[0])
        self.assertEqual(payload["model"], "openai/gpt-oss-120b")
        self.assertEqual(MODEL, "openai/gpt-oss-120b")
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["reasoning_effort"], "low")
        self.assertFalse(payload["include_reasoning"])
        roles = [item["role"] for item in payload["messages"]]
        self.assertEqual(roles, ["system", "user"])
        self.assertEqual(payload["messages"][0]["content"], GIGACHAT_SYSTEM)
        self.assertEqual(payload["messages"][1]["content"], GIGACHAT_PROMPTS[0])

    def test_first_meaningful_text_ignores_reasoning_deltas(self) -> None:
        reasoning_only = {
            "choices": [{"delta": {"reasoning": "hidden chain of thought"}}]
        }
        answer = {"choices": [{"delta": {"content": "Список изменяемый."}}]}
        self.assertEqual(content_from_event(reasoning_only), "")
        self.assertEqual(content_from_event(answer), "Список изменяемый.")


class StreamAndLimitTests(unittest.TestCase):
    def test_sse_parser_reads_content_and_done(self) -> None:
        events, rest = parse_sse_events(
            'data: {"choices":[{"delta":{"content":"Список"}}]}\n\n'
            "data: [DONE]\n\npartial"
        )
        self.assertEqual(rest, "partial")
        self.assertEqual(len(events), 2)
        self.assertIn("Список", events[0])
        self.assertEqual(events[1], "[DONE]")

    def test_usage_is_captured_when_present(self) -> None:
        usage = usage_from_event(
            {
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 8,
                    "total_tokens": 20,
                    "queue_time": 0.01,
                }
            }
        )
        self.assertEqual(usage["total_tokens"], 20)
        self.assertIsNone(usage_from_event({"choices": []}))

    def test_rate_limit_headers_are_captured_when_present(self) -> None:
        limits = parse_rate_limit_headers(
            {
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "95",
                "x-ratelimit-reset-requests": "2m59.56s",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7790",
                "x-ratelimit-reset-tokens": "7.66s",
                "retry-after": "2",
            }
        )
        self.assertEqual(limits["limit_requests_per_day"], 100)
        self.assertEqual(limits["remaining_requests_per_day"], 95)
        self.assertEqual(limits["limit_tokens_per_minute"], 8000)
        self.assertEqual(limits["remaining_tokens_per_minute"], 7790)
        self.assertEqual(limits["retry_after"], "2")

    def test_chat_http_error_keeps_status_and_hides_key(self) -> None:
        error = HTTPError(
            stand.CHAT_URL,
            401,
            "Unauthorized",
            hdrs=None,
            fp=io.BytesIO(f"bad key {FAKE_KEY} rejected".encode("utf-8")),
        )
        with patch("groq_stand.urlopen", side_effect=error):
            result = stream_chat(FAKE_KEY, prompt=GIGACHAT_PROMPTS[0])
        self.assertEqual(result.chat_status, 401)
        self.assertIsNotNone(result.error)
        self.assertNotIn(FAKE_KEY, result.error or "")
        self.assertNotIn(FAKE_KEY, result.answer)

    def test_chat_request_sends_descriptive_user_agent(self) -> None:
        captured: dict[str, str] = {}

        class FakeResponse:
            status = 200
            headers = {}

            def read(self, _size: int = -1) -> bytes:
                return b""

            def close(self) -> None:
                return None

        def fake_urlopen(request, context=None, timeout=None):
            captured["user_agent"] = request.get_header("User-agent") or ""
            return FakeResponse()

        with patch("groq_stand.urlopen", side_effect=fake_urlopen):
            stream_chat(FAKE_KEY, prompt=GIGACHAT_PROMPTS[0])
        user_agent = captured.get("user_agent") or ""
        self.assertTrue(user_agent)
        self.assertNotIn("Python-urllib", user_agent)
        self.assertIn("groq-test-stand", user_agent)

    def test_quota_error_is_not_retried_as_paid_upgrade(self) -> None:
        error = HTTPError(
            stand.CHAT_URL,
            429,
            "Too Many Requests",
            hdrs={"retry-after": "2"},
            fp=io.BytesIO(b'{"error":{"message":"Rate limit reached"}}'),
        )
        with patch("groq_stand.urlopen", side_effect=error) as mocked:
            result = stream_chat(FAKE_KEY, prompt=GIGACHAT_PROMPTS[0])
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(result.chat_status, 429)
        self.assertIn("429", result.error or "")


class LeakageAndIgnoreTests(unittest.TestCase):
    def test_redact_and_assert(self) -> None:
        text = f"Authorization: Bearer {FAKE_KEY}"
        cleaned = redact(text, [FAKE_KEY])
        self.assertNotIn(FAKE_KEY, cleaned)
        with self.assertRaises(StandError):
            assert_no_secret(text, [FAKE_KEY])

    def test_sources_do_not_contain_fake_or_live_key(self) -> None:
        live_key = ""
        try:
            live_key = load_api_key()
        except StandError:
            live_key = ""
        scanned = []
        for path in STAND_DIR.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() in {".pyc"}:
                continue
            if path.suffix.lower() not in {".py", ".md", ".json", ".txt"}:
                continue
            scanned.append(path)
        self.assertTrue(scanned)
        for path in scanned:
            text = path.read_text(encoding="utf-8")
            if path.name != "test_stand.py":
                self.assertNotIn(FAKE_KEY, text, msg=path.name)
            if live_key:
                self.assertNotIn(live_key, text, msg=path.name)

    def test_tls_verification_stays_enabled(self) -> None:
        context = build_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_gitignore_covers_both_key_documents_and_word_temp_files(self) -> None:
        required = (
            "Authorization Key.doc",
            "Authorization Key.docx",
            "Authorization Keys.docx",
            "Groq ключ.doc",
            "Groq ключ.docx",
            "Грорк ключ.doc",
            "~$Authorization Key.doc",
            "~$орк ключ.doc",
            "~$Groq ключ.docx",
        )
        for name in required:
            self.assertTrue(_gitignore_matches(name), msg=name)


if __name__ == "__main__":
    unittest.main()
