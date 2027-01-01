"""Groq Whisper transcription client. Never prints the API key. Does not call chat models."""

from __future__ import annotations

import json
import re
import ssl
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
TRANSCRIBE_MODEL = "whisper-large-v3-turbo"
USER_AGENT = "stt-quality-compare/1.0"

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
class TranscriptResult:
    http_status: int | None = None
    text: str = ""
    model: str | None = None
    total_ms: float | None = None
    error: str | None = None
    tls_verified: bool = True
    rate_limits: dict = field(default_factory=dict)
    raw_headers: dict = field(default_factory=dict)


def redact(text: str, secrets: Iterable[str] | None = None) -> str:
    if not text:
        return text
    redacted = text
    for secret in secrets or ():
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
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
        if secret and secret in haystack:
            raise StandError("secret leaked into output")


def build_ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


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
        if field_name.startswith("limit_") or field_name.startswith("remaining_"):
            try:
                captured[field_name] = int(raw)
                continue
            except ValueError:
                pass
        captured[field_name] = raw
    return captured


def collect_limit_headers(headers: Mapping[str, str] | None) -> dict:
    captured: dict = {}
    if headers is None:
        return captured
    try:
        items = list(headers.items())
    except Exception:
        return captured
    for key, value in items:
        name = str(key).lower()
        if name.startswith("x-ratelimit") or name == "retry-after":
            captured[name] = str(value)
    return captured


def build_multipart(
    *,
    filename: str,
    audio: bytes,
    model: str,
    language: str = "ru",
    prompt: str | None = None,
) -> tuple[bytes, str]:
    boundary = f"----sufler{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    def add_field(name: str, value: str) -> None:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")

    add_field("model", model)
    add_field("language", language)
    add_field("response_format", "json")
    add_field("temperature", "0")
    if prompt:
        add_field("prompt", prompt)
    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        (
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(audio)
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def transcribe_file(
    api_key: str,
    wav_path: Path,
    *,
    model: str = TRANSCRIBE_MODEL,
    language: str = "ru",
    prompt: str | None = None,
    timeout: float = 60.0,
) -> TranscriptResult:
    secrets = [api_key] if api_key else []
    result = TranscriptResult()
    audio = Path(wav_path).read_bytes()
    body, content_type = build_multipart(
        filename=Path(wav_path).name,
        audio=audio,
        model=model,
        language=language,
        prompt=prompt,
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": content_type,
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    request = Request(TRANSCRIBE_URL, data=body, headers=headers, method="POST")
    started = time.perf_counter()
    try:
        response = urlopen(request, context=build_ssl_context(), timeout=timeout)
    except HTTPError as exc:
        result.http_status = int(exc.code)
        raw = b""
        try:
            raw = exc.read() if exc.fp else b""
        finally:
            exc.close()
        result.total_ms = (time.perf_counter() - started) * 1000
        result.rate_limits = parse_rate_limit_headers(exc.headers)
        result.raw_headers = collect_limit_headers(exc.headers)
        result.error = redact(
            f"HTTP {result.http_status}: {raw.decode('utf-8', errors='replace')[:500]}",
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

    raw = response.read()
    result.http_status = int(response.status)
    result.rate_limits = parse_rate_limit_headers(response.headers)
    result.raw_headers = collect_limit_headers(response.headers)
    result.total_ms = (time.perf_counter() - started) * 1000
    response.close()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        result.error = "transcription response is not JSON"
        return result
    if isinstance(payload, dict):
        text = payload.get("text")
        if isinstance(text, str):
            result.text = text.strip()
        model_name = payload.get("model")
        if isinstance(model_name, str):
            result.model = model_name
    if result.http_status != 200:
        result.error = f"transcription failed with HTTP {result.http_status}"
    elif not result.text:
        result.error = "transcription completed without text"
    return result
