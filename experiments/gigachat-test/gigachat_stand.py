"""Local GigaChat Ultra stand helpers. Secrets stay in memory and are never printed."""

from __future__ import annotations

import base64
import codecs
import json
import re
import ssl
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
CHAT_URL = "https://api.giga.chat/v1/chat/completions"
SCOPE = "GIGACHAT_API_PERS"
MODEL = "GigaChat-3-Ultra"
MODEL_MAX = "GigaChat-2-Max"
PROMPT = "Объясни разницу между списком и кортежем в Python и когда использовать каждый"
COMPARE_SYSTEM = (
    "Отвечай по-русски, сразу по существу, максимум 2–3 коротких предложения. "
    "Учитывай возможный подвох в вопросе"
)
COMPARE_PROMPT = (
    "Правда ли, что любой кортеж Python можно использовать ключом словаря? Почему?"
)
TARGET_FIRST_FRAGMENT_MS = 2000
SERIES_PROMPTS = (
    "В Python аргументы функций передаются по значению или по ссылке? Объясни подвох.",
    "HTTP 200 означает, что бизнес-операция точно выполнена успешно?",
    "Если элемент Playwright виден на странице, означает ли это, что по нему уже можно кликнуть?",
    "Чем LEFT JOIN отличается от INNER JOIN и что произойдёт при фильтрации правой таблицы в WHERE?",
    "У нас есть RAG с поиском по документам. Почему он всё равно может выдавать неверные ответы?",
)

if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
    PROJECT_ROOT = Path(sys._MEIPASS)
    STAND_DIR = PROJECT_ROOT / "experiments" / "gigachat-test"
else:
    STAND_DIR = Path(__file__).resolve().parent
    PROJECT_ROOT = STAND_DIR.parent.parent
CERTS_DIR = STAND_DIR / "certs"
ROOT_CA = CERTS_DIR / "russian_trusted_root_ca_pem.crt"
SUB_CA = CERTS_DIR / "russian_trusted_sub_ca_pem.crt"

KEY_FILE_CANDIDATES = (
    PROJECT_ROOT / "Authorization Keys.docx",
    PROJECT_ROOT / "Authorization Key.docx",
    PROJECT_ROOT / "Authorization Key.doc",
)

_B64_RE = re.compile(rb"[A-Za-z0-9+/]{32,}={0,2}")
_B64_UTF16_RE = re.compile(rb"(?:[A-Za-z0-9+/=]\x00){32,}")
_W_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


class StandError(Exception):
    """Safe stand error. Message must never contain secrets."""


@dataclass
class StreamResult:
    oauth_status: int | None = None
    chat_status: int | None = None
    first_fragment_ms: float | None = None
    total_ms: float | None = None
    oauth_ms: float | None = None
    answer: str = ""
    model: str | None = None
    error: str | None = None
    fragments: int = 0
    tls_verified: bool = True
    usage: dict | None = None
    extra: dict = field(default_factory=dict)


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
            if stripped.lower().startswith("basic "):
                raw = stripped[6:].strip()
                if raw:
                    redacted = redacted.replace(raw, "[REDACTED]")
    redacted = re.sub(
        r"(?i)(authorization\s*[:=]\s*)(basic|bearer)\s+\S+",
        r"\1\2 [REDACTED]",
        redacted,
    )
    redacted = re.sub(
        r"(?i)(access_token\"?\s*[:=]\s*\"?)[^\s\",}]+",
        r"\1[REDACTED]",
        redacted,
    )
    return redacted


def assert_no_secret(text: str, secrets: Iterable[str]) -> None:
    haystack = text or ""
    for secret in secrets:
        if not secret:
            continue
        variants = {secret, secret.strip()}
        stripped = secret.strip()
        if stripped.lower().startswith("basic "):
            variants.add(stripped[6:].strip())
        for variant in variants:
            if variant and variant in haystack:
                raise StandError("secret leaked into output")


def looks_like_auth_key(value: str) -> bool:
    candidate = (value or "").strip()
    if candidate.lower().startswith("basic "):
        candidate = candidate[6:].strip()
    if len(candidate) < 32:
        return False
    if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", candidate):
        return False
    try:
        decoded = base64.b64decode(candidate, validate=True)
    except Exception:
        return False
    try:
        text = decoded.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if ":" not in text:
        return False
    client_id, client_secret = text.split(":", 1)
    return bool(client_id) and bool(client_secret)


def normalize_auth_key(value: str) -> str:
    candidate = (value or "").strip()
    if candidate.lower().startswith("basic "):
        candidate = candidate[6:].strip()
    if not looks_like_auth_key(candidate):
        raise StandError("authorization key has unexpected format")
    return candidate


def _decode_utf16le_ascii(raw: bytes) -> str:
    chars = []
    for i in range(0, len(raw) - 1, 2):
        lo, hi = raw[i], raw[i + 1]
        if hi != 0:
            break
        chars.append(chr(lo))
    return "".join(chars).rstrip("\x00")


def extract_auth_keys_from_bytes(data: bytes) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(candidate: str) -> None:
        try:
            key = normalize_auth_key(candidate)
        except StandError:
            return
        if key not in seen:
            seen.add(key)
            found.append(key)

    for match in _B64_RE.finditer(data):
        try:
            add(match.group(0).decode("ascii"))
        except UnicodeDecodeError:
            continue

    for match in _B64_UTF16_RE.finditer(data):
        add(_decode_utf16le_ascii(match.group(0)))

    return found


def extract_text_from_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml_bytes = archive.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise StandError("cannot read docx authorization file") from exc
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise StandError("cannot parse docx authorization file") from exc
    parts = [node.text or "" for node in root.findall(".//w:t", _W_NS)]
    return "".join(parts)


def extract_auth_key_from_file(path: Path) -> str:
    if not path.is_file():
        raise StandError("authorization file not found")
    data = path.read_bytes()
    candidates: list[str] = []
    if data.startswith(b"PK"):
        text = extract_text_from_docx(path)
        candidates.extend(extract_auth_keys_from_bytes(text.encode("utf-8")))
        candidates.extend(extract_auth_keys_from_bytes(text.encode("utf-16le")))
    else:
        candidates.extend(extract_auth_keys_from_bytes(data))
    unique = []
    seen = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            unique.append(key)
    if not unique:
        raise StandError("authorization key not found in local file")
    if len(unique) > 1:
        raise StandError("multiple authorization key candidates in local file")
    return unique[0]


def find_auth_file(explicit: Path | None = None) -> Path:
    if explicit is not None:
        if explicit.is_file():
            return explicit
        raise StandError("authorization file not found")
    for path in KEY_FILE_CANDIDATES:
        if path.is_file():
            return path
    raise StandError("authorization file not found")


def load_auth_key(explicit: Path | None = None) -> str:
    return extract_auth_key_from_file(find_auth_file(explicit))


def build_ssl_context() -> ssl.SSLContext:
    if not ROOT_CA.is_file() or not SUB_CA.is_file():
        raise StandError("Минцифры CA files missing; TLS verification cannot be enabled")
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(ROOT_CA))
    context.load_verify_locations(cafile=str(SUB_CA))
    return context


def _http_json(
    url: str,
    *,
    method: str,
    headers: dict[str, str],
    body: bytes | None,
    context: ssl.SSLContext,
    timeout: float,
    secrets: Iterable[str],
) -> tuple[int, dict]:
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, context=context, timeout=timeout) as response:
            status = int(response.status)
            raw = response.read()
    except HTTPError as exc:
        status = int(exc.code)
        raw = exc.read() if exc.fp else b""
        preview = redact(raw.decode("utf-8", errors="replace")[:500], secrets)
        raise StandError(f"HTTP {status}: {preview}") from None
    except URLError as exc:
        raise StandError(redact(f"network error: {exc.reason}", secrets)) from None
    except Exception as exc:
        raise StandError(redact(f"request failed: {type(exc).__name__}", secrets)) from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise StandError("non-JSON response") from exc
    if not isinstance(payload, dict):
        raise StandError("unexpected JSON response")
    return status, payload


def request_access_token(
    auth_key: str,
    *,
    context: ssl.SSLContext | None = None,
    timeout: float = 30.0,
) -> tuple[int, str, float]:
    context = context or build_ssl_context()
    secrets = [auth_key]
    started = time.perf_counter()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {auth_key}",
    }
    status, payload = _http_json(
        OAUTH_URL,
        method="POST",
        headers=headers,
        body=f"scope={SCOPE}".encode("ascii"),
        context=context,
        timeout=timeout,
        secrets=secrets,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    token = payload.get("access_token")
    if status != 200 or not isinstance(token, str) or not token:
        raise StandError(f"oauth failed with HTTP {status}")
    return status, token, elapsed_ms


def _content_from_event(payload: dict) -> str:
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


def _usage_from_event(payload: dict) -> dict | None:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None
    captured = {}
    for key in (
        "prompt_tokens",
        "completion_tokens",
        "precached_prompt_tokens",
        "total_tokens",
    ):
        value = usage.get(key)
        if isinstance(value, int):
            captured[key] = value
    return captured or None


def stream_chat(
    access_token: str,
    *,
    prompt: str = PROMPT,
    model: str = MODEL,
    system: str | None = None,
    context: ssl.SSLContext | None = None,
    timeout: float = 120.0,
    auth_key: str = "",
) -> StreamResult:
    context = context or build_ssl_context()
    secrets = [item for item in (access_token, auth_key) if item]
    result = StreamResult(tls_verified=True)
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "stream": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {access_token}",
    }
    request = Request(CHAT_URL, data=body, headers=headers, method="POST")
    started = time.perf_counter()
    try:
        response = urlopen(request, context=context, timeout=timeout)
    except HTTPError as exc:
        result.chat_status = int(exc.code)
        raw = exc.read() if exc.fp else b""
        result.total_ms = (time.perf_counter() - started) * 1000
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
                if isinstance(payload, dict) and payload.get("model"):
                    result.model = str(payload.get("model"))
                if isinstance(payload, dict):
                    usage = _usage_from_event(payload)
                    if usage:
                        result.usage = usage
                fragment = _content_from_event(payload) if isinstance(payload, dict) else ""
                if fragment:
                    if result.first_fragment_ms is None and fragment.strip():
                        result.first_fragment_ms = (time.perf_counter() - started) * 1000
                    answer_parts.append(fragment)
                    result.fragments += 1
        if leftover.strip():
            events, _ = parse_sse_events(leftover.replace("\r\n", "\n") + "\n\n")
            for event in events:
                if event.strip() == "[DONE]":
                    continue
                try:
                    payload = json.loads(event)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict) and payload.get("model"):
                    result.model = str(payload.get("model"))
                if isinstance(payload, dict):
                    usage = _usage_from_event(payload)
                    if usage:
                        result.usage = usage
                fragment = _content_from_event(payload) if isinstance(payload, dict) else ""
                if fragment:
                    if result.first_fragment_ms is None and fragment.strip():
                        result.first_fragment_ms = (time.perf_counter() - started) * 1000
                    answer_parts.append(fragment)
                    result.fragments += 1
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


def run_once(auth_file: Path | None = None) -> StreamResult:
    result = StreamResult(tls_verified=True)
    auth_key = ""
    token = ""
    try:
        auth_key = load_auth_key(auth_file)
        context = build_ssl_context()
        oauth_status, token, oauth_ms = request_access_token(auth_key, context=context)
        result.oauth_status = oauth_status
        result.oauth_ms = oauth_ms
        streamed = stream_chat(token, context=context, auth_key=auth_key)
        result.chat_status = streamed.chat_status
        result.first_fragment_ms = streamed.first_fragment_ms
        result.total_ms = streamed.total_ms
        result.answer = streamed.answer
        result.model = streamed.model
        result.fragments = streamed.fragments
        result.error = streamed.error
        return result
    except StandError as exc:
        result.error = redact(str(exc), [auth_key, token])
        return result
    finally:
        auth_key = ""
        token = ""
