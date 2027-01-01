"""One live GigaChat Ultra streaming request. Never prints secrets."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from gigachat_stand import (
    MODEL,
    PROMPT,
    SCOPE,
    StandError,
    assert_no_secret,
    load_auth_key,
    run_once,
)


def _print(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def main() -> int:
    auth_key = ""
    try:
        auth_key = load_auth_key()
        result = run_once()
        report = {
            "scope": SCOPE,
            "requested_model": MODEL,
            "prompt": PROMPT,
            "oauth_http_status": result.oauth_status,
            "chat_http_status": result.chat_status,
            "oauth_ms": None if result.oauth_ms is None else round(result.oauth_ms, 1),
            "first_fragment_ms": None
            if result.first_fragment_ms is None
            else round(result.first_fragment_ms, 1),
            "total_ms": None if result.total_ms is None else round(result.total_ms, 1),
            "response_model": result.model,
            "fragments": result.fragments,
            "tls_verified": result.tls_verified,
            "error": result.error,
            "answer": result.answer,
        }
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        assert_no_secret(rendered, [auth_key])
        _print(rendered)
        return 1 if result.error else 0
    except StandError as exc:
        message = str(exc)
        assert_no_secret(message, [auth_key] if auth_key else [])
        _print(json.dumps({"error": message}, ensure_ascii=False))
        return 1
    finally:
        auth_key = ""


if __name__ == "__main__":
    raise SystemExit(main())
