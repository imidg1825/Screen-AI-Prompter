"""Local tests: error handling and no secret leakage. Uses a fake key only."""

from __future__ import annotations

import base64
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

import gigachat_stand as stand
from gigachat_stand import (
    StandError,
    assert_no_secret,
    build_ssl_context,
    extract_auth_key_from_file,
    load_auth_key,
    parse_sse_events,
    redact,
    request_access_token,
    stream_chat,
)

FAKE_KEY = base64.b64encode(b"00000000-0000-0000-0000-000000000001:fake-client-secret").decode(
    "ascii"
)
FAKE_TOKEN = "fake-access-token-value-do-not-leak"
STAND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = STAND_DIR.parent.parent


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


class ExtractorTests(unittest.TestCase):
    def test_extracts_key_from_docx_without_printing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Authorization Keys.docx"
            path.write_bytes(_docx_bytes(f"Authorization Key: {FAKE_KEY}"))
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                key = extract_auth_key_from_file(path)
            self.assertEqual(key, FAKE_KEY)
            self.assertNotIn(FAKE_KEY, stdout.getvalue())
            self.assertNotIn(FAKE_KEY, stderr.getvalue())

    def test_extracts_utf16_key_from_ole_like_bytes(self) -> None:
        blob = b"\xd0\xcf\x11\xe0" + FAKE_KEY.encode("utf-16le") + b"\x00\x00junk"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Authorization Key.doc"
            path.write_bytes(blob)
            key = extract_auth_key_from_file(path)
            self.assertEqual(key, FAKE_KEY)

    def test_missing_file(self) -> None:
        with self.assertRaises(StandError) as ctx:
            extract_auth_key_from_file(Path("missing-authorization-file.docx"))
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_file_without_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.docx"
            path.write_bytes(_docx_bytes("no authorization material here"))
            with self.assertRaises(StandError):
                extract_auth_key_from_file(path)

    def test_real_local_file_extracts_without_printing(self) -> None:
        candidates = [
            PROJECT_ROOT / "Authorization Keys.docx",
            PROJECT_ROOT / "Authorization Key.docx",
            PROJECT_ROOT / "Authorization Key.doc",
        ]
        present = [path for path in candidates if path.is_file()]
        if not present:
            self.skipTest("local authorization file is absent")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            key = load_auth_key()
        self.assertTrue(stand.looks_like_auth_key(key))
        combined = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(key, combined)
        self.assertEqual(combined, "")


class ErrorHandlingTests(unittest.TestCase):
    def test_oauth_http_error_is_redacted(self) -> None:
        error = HTTPError(
            stand.OAUTH_URL,
            401,
            "Unauthorized",
            hdrs=None,
            fp=io.BytesIO(
                json.dumps({"message": f"bad key {FAKE_KEY}"}).encode("utf-8")
            ),
        )
        with patch("gigachat_stand.urlopen", side_effect=error):
            with self.assertRaises(StandError) as ctx:
                request_access_token(FAKE_KEY, context=ssl.create_default_context())
        message = str(ctx.exception)
        self.assertIn("HTTP 401", message)
        self.assertNotIn(FAKE_KEY, message)
        self.assertIn("[REDACTED]", message)

    def test_oauth_non_json(self) -> None:
        class FakeResponse:
            status = 200

            def read(self) -> bytes:
                return b"<html>nope</html>"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("gigachat_stand.urlopen", return_value=FakeResponse()):
            with self.assertRaises(StandError) as ctx:
                request_access_token(FAKE_KEY, context=ssl.create_default_context())
        self.assertIn("non-JSON", str(ctx.exception))
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_chat_http_error_keeps_status_and_hides_token(self) -> None:
        error = HTTPError(
            stand.CHAT_URL,
            402,
            "Payment Required",
            hdrs=None,
            fp=io.BytesIO(f"token {FAKE_TOKEN} rejected".encode("utf-8")),
        )
        with patch("gigachat_stand.urlopen", side_effect=error):
            result = stream_chat(FAKE_TOKEN, context=ssl.create_default_context())
        self.assertEqual(result.chat_status, 402)
        self.assertIsNotNone(result.error)
        self.assertNotIn(FAKE_TOKEN, result.error or "")
        self.assertNotIn(FAKE_TOKEN, result.answer)

    def test_incremental_utf8_survives_split_multibyte(self) -> None:
        decoder = __import__("codecs").getincrementaldecoder("utf-8")("strict")
        raw = "Список и кортеж".encode("utf-8")
        text = decoder.decode(raw[:1]) + decoder.decode(raw[1:4]) + decoder.decode(raw[4:], final=True)
        self.assertEqual(text, "Список и кортеж")

    def test_usage_is_captured_when_present(self) -> None:
        usage = stand._usage_from_event(
            {
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 8,
                    "precached_prompt_tokens": 0,
                    "total_tokens": 20,
                }
            }
        )
        self.assertEqual(usage["total_tokens"], 20)
        self.assertIsNone(stand._usage_from_event({"choices": []}))

    def test_series_has_five_prompts(self) -> None:
        self.assertEqual(len(stand.SERIES_PROMPTS), 5)

    def test_sse_parser_reads_content_and_done(self) -> None:
        events, rest = parse_sse_events(
            'data:{"choices":[{"delta":{"content":"Список"}}]}\n\n'
            "data: [DONE]\n\npartial"
        )
        self.assertEqual(rest, "partial")
        self.assertEqual(len(events), 2)
        self.assertIn("Список", events[0])
        self.assertEqual(events[1], "[DONE]")


class LeakageTests(unittest.TestCase):
    def test_redact_and_assert(self) -> None:
        text = f"Authorization: Basic {FAKE_KEY} Bearer {FAKE_TOKEN}"
        cleaned = redact(text, [FAKE_KEY, FAKE_TOKEN])
        self.assertNotIn(FAKE_KEY, cleaned)
        self.assertNotIn(FAKE_TOKEN, cleaned)
        with self.assertRaises(StandError):
            assert_no_secret(text, [FAKE_KEY])

    def test_sources_do_not_contain_fake_or_live_key(self) -> None:
        live_key = ""
        try:
            live_key = load_auth_key()
        except StandError:
            live_key = ""
        scanned = []
        for path in STAND_DIR.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() in {".crt", ".pyc"}:
                continue
            if path.name == "LAST-RUN.json":
                scanned.append(path)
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

    def test_run_stream_cli_does_not_echo_key_on_missing_network(self) -> None:
        import run_stream

        with patch("run_stream.run_once", side_effect=StandError("forced failure")):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = run_stream.main()
        self.assertEqual(code, 1)
        self.assertNotIn(FAKE_KEY, stdout.getvalue())
        try:
            live_key = load_auth_key()
        except StandError:
            live_key = ""
        if live_key:
            self.assertNotIn(live_key, stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
