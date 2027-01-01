"""Shared diagnostic adapter for Cloudflare fallback tests. No network on import."""

from __future__ import annotations


class ResetGroqBlock:
    """Keep production failover, but let each fragment hit the local Groq 429."""

    def __init__(self, inner) -> None:
        self.inner = inner

    def transcribe(self, wav_bytes: bytes, prompt: str = "") -> dict:
        self.inner.groq_blocked = False
        return self.inner.transcribe(wav_bytes, prompt=prompt)

    def transcribe_backup_only(self, wav_bytes: bytes, prompt: str = "") -> dict:
        return self.inner.transcribe_backup_only(wav_bytes, prompt=prompt)
