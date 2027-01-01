"""Five sequential Groq GPT-OSS 120B streams. Never prints secrets."""

from __future__ import annotations

import json
import sys

from groq_stand import (
    MODEL,
    SERIES_PROMPTS,
    SHORT_SYSTEM,
    StandError,
    assert_no_secret,
    load_api_key,
    stream_chat,
)

TARGET_FIRST_FRAGMENT_MS = 2000


def _print(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def main() -> int:
    api_key = ""
    try:
        api_key = load_api_key()
        items = []
        first_times: list[float] = []
        within_target = 0
        token_total = 0
        last_limits: dict = {}
        for index, prompt in enumerate(SERIES_PROMPTS, start=1):
            result = stream_chat(api_key, prompt=prompt, model=MODEL, system=SHORT_SYSTEM)
            first_ms = result.first_fragment_ms
            if first_ms is not None:
                first_times.append(first_ms)
                if first_ms <= TARGET_FIRST_FRAGMENT_MS:
                    within_target += 1
            usage = result.usage or {}
            total_tokens = usage.get("total_tokens")
            if isinstance(total_tokens, int):
                token_total += total_tokens
            if result.rate_limits:
                last_limits = result.rate_limits
            items.append(
                {
                    "n": index,
                    "prompt": prompt,
                    "requested_model": MODEL,
                    "response_model": result.model,
                    "chat_http_status": result.chat_status,
                    "first_fragment_ms": None if first_ms is None else round(first_ms, 1),
                    "first_fragment_within_2s": None
                    if first_ms is None
                    else first_ms <= TARGET_FIRST_FRAGMENT_MS,
                    "total_ms": None
                    if result.total_ms is None
                    else round(result.total_ms, 1),
                    "fragments": result.fragments,
                    "usage": result.usage,
                    "rate_limits": result.rate_limits,
                    "error": result.error,
                    "answer": result.answer,
                }
            )
            if result.chat_status in {401, 402, 403, 429}:
                break
        report = {
            "endpoint": "https://api.groq.com/openai/v1/chat/completions",
            "requested_model": MODEL,
            "system": SHORT_SYSTEM,
            "reasoning_effort": "low",
            "include_reasoning": False,
            "tls_verified": True,
            "target_first_fragment_ms": TARGET_FIRST_FRAGMENT_MS,
            "requests": items,
            "max_first_fragment_ms": None
            if not first_times
            else round(max(first_times), 1),
            "within_2s_count": within_target,
            "request_count": len(items),
            "token_total": token_total,
            "last_rate_limits": last_limits,
        }
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        assert_no_secret(rendered, [api_key])
        _print(rendered)
        if any(item["error"] for item in items) or len(items) != len(SERIES_PROMPTS):
            return 1
        return 0
    except StandError as exc:
        message = str(exc)
        assert_no_secret(message, [api_key] if api_key else [])
        _print(json.dumps({"error": message}, ensure_ascii=False))
        return 1
    finally:
        api_key = ""


if __name__ == "__main__":
    raise SystemExit(main())
