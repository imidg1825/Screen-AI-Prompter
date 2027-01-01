"""Experimental Groq Whisper fragment recognizer. Audio stays in memory."""

from __future__ import annotations

import io
import json
import ssl
import sys
import threading
import time
import wave
from pathlib import Path
from queue import Empty, Queue
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np

from bundle_paths import app_dir, experiment_dir, project_root
from fragment import SILENCE_CLOSE_S, SPEECH_RMS, FragmentAssembler
from diagnostics import event

APP_DIR = app_dir()
PROJECT_ROOT = project_root()
GROQ_DIR = experiment_dir("groq-test")
if str(GROQ_DIR) not in sys.path:
    sys.path.insert(0, str(GROQ_DIR))

from groq_stand import load_api_key as load_word_api_key, redact  # noqa: E402
from secrets_store import load_saved_keys  # noqa: E402


def load_api_key():
    saved = load_saved_keys().get("groq") or ""
    return saved or load_word_api_key()

TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
TRANSCRIBE_MODEL = "whisper-large-v3-turbo"
FREE_RPD = 100
NEUTRAL_PROMPT = (
    "Русская разговорная речь. Распознай сказанное дословно, без добавления фактов."
)
USER_AGENT = "sufler-whisper-stt/1.0"
HTTP_TIMEOUT_S = 4.0


def pcm_to_wav_bytes(pcm: np.ndarray, sample_rate: int) -> bytes:
    clipped = np.clip(np.asarray(pcm, dtype=np.float32), -1.0, 1.0)
    samples = (clipped * 32767.0).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


def _header_map(headers) -> dict:
    captured = {}
    if headers is None:
        return captured
    try:
        items = headers.items()
    except Exception:
        return captured
    for key, value in items:
        name = str(key).lower()
        if name == "x-ratelimit-limit-requests":
            try:
                captured["limit_requests_per_day"] = int(value)
            except ValueError:
                pass
        elif name == "x-ratelimit-remaining-requests":
            try:
                captured["remaining_requests_per_day"] = int(value)
            except ValueError:
                pass
    return captured


class GroqWhisperClient:
    def __init__(self) -> None:
        self._api_key = ""

    def transcribe(self, wav_bytes: bytes, prompt: str = NEUTRAL_PROMPT, timeout: float | None = None) -> dict:
        started = time.perf_counter()
        wait_s = HTTP_TIMEOUT_S if timeout is None else float(timeout)
        try:
            if not self._api_key:
                self._api_key = load_api_key()
        except Exception:
            return {
                "ok": False,
                "text": "",
                "error": "ключ STT недоступен",
                "http_status": None,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "rate_limits": {},
            }
        body, content_type = _multipart(wav_bytes, prompt)
        request = Request(
            TRANSCRIBE_URL,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": content_type,
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
        )
        context = ssl.create_default_context()
        try:
            response = urlopen(request, context=context, timeout=wait_s)
        except TimeoutError:
            return {
                "ok": False,
                "text": "",
                "error": "тайм-аут Groq STT",
                "http_status": None,
                "timeout": True,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "rate_limits": {},
            }
        except HTTPError as exc:
            raw = b""
            try:
                raw = exc.read() if exc.fp else b""
            finally:
                exc.close()
            limits = _header_map(exc.headers)
            message = redact(
                f"HTTP {int(exc.code)}: {raw.decode('utf-8', errors='replace')[:300]}",
                [self._api_key],
            )
            return {
                "ok": False,
                "text": "",
                "error": message,
                "http_status": int(exc.code),
                "stt_ms": (time.perf_counter() - started) * 1000,
                "rate_limits": limits,
            }
        except URLError as exc:
            reason = str(getattr(exc, "reason", exc) or "")
            timed_out = "timed out" in reason.lower() or isinstance(exc.reason, TimeoutError)
            return {
                "ok": False,
                "text": "",
                "error": "тайм-аут Groq STT" if timed_out else redact(f"network error: {exc.reason}", [self._api_key]),
                "http_status": None,
                "timeout": timed_out,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "rate_limits": {},
            }
        raw = response.read()
        status = int(response.status)
        limits = _header_map(response.headers)
        response.close()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            payload = {}
        text = str(payload.get("text") or "").strip() if isinstance(payload, dict) else ""
        return {
            "ok": status == 200 and bool(text),
            "text": text,
            "error": None if status == 200 and text else "распознавание не дало текст",
            "http_status": status,
            "stt_ms": (time.perf_counter() - started) * 1000,
            "rate_limits": limits,
        }


def _multipart(wav_bytes: bytes, prompt: str) -> tuple[bytes, str]:
    boundary = "----suflerwhisper"
    parts = []

    def field(name: str, value: str) -> None:
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        parts.append(value.encode("utf-8"))
        parts.append(b"\r\n")

    field("model", TRANSCRIBE_MODEL)
    field("language", "ru")
    field("response_format", "json")
    field("temperature", "0")
    if prompt:
        field("prompt", prompt)
    parts.append(f"--{boundary}\r\n".encode("utf-8"))
    parts.append(
        b'Content-Disposition: form-data; name="file"; filename="fragment.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\n"
    )
    parts.append(wav_bytes)
    parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class GroqWhisperRecognizer:
    fragment_mode = True

    def __init__(
        self,
        capture,
        transcriber=None,
        silence_close_s: float = SILENCE_CLOSE_S,
        speech_rms: float = SPEECH_RMS,
    ) -> None:
        self.capture = capture
        self.transcriber = transcriber or GroqWhisperClient()
        self.silence_close_s = silence_close_s
        self.speech_rms = speech_rms
        self.events: Queue = Queue()
        self.started = False
        self.stopped = False
        self.last_block = None
        self.remaining_requests: int | None = None
        self.on_limits = None
        self.on_cloudflare = None
        self.limit_requests: int | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._assembler: FragmentAssembler | None = None
        self._busy = threading.Lock()

    def start(self) -> None:
        if self.started:
            return
        self._stop = threading.Event()
        self.events = Queue()
        jobs = Queue()
        self.stopped = False
        self.started = True
        rate = int(getattr(self.capture, "sample_rate", 48000) or 48000)
        self._assembler = FragmentAssembler(
            sample_rate=rate,
            speech_rms=self.speech_rms,
            silence_close_s=self.silence_close_s,
        )
        threading.Thread(target=self._worker, args=(jobs, self._stop, self.events),
                         daemon=True, name="whisper-stt").start()
        self._thread = threading.Thread(target=self._run, args=(jobs, self._stop, self._assembler),
                                        daemon=True, name="whisper-pcm")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.started = False
        self.stopped = True
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None
        self.last_block = None
        if self._assembler is not None:
            self._assembler.reset()
        self.events = Queue()

    def poll(self) -> list[dict]:
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except Empty:
                break
        return items

    def _run(self, jobs, stop, assembler) -> None:
        report_at = packets = voiced = peak = 0
        try:
            while not stop.is_set():
                block = self.capture.read(timeout_s=0.1)
                if stop.is_set():
                    return
                if not self.capture.is_capturing():
                    raise OSError("capture stopped")
                now = time.perf_counter()
                if block is None or not block.size:
                    fragments = assembler.flush_if_silent(now)
                else:
                    packets += 1
                    rms = assembler._rms(block)
                    peak = max(peak, rms)
                    voiced += int(rms >= self.speech_rms)
                    fragments = assembler.push(block, getattr(self.capture, "packet_at", None) or now)
                if now >= report_at:
                    event("pcm", packets=packets, voiced=voiced, max_rms_milli=peak*1000)
                    report_at = now + 2
                    packets = voiced = peak = 0
                for fragment in fragments:
                    event("fragment", fragment.fragment_id, duration_ms=fragment.duration_s*1000,
                          pause_ms=(now-fragment.speech_ended_at)*1000)
                    jobs.put(fragment)
                fragments.clear()
                fragment = None
        except Exception:
            if not stop.is_set():
                event("capture_error")
                self.events.put({"type": "capture_error"})
                stop.set()

    def _worker(self, jobs, stop, events):
        while not stop.is_set():
            try:
                fragment = jobs.get(timeout=0.1)
            except Empty:
                continue
            try:
                with self._busy:
                    if stop.is_set():
                        return
                    self._transcribe_fragment(fragment, events, stop)
            except Exception:
                event("stt_error", fragment.fragment_id)
                events.put({"type": "error"})
            finally:
                del fragment

    def _transcribe_fragment(self, fragment, events, stop) -> None:
        wav_bytes = pcm_to_wav_bytes(fragment.pcm, fragment.sample_rate)
        if stop.is_set():
            return
        event("stt_start", fragment.fragment_id)
        source = "Cloudflare Whisper" if (
            self.remaining_requests is not None and self.remaining_requests <= 0
        ) else "Groq Whisper"
        events.put({"type": "recognizing", "source": source})
        if self.remaining_requests is not None and self.remaining_requests <= 0:
            backup = getattr(self.transcriber, "transcribe_backup_only", None)
            if not callable(backup):
                event("quota", fragment.fragment_id)
                events.put({"type": "quota"})
                return
            result = backup(wav_bytes, prompt=NEUTRAL_PROMPT)
        else:
            result = self.transcriber.transcribe(wav_bytes, prompt=NEUTRAL_PROMPT)
        if stop.is_set():
            return
        event("stt_end", fragment.fragment_id, http=result.get("http_status"),
              ok=bool(result.get("ok")), stt_ms=result.get("stt_ms"),
              from_end_ms=(time.perf_counter()-fragment.speech_ended_at)*1000)
        limits = result.get("rate_limits") or {}
        if self.on_limits:
            self.on_limits(limits)
        if self.on_cloudflare and (
            result.get("used") == "cloudflare" or "neurons_left" in result
        ):
            from stt_cloudflare import FREE_NEURONS, readiness

            left = result.get("neurons_left")
            self.on_cloudflare(
                {
                    "ready": readiness(),
                    "neurons_left": left,
                    "low": left is not None and left <= FREE_NEURONS * 0.1,
                }
            )
        if "remaining_requests_per_day" in limits:
            self.remaining_requests = int(limits["remaining_requests_per_day"])
        if "limit_requests_per_day" in limits:
            self.limit_requests = int(limits["limit_requests_per_day"])
            if self.limit_requests != FREE_RPD:
                self.remaining_requests = 0
                events.put(
                    {
                        "type": "error",
                        "text": "лимит STT не подтверждён как бесплатный",
                    }
                )
                return
        status = result.get("http_status")
        used = result.get("used")
        if result.get("fallback_from") in {401, 402, 403, 429}:
            self.remaining_requests = 0
        if used != "cloudflare" and status in {401, 402, 403}:
            self.remaining_requests = 0
            events.put({"type": "error"})
            return
        if result.get("quota") or (used != "cloudflare" and status == 429):
            if used != "cloudflare":
                self.remaining_requests = 0
            events.put({"type": "quota", "text": result.get("error") or ""})
            return
        if not result.get("ok"):
            events.put({"type": "error", "text": result.get("error") or ""})
            return
        events.put(
            {
                "type": "final",
                "text": result.get("text") or "",
                "question_id": fragment.fragment_id,
                "stt_ms": result.get("stt_ms"),
                "stt_source": result.get("stt_source") or (
                    "Cloudflare Whisper" if result.get("used") == "cloudflare" else "Groq Whisper"
                ),
                "speech_ended_at": fragment.speech_ended_at,
                "pause_ms": int(self.silence_close_s * 1000),
            }
        )
