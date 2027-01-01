"""One control request: simulated Ultra failure, live Groq fallback. Never prints secrets."""

from __future__ import annotations

import json
import sys

from fallback import ScriptedProvider, answer_with_fallback
from live_groq import LiveGroqProvider, WallClock

CONTROL_PROMPT = (
    "В Python аргументы функций передаются по значению или по ссылке? Объясни подвох."
)


def main() -> int:
    ultra = ScriptedProvider(
        "ultra",
        [{"at": 0.0, "type": "error", "http_status": 503, "text": "simulated Ultra failure"}],
    )
    groq = LiveGroqProvider()
    result = answer_with_fallback(ultra, groq, CONTROL_PROMPT, clock=WallClock())
    report = {
        "prompt": CONTROL_PROMPT,
        "ultra": "simulated failure",
        "used": result.used,
        "switched": result.switched,
        "switch_ms": None if result.switch_s is None else round(result.switch_s * 1000, 1),
        "first_text_ms": None
        if result.first_text_s is None
        else round(result.first_text_s * 1000, 1),
        "full_ms": None if result.full_s is None else round(result.full_s * 1000, 1),
        "full_from_question_end_ms": None
        if result.full_from_question_end_s is None
        else round(result.full_from_question_end_s * 1000, 1),
        "budget_ms": round(result.budget_s * 1000, 1),
        "budget_exceeded": result.budget_exceeded,
        "ultra_calls": result.ultra_calls,
        "groq_calls": result.groq_calls,
        "ultra_cancelled": ultra.cancelled,
        "groq_http_status": groq.http_status,
        "groq_model": groq.response_model,
        "usage": groq.usage,
        "rate_limits": groq.rate_limits,
        "error": result.error,
        "answer": result.answer,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    sys.stdout.write(rendered + "\n")
    if result.error or result.used != "groq" or result.groq_calls != 1 or result.ultra_calls != 1:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
