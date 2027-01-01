"""One whole answer: Ultra first, Groq only as independent fallback."""

from __future__ import annotations

import time

FIRST_TEXT_TIMEOUT_S = 5.0


def _meaningful(text: str) -> bool:
    return bool((text or "").strip())


def _collect(
    provider,
    *,
    cancelled=None,
    timeout_s: float | None,
    sleeper,
    clock,
    on_fragment=None,
) -> tuple[str, str | None, float | None, bool]:
    parts: list[str] = []
    first_text_s: float | None = None
    started = clock()
    origin = started
    error = None
    done = False
    while not done:
        if cancelled is not None and cancelled.is_set():
            provider.cancel()
            return "", "stopped", None, False
        for event in provider.poll():
            kind = event.get("type")
            if kind == "fragment":
                text = event.get("text") or ""
                if _meaningful(text) and first_text_s is None:
                    first_text_s = clock() - origin
                if text:
                    parts.append(text)
                    if on_fragment is not None:
                        on_fragment("".join(parts))
            elif kind in {"error", "quota"}:
                error = event.get("text") or kind
                done = True
            elif kind == "done":
                done = True
        if done:
            break
        if (
            timeout_s is not None
            and first_text_s is None
            and (clock() - started) >= timeout_s
        ):
            error = "timeout"
            break
        sleeper(0.01)
    answer = "".join(parts)
    displayed = _meaningful(answer)
    if done and not displayed and error is None:
        error = "empty answer"
    return answer, error, first_text_s, displayed


def answer_question(
    primary,
    fallback,
    prompt: str,
    *,
    timeout_s: float = FIRST_TEXT_TIMEOUT_S,
    sleeper=time.sleep,
    clock=time.perf_counter,
    on_fragment=None,
    cancelled=None,
    on_switch=None,
) -> dict:
    started = clock()
    if cancelled is not None and cancelled.is_set():
        return {}
    primary.start(prompt)
    answer, error, first_text_s, displayed = _collect(
        primary,
        cancelled=cancelled,
        timeout_s=timeout_s,
        sleeper=sleeper,
        clock=clock,
        on_fragment=on_fragment,
    )
    if displayed:
        return {
            "answer": answer,
            "used": primary.name,
            "switched": False,
            "first_text_s": first_text_s,
            "full_s": clock() - started,
            "error": error,
            "ultra_calls": getattr(primary, "calls", 1),
            "groq_calls": 0,
        }
    if cancelled is not None and cancelled.is_set():
        return {}
    primary.cancel()
    if cancelled is not None and cancelled.is_set():
        return {}
    if on_switch:
        status = getattr(primary, "http_status", None)
        reason = {"timeout": "тайм-аута", "empty answer": "пустого ответа",
                  "quota": "лимита"}.get(error, "ошибки основной модели")
        if isinstance(status, int) and status >= 400:
            reason = f"HTTP {status}"
        on_switch(reason)
    fallback.start(prompt)
    fb_answer, fb_error, fb_first, fb_displayed = _collect(
        fallback,
        cancelled=cancelled,
        timeout_s=None,
        sleeper=sleeper,
        clock=clock,
        on_fragment=on_fragment,
    )
    if fb_displayed:
        return {
            "answer": fb_answer,
            "used": fallback.name,
            "switched": True,
            "first_text_s": fb_first,
            "full_s": clock() - started,
            "error": fb_error,
            "ultra_calls": getattr(primary, "calls", 1),
            "groq_calls": getattr(fallback, "calls", 1),
        }
    return {
        "answer": "",
        "used": None,
        "switched": True,
        "first_text_s": None,
        "full_s": clock() - started,
        "error": fb_error or error or "both models failed",
        "ultra_calls": getattr(primary, "calls", 1),
        "groq_calls": getattr(fallback, "calls", 1),
    }
