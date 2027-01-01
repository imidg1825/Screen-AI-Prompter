"""Live Groq provider using the existing groq-test adapter. Never prints secrets."""

from __future__ import annotations

import codecs
import json
import sys
import threading
import time
from pathlib import Path
from queue import Empty, Queue
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
    STAND_DIR = Path(sys._MEIPASS) / "experiments" / "model-fallback"
else:
    STAND_DIR = Path(__file__).resolve().parent
GROQ_DIR = STAND_DIR.parent / "groq-test"
if str(GROQ_DIR) not in sys.path:
    sys.path.insert(0, str(GROQ_DIR))

from groq_stand import (  # noqa: E402
    CHAT_URL,
    MODEL,
    SHORT_SYSTEM,
    USER_AGENT,
    StandError,
    build_chat_payload,
    build_ssl_context,
    content_from_event,
    load_api_key,
    parse_rate_limit_headers,
    parse_sse_events,
    redact,
    usage_from_event,
)


def _load_runtime_key() -> str:
    app_dir = STAND_DIR.parent.parent / "app"
    if str(app_dir) not in sys.path:
        sys.path.insert(0, str(app_dir))
    try:
        from secrets_store import load_saved_keys
        saved = load_saved_keys().get("groq") or ""
        if saved:
            return saved
    except Exception:
        pass
    return load_api_key()


class WallClock:
    def __init__(self) -> None:
        self._origin = time.perf_counter()

    def now(self) -> float:
        return time.perf_counter() - self._origin

    def sleep_until(self, target: float) -> None:
        delay = target - self.now()
        if delay > 0:
            time.sleep(delay)


class LiveGroqProvider:
    name = "groq"

    def __init__(self, *, system: str = SHORT_SYSTEM) -> None:
        self.system = system
        self.calls = 0
        self.cancelled = False
        self.model = MODEL
        self.http_status: int | None = None
        self.usage: dict | None = None
        self.rate_limits: dict = {}
        self.headers_time = None
        self.response_model: str | None = None
        self._queue: Queue = Queue()
        self._thread: threading.Thread | None = None
        self._response = None
        self._done = False

    def start(self, now: float, prompt: str) -> None:
        del now
        self.calls += 1
        self.cancelled = False
        self._done = False
        self._thread = threading.Thread(
            target=self._run, args=(prompt,), daemon=True
        )
        self._thread.start()

    def poll(self, now: float) -> list[dict]:
        del now
        events: list[dict] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except Empty:
                break
        return events

    def next_event_at(self) -> float | None:
        return None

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

    def _run(self, prompt: str) -> None:
        api_key = ""
        try:
            api_key = _load_runtime_key()
            payload = build_chat_payload(prompt, model=MODEL, system=self.system)
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            request = Request(
                CHAT_URL,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": USER_AGENT,
                },
            )
            try:
                response = urlopen(
                    request, context=build_ssl_context(), timeout=120.0
                )
            except HTTPError as exc:
                self.http_status = int(exc.code)
                self.rate_limits = parse_rate_limit_headers(exc.headers)
                self.headers_time = time.strftime("%H:%M:%S")
                raw = exc.read() if exc.fp else b""
                kind = "quota" if self.http_status == 429 else "error"
                self._emit(
                    {
                        "type": kind,
                        "http_status": self.http_status,
                        "text": redact(
                            f"HTTP {self.http_status}: {raw.decode('utf-8', errors='replace')[:300]}",
                            [api_key],
                        ),
                    }
                )
                return
            except URLError as exc:
                self._emit(
                    {
                        "type": "error",
                        "text": redact(f"network error: {exc.reason}", [api_key]),
                    }
                )
                return
            self._response = response
            self.http_status = int(response.status)
            self.rate_limits = parse_rate_limit_headers(response.headers)
            self.headers_time = time.strftime("%H:%M:%S")
            leftover = ""
            decoder = codecs.getincrementaldecoder("utf-8")("strict")
            try:
                while not self.cancelled:
                    chunk = response.read(256)
                    if not chunk:
                        leftover += decoder.decode(b"", final=True)
                        break
                    leftover += decoder.decode(chunk)
                    parsed, leftover = parse_sse_events(leftover.replace("\r\n", "\n"))
                    self._consume_sse(parsed)
                if leftover.strip() and not self.cancelled:
                    parsed, _ = parse_sse_events(leftover.replace("\r\n", "\n") + "\n\n")
                    self._consume_sse(parsed)
            finally:
                response.close()
                self._response = None
            if not self.cancelled:
                self._emit({"type": "done"})
        except StandError as exc:
            self._emit({"type": "error", "text": redact(str(exc), [api_key] if api_key else [])})
        except Exception as exc:
            self._emit({"type": "error", "text": f"request failed: {type(exc).__name__}"})
        finally:
            api_key = ""
            self._done = True

    def _consume_sse(self, events: list[str]) -> None:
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
            usage = usage_from_event(payload)
            if usage:
                self.usage = usage
            fragment = content_from_event(payload)
            if fragment:
                self._emit({"type": "fragment", "text": fragment})
