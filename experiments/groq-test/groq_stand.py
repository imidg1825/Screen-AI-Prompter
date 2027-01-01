"""Local Groq GPT-OSS 120B stand helpers. Secrets stay in memory and are never printed."""

from __future__ import annotations

import codecs
import json
import re
import ssl
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree

CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"
USER_AGENT = "groq-test-stand/1.0"
SHORT_SYSTEM = (
    "Отвечай по-русски, сразу по существу, максимум 2–3 коротких предложения. "
    "Учитывай возможный подвох в вопросе"
)
SERIES_PROMPTS = (
    "В Python аргументы функций передаются по значению или по ссылке? Объясни подвох.",
    "HTTP 200 означает, что бизнес-операция точно выполнена успешно?",
    "Если элемент Playwright виден на странице, означает ли это, что по нему уже можно кликнуть?",
    "Чем LEFT JOIN отличается от INNER JOIN и что произойдёт при фильтрации правой таблицы в WHERE?",
    "У нас есть RAG с поиском по документам. Почему он всё равно может выдавать неверные ответы?",
)

if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
    PROJECT_ROOT = Path(sys._MEIPASS)
    STAND_DIR = PROJECT_ROOT / "experiments" / "groq-test"
else:
    STAND_DIR = Path(__file__).resolve().parent
    PROJECT_ROOT = STAND_DIR.parent.parent
KEY_FILE_CANDIDATES = (
    PROJECT_ROOT / "Groq ключ.docx",
    PROJECT_ROOT / "Groq ключ.doc",
    PROJECT_ROOT / "Грорк ключ.docx",
    PROJECT_ROOT / "Грорк ключ.doc",
)

_GROQ_KEY_RE = re.compile(rb"gsk_[A-Za-z0-9_]{20,}")
_GROQ_KEY_UTF16_RE = re.compile(rb"(?:g\x00s\x00k\x00_\x00(?:[A-Za-z0-9_]\x00){20,})")
_W_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_RATE_LIMIT_MAP = {
    "x-ratelimit-limit-requests": "limit_requests_per_day",
    "x-ratelimit-remaining-requests": "remaining_requests_per_day",
    "x-ratelimit-reset-requests": "reset_requests_per_day",
    "x-ratelimit-limit-tokens": "limit_tokens_per_minute",
    "x-ratelimit-remaining-tokens": "remaining_tokens_per_minute",
    "x-ratelimit-reset-tokens": "reset_tokens_per_minute",
    "retry-after": "retry_after",
}


class StandError(Exception):
    """Safe stand error. Message must never contain secrets."""


@dataclass
class StreamResult:
    chat_status: int | None = None
    first_fragment_ms: float | None = None
    total_ms: float | None = None
    answer: str = ""
    model: str | None = None
    error: str | None = None
    fragments: int = 0
    tls_verified: bool = True
    usage: dict | None = None
    rate_limits: dict = field(default_factory=dict)


def redact(text: str, secrets: Iterable[str] | None = None) -> str:
    if not text:
        return text
    redacted = text
    for secret in secrets or ():
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
            stripped = secret.strip()
            if stripped and stripped != secret:
                redacted = redacted.replace(stripped, "[REDACTED]")
    redacted = re.sub(
        r"(?i)(authorization\s*[:=]\s*)(basic|bearer)\s+\S+",
        r"\1\2 [REDACTED]",
        redacted,
    )
    redacted = re.sub(r"gsk_[A-Za-z0-9_]+", "[REDACTED]", redacted)
    return redacted


def assert_no_secret(text: str, secrets: Iterable[str]) -> None:
    haystack = text or ""
    for secret in secrets:
        if not secret:
            continue
        variants = {secret, secret.strip()}
        for variant in variants:
            if variant and variant in haystack:
                raise StandError("secret leaked into output")


def looks_like_api_key(value: str) -> bool:
    candidate = (value or "").strip()
    return bool(re.fullmatch(r"gsk_[A-Za-z0-9_]{20,}", candidate))


def _decode_utf16le_ascii(raw: bytes) -> str:
    chars = []
    for i in range(0, len(raw) - 1, 2):
        lo, hi = raw[i], raw[i + 1]
        if hi != 0:
            break
        chars.append(chr(lo))
    return "".join(chars).rstrip("\x00")


def extract_api_keys_from_bytes(data: bytes) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(candidate: str) -> None:
        key = (candidate or "").strip()
        if looks_like_api_key(key) and key not in seen:
            seen.add(key)
            found.append(key)

    for match in _GROQ_KEY_RE.finditer(data):
        try:
            add(match.group(0).decode("ascii"))
        except UnicodeDecodeError:
            continue
    for match in _GROQ_KEY_UTF16_RE.finditer(data):
        add(_decode_utf16le_ascii(match.group(0)))
    return found


def extract_text_from_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml_bytes = archive.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise StandError("cannot read docx Groq key file") from exc
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise StandError("cannot parse docx Groq key file") from exc
    parts = [node.text or "" for node in root.findall(".//w:t", _W_NS)]
    return "".join(parts)


def extract_api_key_from_file(path: Path) -> str:
    if not path.is_file():
        raise StandError("Groq key file not found")
    data = path.read_bytes()
    candidates: list[str] = []
    if data.startswith(b"PK"):
        text = extract_text_from_docx(path)
        candidates.extend(extract_api_keys_from_bytes(text.encode("utf-8")))
        candidates.extend(extract_api_keys_from_bytes(text.encode("utf-16le")))
    else:
        candidates.extend(extract_api_keys_from_bytes(data))
    unique = []
    seen = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            unique.append(key)
    if not unique:
        raise StandError("Groq API key not found in local file")
    if len(unique) > 1:
        raise StandError("multiple Groq API key candidates in local file")
    return unique[0]


def find_key_file(explicit: Path | None = None) -> Path:
    if explicit is not None:
        if explicit.is_file():
            return explicit
        raise StandError("Groq key file not found")
    for path in KEY_FILE_CANDIDATES:
        if path.is_file():
            return path
    raise StandError("Groq key file not found")


def load_api_key(explicit: Path | None = None) -> str:
    return extract_api_key_from_file(find_key_file(explicit))


def build_ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def build_chat_payload(prompt: str, *, model: str = MODEL, system: str = SHORT_SYSTEM) -> dict:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "stream": True,
        "reasoning_effort": "low",
        "include_reasoning": False,
    }


def _header_get(headers: Mapping[str, str] | None, name: str) -> str | None:
    if headers is None:
        return None
    if hasattr(headers, "get"):
        value = headers.get(name)
        if value is None:
            value = headers.get(name.title())
        if value is not None:
            return str(value)
    try:
        items = headers.items()
    except Exception:
        return None
    lowered = name.lower()
    for key, value in items:
        if str(key).lower() == lowered:
            return str(value)
    return None


def parse_rate_limit_headers(headers: Mapping[str, str] | None) -> dict:
    captured: dict = {}
    for header, field_name in _RATE_LIMIT_MAP.items():
        raw = _header_get(headers, header)
        if raw is None or raw == "":
            continue
        if field_name.endswith("_day") or field_name.endswith("_minute"):
            if field_name.startswith("limit_") or field_name.startswith("remaining_"):
                try:
                    captured[field_name] = int(raw)
                    continue
                except ValueError:
                    pass
        captured[field_name] = raw
    return captured


def content_from_event(payload: dict) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
    content = delta.get("content")
    if isinstance(content, str):
        return content
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    message_content = message.get("content")
    if isinstance(message_content, str):
        return message_content
    return ""


def parse_sse_events(buffer: str) -> tuple[list[str], str]:
    events: list[str] = []
    while True:
        split_at = buffer.find("\n\n")
        if split_at < 0:
            split_at = buffer.find("\r\n\r\n")
            sep_len = 4 if split_at >= 0 else 0
        else:
            sep_len = 2
        if split_at < 0:
            break
        raw_event = buffer[:split_at]
        buffer = buffer[split_at + sep_len :]
        data_lines = []
        for line in raw_event.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append("\n".join(data_lines))
    return events, buffer


def usage_from_event(payload: dict) -> dict | None:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        extra = payload.get("x_groq")
        if isinstance(extra, dict):
            usage = extra.get("usage")
    if not isinstance(usage, dict):
        return None
    captured = {}
    for key in (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "queue_time",
        "prompt_time",
        "completion_time",
        "total_time",
    ):
        value = usage.get(key)
        if isinstance(value, (int, float)):
            captured[key] = value
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict) and isinstance(details.get("reasoning_tokens"), int):
        captured["reasoning_tokens"] = details["reasoning_tokens"]
    return captured or None


def _apply_event(result: StreamResult, payload: dict, started: float, answer_parts: list[str]) -> None:
    if payload.get("model"):
        result.model = str(payload.get("model"))
    usage = usage_from_event(payload)
    if usage:
        result.usage = usage
    fragment = content_from_event(payload)
    if fragment:
        if result.first_fragment_ms is None and fragment.strip():
            result.first_fragment_ms = (time.perf_counter() - started) * 1000
        answer_parts.append(fragment)
        result.fragments += 1


def stream_chat(
    api_key: str,
    *,
    prompt: str,
    model: str = MODEL,
    system: str = SHORT_SYSTEM,
    context: ssl.SSLContext | None = None,
    timeout: float = 120.0,
) -> StreamResult:
    context = context or build_ssl_context()
    secrets = [api_key] if api_key else []
    result = StreamResult(tls_verified=True)
    body = json.dumps(
        build_chat_payload(prompt, model=model, system=system),
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": USER_AGENT,
    }
    request = Request(CHAT_URL, data=body, headers=headers, method="POST")
    started = time.perf_counter()
    try:
        response = urlopen(request, context=context, timeout=timeout)
    except HTTPError as exc:
        result.chat_status = int(exc.code)
        raw = exc.read() if exc.fp else b""
        result.total_ms = (time.perf_counter() - started) * 1000
        result.rate_limits = parse_rate_limit_headers(exc.headers)
        result.error = redact(
            f"HTTP {result.chat_status}: {raw.decode('utf-8', errors='replace')[:500]}",
            secrets,
        )
        return result
    except URLError as exc:
        result.total_ms = (time.perf_counter() - started) * 1000
        result.error = redact(f"network error: {exc.reason}", secrets)
        return result
    except Exception as exc:
        result.total_ms = (time.perf_counter() - started) * 1000
        result.error = redact(f"request failed: {type(exc).__name__}", secrets)
        return result

    result.chat_status = int(response.status)
    result.rate_limits = parse_rate_limit_headers(response.headers)
    leftover = ""
    answer_parts: list[str] = []
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    try:
        while True:
            chunk = response.read(256)
            if not chunk:
                leftover += decoder.decode(b"", final=True)
                break
            leftover += decoder.decode(chunk)
            events, leftover = parse_sse_events(leftover.replace("\r\n", "\n"))
            for event in events:
                if event.strip() == "[DONE]":
                    continue
                try:
                    payload = json.loads(event)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    _apply_event(result, payload, started, answer_parts)
        if leftover.strip():
            events, _ = parse_sse_events(leftover.replace("\r\n", "\n") + "\n\n")
            for event in events:
                if event.strip() == "[DONE]":
                    continue
                try:
                    payload = json.loads(event)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    _apply_event(result, payload, started, answer_parts)
    except UnicodeDecodeError:
        result.error = "stream contained invalid UTF-8"
    finally:
        response.close()
        result.total_ms = (time.perf_counter() - started) * 1000
        result.answer = "".join(answer_parts)
    if result.chat_status != 200:
        result.error = f"chat failed with HTTP {result.chat_status}"
    elif not result.answer.strip():
        result.error = "stream completed without meaningful text"
    return result
