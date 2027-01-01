"""Live Ultra and Groq providers wrapping existing stand adapters. No secrets in logs."""

from __future__ import annotations

import codecs
import json
import sys
import threading
from http.client import HTTPSConnection
from model_status import BalanceLookup, ModelStatus, package_tokens
from pathlib import Path
from queue import Empty, Queue
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bundle_paths import app_dir, experiment_dir, project_root

APP_DIR = app_dir()
PROJECT_ROOT = project_root()
GIGA_DIR = experiment_dir("gigachat-test")
GROQ_DIR = experiment_dir("groq-test")
FALLBACK_DIR = experiment_dir("model-fallback")
for path in (GIGA_DIR, GROQ_DIR, FALLBACK_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from gigachat_stand import (  # noqa: E402
    CHAT_URL as ULTRA_CHAT_URL,
    MODEL as ULTRA_MODEL,
    StandError as UltraStandError,
    _content_from_event,
    _usage_from_event,
    build_ssl_context as build_ultra_ssl,
    load_auth_key as load_word_auth_key,
    parse_sse_events as parse_ultra_sse,
    redact as redact_ultra,
    request_access_token,
)
from groq_stand import MODEL as GROQ_MODEL  # noqa: E402
from live_groq import LiveGroqProvider  # noqa: E402
from secrets_store import load_saved_keys  # noqa: E402


def load_auth_key():
    saved = load_saved_keys().get("gigachat") or ""
    return saved or load_word_auth_key()

HINT_SYSTEM = (
    "Сформулируй готовую устную реплику, а не справку, на языке собеседника. "
    "На обычный вопрос ответь: одно или два коротких предложения простыми словами. "
    "Если помогает, добавь понятный бытовой пример. Не усложняй терминологией без необходимости. "
    "Если собеседник явно просит объяснить подробнее, дай развёрнутую реплику по последнему вопросу и ответу. "
    "Сохрани смысл и необходимые термины, условия и исключения. Не сокращай смысл механически. "
    "Отвечай без вступлений, обращений к собеседнику, повторения вопроса и канцелярита. "
    "Избегай лишних скобок и длинных примеров кода. Если данных мало, кратко скажи, чего не хватает."
)
BALANCE_USER_AGENT = "ScreenPrompter/1.0"


def _balance_usages(payload):
    items = payload.get("balance") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return ()
    return tuple(str(item.get("usage")) for item in items if isinstance(item, dict) and item.get("usage"))


def balance_reason(payload, model):
    usages = _balance_usages(payload)
    if not isinstance(payload, dict) or not isinstance(payload.get("balance"), list):
        return "ответ баланса без списка пакетов"
    if not usages:
        return f"в ответе нет пакета {model}"
    return f"нет пакета {model}: в ответе {', '.join(usages)}"


def _denied_reason(status, raw):
    text = (raw or b"").decode("utf-8", errors="replace").lower()
    if status == 403 and "permission denied" in text:
        return "пакет токенов недоступен (HTTP 403 Permission Denied)"
    if status == 403 and "unauthorized" in text:
        return "авторизация баланса отклонена (HTTP 403 Unauthorized)"
    if status == 403:
        return "баланс отклонён (HTTP 403)"
    if status:
        return f"баланс недоступен (HTTP {status})"
    return "сеть недоступна"


def fetch_balance():
    context = build_ultra_ssl()
    _, token, _ = request_access_token(load_auth_key(), context=context, timeout=5)
    connection = HTTPSConnection("api.giga.chat", context=context, timeout=5)
    try:
        connection.request(
            "GET",
            "/v1/balance",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": BALANCE_USER_AGENT,
            },
        )
        response = connection.getresponse()
        raw = response.read(65536)
        status = int(response.status)
        if status != 200:
            return BalanceLookup(None, _denied_reason(status, raw), status)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return BalanceLookup(None, "ответ баланса не разобран", status)
        tokens = package_tokens(payload, ULTRA_MODEL)
        if tokens is None:
            return BalanceLookup(None, balance_reason(payload, ULTRA_MODEL), status, _balance_usages(payload))
        return BalanceLookup(tokens, "", status, _balance_usages(payload))
    except (OSError, TimeoutError, UltraStandError):
        return BalanceLookup(None, "сеть недоступна")
    finally:
        connection.close()


class LiveUltraProvider:
    name = "ultra"

    def __init__(self) -> None:
        self.calls = 0
        self.cancelled = False
        self.model = ULTRA_MODEL
        self.usage = None
        self.http_status: int | None = None
        self.response_model: str | None = None
        self._queue: Queue = Queue()
        self._thread: threading.Thread | None = None
        self._response = None
        self._auth_key = ""
        self._token = ""
        self._context = None

    def start(self, prompt: str) -> None:
        self.calls += 1
        self.cancelled = False
        self._thread = threading.Thread(target=self._run, args=(prompt,), daemon=True)
        self._thread.start()

    def poll(self) -> list[dict]:
        events: list[dict] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except Empty:
                break
        return events

    def cancel(self) -> None:
        self.cancelled = True
        response = self._response
        if response is not None:
            try:
                response.close()
            except Exception:
                pass

    def _emit(self, event: dict) -> None:
        self._queue.put(event)

    def _ensure_token(self) -> None:
        if self._token and self._context is not None:
            return
        self._auth_key = load_auth_key()
        self._context = build_ultra_ssl()
        _status, token, _oauth_ms = request_access_token(
            self._auth_key, context=self._context
        )
        self._token = token

    def _run(self, prompt: str) -> None:
        try:
            self._ensure_token()
            body = json.dumps(
                {
                    "model": ULTRA_MODEL,
                    "messages": [
                        {"role": "system", "content": HINT_SYSTEM},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": True,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            request = Request(
                ULTRA_CHAT_URL,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "Authorization": f"Bearer {self._token}",
                },
            )
            try:
                response = urlopen(request, context=self._context, timeout=120.0)
            except HTTPError as exc:
                self.http_status = int(exc.code)
                raw = exc.read() if exc.fp else b""
                kind = "quota" if self.http_status in {402, 429} else "error"
                self._emit(
                    {
                        "type": kind,
                        "text": redact_ultra(
                            f"HTTP {self.http_status}: {raw.decode('utf-8', errors='replace')[:300]}",
                            [self._auth_key, self._token],
                        ),
                    }
                )
                return
            except URLError as exc:
                self._emit(
                    {
                        "type": "error",
                        "text": redact_ultra(
                            f"network error: {exc.reason}",
                            [self._auth_key, self._token],
                        ),
                    }
                )
                return
            self._response = response
            self.http_status = int(response.status)
            leftover = ""
            decoder = codecs.getincrementaldecoder("utf-8")("strict")
            try:
                while not self.cancelled:
                    chunk = response.read(256)
                    if not chunk:
                        leftover += decoder.decode(b"", final=True)
                        break
                    leftover += decoder.decode(chunk)
                    parsed, leftover = parse_ultra_sse(leftover.replace("\r\n", "\n"))
                    self._consume(parsed)
                if leftover.strip() and not self.cancelled:
                    parsed, _ = parse_ultra_sse(leftover.replace("\r\n", "\n") + "\n\n")
                    self._consume(parsed)
            finally:
                response.close()
                self._response = None
            if not self.cancelled:
                self._emit({"type": "done"})
        except UltraStandError as exc:
            self._emit(
                {
                    "type": "error",
                    "text": redact_ultra(str(exc), [self._auth_key, self._token]),
                }
            )
        except Exception as exc:
            self._emit({"type": "error", "text": f"request failed: {type(exc).__name__}"})

    def _consume(self, events: list[str]) -> None:
        for event in events:
            if self.cancelled or event.strip() == "[DONE]":
                continue
            try:
                payload = json.loads(event)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("model"):
                self.response_model = str(payload.get("model"))
            self.usage = _usage_from_event(payload) or self.usage
            fragment = _content_from_event(payload)
            if fragment:
                self._emit({"type": "fragment", "text": fragment})


class GroqPollAdapter:
    name = "groq"

    def __init__(self) -> None:
        self.inner = LiveGroqProvider(system=HINT_SYSTEM)
        self.calls = 0

    def start(self, prompt: str) -> None:
        self.inner.start(0.0, prompt)
        self.calls = self.inner.calls

    def poll(self) -> list[dict]:
        return self.inner.poll(0.0)

    def cancel(self) -> None:
        self.inner.cancel()

    @property
    def response_model(self):
        return self.inner.response_model

    @property
    def http_status(self):
        return self.inner.http_status


class LiveFallbackModel:
    def __init__(self) -> None:
        self.status = ModelStatus(ULTRA_MODEL, GROQ_MODEL)
        self.ultra = LiveUltraProvider()
        self.groq = GroqPollAdapter()
        self.last_result: dict = {}

    def refresh_balance(self):
        return self.status.refresh(fetch_balance)

    def refresh_if_due(self):
        self.status.refresh_if_due(fetch_balance)

    def ask(self, question: str, on_fragment=None, cancelled=None) -> dict:
        from generation import answer_question

        ultra = LiveUltraProvider()
        groq = GroqPollAdapter()
        if cancelled is not None and cancelled.is_set():
            return {}
        ticket = self.status.begin()
        result = {}
        try:
            result = answer_question(
                ultra, groq, question, on_fragment=on_fragment, cancelled=cancelled,
                on_switch=lambda reason: self.status.switch(ticket, reason))
        finally:
            self.status.finish(ticket, result, ultra, groq)
        if cancelled is not None and cancelled.is_set():
            return {}
        result["model"] = (
            ultra.response_model if result.get("used") == "ultra" else groq.response_model
        )
        result["http_status"] = (
            ultra.http_status if result.get("used") == "ultra" else groq.http_status
        )
        self.last_result = {key: value for key, value in result.items() if key != "answer"}
        self.ultra = ultra
        self.groq = groq
        return result

    def close(self) -> None:
        self.ultra._auth_key = ""
        self.ultra._token = ""


# Keep imported names available for diagnostics without printing secrets.
__all__ = ["LiveUltraProvider", "LiveGroqProvider", "LiveFallbackModel", "GROQ_MODEL"]
