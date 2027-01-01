"""When to close Web Speech and when a completed question may be decided."""

from __future__ import annotations


def recognition_should_stop(
    *,
    audio_ended_at_ms: float | None,
    now_ms: float,
    last_final_at_ms: float | None,
    timeout_ms: int = 1200,
) -> bool:
    if audio_ended_at_ms is None:
        return False
    if now_ms - audio_ended_at_ms >= timeout_ms:
        return True
    return last_final_at_ms is not None and last_final_at_ms >= audio_ended_at_ms


def can_decide_question(
    *,
    audio_ended_at_ms: float | None,
    recognition_closed_at_ms: float | None,
    now_ms: float,
    end_pause_ms: int,
) -> bool:
    if audio_ended_at_ms is None or recognition_closed_at_ms is None:
        return False
    if now_ms < recognition_closed_at_ms:
        return False
    return (now_ms - audio_ended_at_ms) >= end_pause_ms
