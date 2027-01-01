"""Use Cloudflare STT only when Groq is unavailable or limited."""

from __future__ import annotations

import threading
import time

PRIMARY_TIMEOUT_S = 4.0
BACKUP_TIMEOUT_S = 7.0
GROQ_BLOCK_STATUSES = {401, 402, 403, 429}


def groq_unavailable(result: dict) -> bool:
    status = result.get("http_status")
    if result.get("ok"):
        return False
    if result.get("quota") or result.get("timeout"):
        return True
    if status in {401, 402, 403, 429, 500, 502, 503, 504}:
        return True
    if status is None:
        return True
    error = str(result.get("error") or "").lower()
    return "ключ" in error or "network" in error or "лимит" in error or "тайм" in error


def groq_exhausted(result: dict) -> bool:
    status = result.get("http_status")
    return bool(result.get("quota")) or status in GROQ_BLOCK_STATUSES


def _invoke(client, wav_bytes: bytes, prompt: str, timeout_s: float) -> dict:
    try:
        return client.transcribe(wav_bytes, prompt=prompt, timeout=timeout_s)
    except TypeError:
        return client.transcribe(wav_bytes, prompt=prompt)


def call_with_deadline(client, wav_bytes: bytes, prompt: str, timeout_s: float) -> dict:
    box: dict = {}

    def run() -> None:
        try:
            box["result"] = _invoke(client, wav_bytes, prompt, timeout_s)
        except Exception as exc:
            box["result"] = {
                "ok": False,
                "text": "",
                "error": str(exc) or "ошибка STT",
                "http_status": None,
                "timeout": True,
            }

    started = time.perf_counter()
    thread = threading.Thread(target=run, daemon=True, name="stt-call")
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        return {
            "ok": False,
            "text": "",
            "error": "тайм-аут STT",
            "http_status": None,
            "timeout": True,
            "stt_ms": (time.perf_counter() - started) * 1000,
        }
    result = dict(box.get("result") or {})
    result.setdefault("stt_ms", (time.perf_counter() - started) * 1000)
    return result


class FallbackTranscriber:
    def __init__(
        self,
        primary,
        backup,
        primary_timeout_s: float = PRIMARY_TIMEOUT_S,
        backup_timeout_s: float = BACKUP_TIMEOUT_S,
    ) -> None:
        self.primary = primary
        self.backup = backup
        self.primary_timeout_s = float(primary_timeout_s)
        self.backup_timeout_s = float(backup_timeout_s)
        self.groq_blocked = False
        self.cloudflare_blocked = False

    def transcribe(self, wav_bytes: bytes, prompt: str = "") -> dict:
        if self.groq_blocked:
            return self.transcribe_backup_only(wav_bytes, prompt=prompt)
        primary = call_with_deadline(
            self.primary, wav_bytes, prompt, self.primary_timeout_s
        )
        if primary.get("ok"):
            primary = dict(primary)
            primary["used"] = "groq"
            primary["stt_source"] = "Groq Whisper"
            return primary
        if groq_exhausted(primary):
            self.groq_blocked = True
        if not groq_unavailable(primary):
            primary["used"] = "groq"
            primary["stt_source"] = "Groq Whisper"
            return primary
        backup = self.transcribe_backup_only(wav_bytes, prompt=prompt)
        backup["fallback_from"] = primary.get("http_status")
        backup["fallback_timeout"] = bool(primary.get("timeout"))
        return backup

    def transcribe_backup_only(self, wav_bytes: bytes, prompt: str = "") -> dict:
        if self.cloudflare_blocked:
            return {
                "ok": False,
                "text": "",
                "error": "бесплатная квота Cloudflare Neurons исчерпана",
                "http_status": 429,
                "quota": True,
                "used": "cloudflare",
                "stt_source": "Cloudflare Whisper",
            }
        backup = call_with_deadline(
            self.backup, wav_bytes, prompt, self.backup_timeout_s
        )
        backup = dict(backup)
        backup["used"] = "cloudflare"
        backup["stt_source"] = "Cloudflare Whisper"
        if backup.get("quota"):
            self.cloudflare_blocked = True
        return backup
