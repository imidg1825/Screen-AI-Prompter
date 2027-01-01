"""One streaming request each for GigaChat Ultra and GigaChat Max. Never prints secrets."""

from __future__ import annotations

import json
import sys

from gigachat_stand import (
    COMPARE_PROMPT,
    COMPARE_SYSTEM,
    MODEL,
    MODEL_MAX,
    SCOPE,
    TARGET_FIRST_FRAGMENT_MS,
    StandError,
    assert_no_secret,
    build_ssl_context,
    load_auth_key,
    request_access_token,
    stream_chat,
)


def _print(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def _model_report(requested: str, result) -> dict:
    first_ms = result.first_fragment_ms
    return {
        "requested_model": requested,
        "response_model": result.model,
        "chat_http_status": result.chat_status,
        "first_fragment_ms": None if first_ms is None else round(first_ms, 1),
        "first_fragment_within_2s": None
        if first_ms is None
        else first_ms <= TARGET_FIRST_FRAGMENT_MS,
        "total_ms": None if result.total_ms is None else round(result.total_ms, 1),
        "fragments": result.fragments,
        "usage": result.usage,
        "error": result.error,
        "answer": result.answer,
    }


def main() -> int:
    auth_key = ""
    token = ""
    try:
        auth_key = load_auth_key()
        context = build_ssl_context()
        oauth_status, token, oauth_ms = request_access_token(auth_key, context=context)
        ultra = stream_chat(
            token,
            prompt=COMPARE_PROMPT,
            model=MODEL,
            system=COMPARE_SYSTEM,
            context=context,
            auth_key=auth_key,
        )
        maximum = stream_chat(
            token,
            prompt=COMPARE_PROMPT,
            model=MODEL_MAX,
            system=COMPARE_SYSTEM,
            context=context,
            auth_key=auth_key,
        )
        report = {
            "scope": SCOPE,
            "system": COMPARE_SYSTEM,
            "prompt": COMPARE_PROMPT,
            "oauth_http_status": oauth_status,
            "oauth_ms": round(oauth_ms, 1),
            "tls_verified": True,
            "target_first_fragment_ms": TARGET_FIRST_FRAGMENT_MS,
            "ultra": _model_report(MODEL, ultra),
            "max": _model_report(MODEL_MAX, maximum),
        }
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        assert_no_secret(rendered, [auth_key, token])
        _print(rendered)
        if ultra.error or maximum.error:
            return 1
        return 0
    except StandError as exc:
        message = str(exc)
        assert_no_secret(message, [item for item in (auth_key, token) if item])
        _print(json.dumps({"error": message}, ensure_ascii=False))
        return 1
    finally:
        auth_key = ""
        token = ""


if __name__ == "__main__":
    raise SystemExit(main())
