"""Speech-end decisions from audio silence. WAV end is measurement only."""

from __future__ import annotations


def speech_has_ended(
    *,
    heard_speech: bool,
    silence_ms: float,
    wav_ended: bool,
    silence_needed_ms: int,
) -> bool:
    del wav_ended
    return bool(heard_speech) and silence_ms >= silence_needed_ms


def recognition_should_stop(
    *,
    mode: str,
    heard_speech: bool,
    silence_ms: float,
    wav_ended: bool,
    wav_elapsed_ms: float,
    native_final_after_silence: bool,
) -> bool:
    if mode == "natural":
        return False
    if mode == "forced-1200":
        return bool(wav_ended) and wav_elapsed_ms >= 1200 and not native_final_after_silence
    if mode == "silence-400":
        return speech_has_ended(
            heard_speech=heard_speech,
            silence_ms=silence_ms,
            wav_ended=wav_ended,
            silence_needed_ms=400,
        ) and not native_final_after_silence
    raise ValueError("unknown mode")


def accept_recognition_text(text: str, *, is_final: bool) -> str | None:
    if not is_final:
        return None
    value = (text or "").strip()
    return value or None
