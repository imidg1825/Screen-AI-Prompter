"""Cloudflare Workers AI Whisper fallback. Free tier only, no paid upgrade."""

from __future__ import annotations

import base64
import json
import ssl
import time
import wave
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from secrets_store import load_saved_keys, store_dir

MODEL = "@cf/openai/whisper-large-v3-turbo"
FREE_NEURONS = 10000
NEURONS_PER_MINUTE = 46.63
USER_AGENT = "sufler-cloudflare-stt/1.0"
HTTP_TIMEOUT_S = 7.0
RUN_URL = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/" + MODEL


def utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def wav_duration_s(wav_bytes: bytes) -> float:
    try:
        with wave.open(BytesIO(wav_bytes), "rb") as handle:
            rate = handle.getframerate() or 1
            return handle.getnframes() / float(rate)
    except Exception:
        return 0.0


def neurons_for(duration_s: float) -> float:
    minutes = max(0.0, float(duration_s)) / 60.0
    return round(minutes * NEURONS_PER_MINUTE, 4)


def usage_path() -> Path:
    folder = store_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "cloudflare-neurons.json"


def load_used_neurons() -> float:
    path = store_dir() / "cloudflare-neurons.json"
    if not path.is_file():
        return 0.0
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0.0
    if not isinstance(payload, dict) or payload.get("utc_day") != utc_day():
        return 0.0
    try:
        return max(0.0, float(payload.get("used") or 0))
    except (TypeError, ValueError):
        return 0.0


def save_used_neurons(used: float) -> None:
    usage_path().write_text(
        json.dumps({"utc_day": utc_day(), "used": round(float(used), 4)}, ensure_ascii=False),
        encoding="utf-8",
    )


def credentials() -> tuple[str, str]:
    saved = load_saved_keys()
    return saved.get("cloudflare_account_id") or "", saved.get("cloudflare_token") or ""


def readiness() -> str:
    account, token = credentials()
    if not account or not token:
        return "не подключён"
    return "WAV 5/5, живая цепочка нет"


class CloudflareWhisperClient:
    def __init__(self, account_id: str = "", api_token: str = "") -> None:
        self.account_id = account_id
        self.api_token = api_token
        self.used_neurons = load_used_neurons()

    def remaining_neurons(self) -> float:
        self.used_neurons = max(self.used_neurons, load_used_neurons())
        return max(0.0, FREE_NEURONS - self.used_neurons)

    def transcribe(
        self,
        wav_bytes: bytes,
        prompt: str = "",
        duration_s: float | None = None,
        timeout: float | None = None,
    ) -> dict:
        started = time.perf_counter()
        wait_s = HTTP_TIMEOUT_S if timeout is None else float(timeout)
        account = self.account_id or credentials()[0]
        token = self.api_token or credentials()[1]
        duration = wav_duration_s(wav_bytes) if duration_s is None else float(duration_s)
        cost = neurons_for(duration if duration > 0 else 1 / 60)
        if not account or not token:
            return {
                "ok": False,
                "text": "",
                "error": "реквизиты Cloudflare недоступны",
                "http_status": None,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "quota": False,
                "used": "cloudflare",
            }
        if self.remaining_neurons() < cost:
            return {
                "ok": False,
                "text": "",
                "error": "бесплатная квота Cloudflare Neurons исчерпана",
                "http_status": 429,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "quota": True,
                "used": "cloudflare",
            }
        body = {
            "audio": base64.b64encode(wav_bytes).decode("ascii"),
            "task": "transcribe",
            "language": "ru",
        }
        if prompt:
            body["initial_prompt"] = prompt
        request = Request(
            RUN_URL.format(account_id=account),
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            response = urlopen(request, context=ssl.create_default_context(), timeout=wait_s)
        except TimeoutError:
            return {
                "ok": False,
                "text": "",
                "error": "тайм-аут Cloudflare STT",
                "http_status": None,
                "timeout": True,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "quota": False,
                "used": "cloudflare",
            }
        except HTTPError as exc:
            raw = b""
            try:
                raw = exc.read() if exc.fp else b""
            finally:
                exc.close()
            message = raw.decode("utf-8", errors="replace")[:300].replace(token, "")
            status = int(exc.code)
            quota = status in {402, 429} or "neuron" in message.lower() or "quota" in message.lower()
            return {
                "ok": False,
                "text": "",
                "error": "бесплатная квота Cloudflare Neurons исчерпана" if quota else f"Cloudflare HTTP {status}",
                "http_status": status,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "quota": quota,
                "used": "cloudflare",
            }
        except URLError as exc:
            reason = str(getattr(exc, "reason", exc) or "")
            timed_out = "timed out" in reason.lower() or isinstance(getattr(exc, "reason", None), TimeoutError)
            return {
                "ok": False,
                "text": "",
                "error": "тайм-аут Cloudflare STT" if timed_out else "сеть Cloudflare недоступна",
                "http_status": None,
                "timeout": timed_out,
                "stt_ms": (time.perf_counter() - started) * 1000,
                "quota": False,
                "used": "cloudflare",
            }
        raw = response.read()
        status = int(response.status)
        response.close()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            payload = {}
        result = payload.get("result") if isinstance(payload, dict) else {}
        text = str((result or {}).get("text") or "").strip() if isinstance(result, dict) else ""
        if status == 200 and text:
            self.used_neurons += cost
            save_used_neurons(self.used_neurons)
        return {
            "ok": status == 200 and bool(text),
            "text": text,
            "error": None if status == 200 and text else "распознавание Cloudflare не дало текст",
            "http_status": status,
            "stt_ms": (time.perf_counter() - started) * 1000,
            "quota": False,
            "used": "cloudflare",
            "neurons_left": self.remaining_neurons(),
        }
