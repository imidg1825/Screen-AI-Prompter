"""GigaChat Ultra client for the e2e stand. Never prints secrets."""

from __future__ import annotations

import sys
import time
from pathlib import Path

STAND_DIR = Path(__file__).resolve().parent
GIGACHAT_DIR = STAND_DIR.parent / "gigachat-test"
if str(GIGACHAT_DIR) not in sys.path:
    sys.path.insert(0, str(GIGACHAT_DIR))

from gigachat_stand import (  # noqa: E402
    COMPARE_SYSTEM,
    MODEL,
    StandError,
    build_ssl_context,
    load_auth_key,
    request_access_token,
    stream_chat,
)


class UltraSession:
    def __init__(self) -> None:
        self._auth_key = ""
        self._token = ""
        self._context = None

    def open(self) -> dict:
        self._auth_key = load_auth_key()
        self._context = build_ssl_context()
        status, token, oauth_ms = request_access_token(
            self._auth_key, context=self._context
        )
        self._token = token
        return {"oauth_http_status": status, "oauth_ms": oauth_ms}

    def ask(self, question: str) -> dict:
        if not self._token:
            self.open()
        http_sent_at_ms = time.time() * 1000.0
        result = stream_chat(
            self._token,
            prompt=question,
            model=MODEL,
            system=COMPARE_SYSTEM,
            context=self._context,
            auth_key=self._auth_key,
        )
        first_text_at_ms = None
        if result.first_fragment_ms is not None:
            first_text_at_ms = http_sent_at_ms + float(result.first_fragment_ms)
        return {
            "answer": result.answer,
            "first_fragment_ms": result.first_fragment_ms,
            "total_ms": result.total_ms,
            "model": result.model,
            "http_status": result.chat_status,
            "error": result.error,
            "usage": result.usage,
            "http_sent_at_ms": http_sent_at_ms,
            "first_text_at_ms": first_text_at_ms,
        }

    def close(self) -> None:
        self._auth_key = ""
        self._token = ""
