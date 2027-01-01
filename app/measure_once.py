"""One live WASAPI -> STT -> question -> model measurement. Does not save audio."""

from __future__ import annotations

import sys
import time
import wave
import winsound
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from live_providers import LiveFallbackModel
from main import MeteredCapture
from runtime import PrototypeRuntime
from session import PrototypeSession
from stt_chrome import ChromeSttRecognizer

WAV_PATH = PROJECT_ROOT / "experiments" / "e2e-audio-gigachat" / "audio" / "q1-regular.wav"


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def main() -> None:
    capture = MeteredCapture()
    recognizer = ChromeSttRecognizer(capture, autostart=True)
    model = LiveFallbackModel()
    session = PrototypeSession(capture=capture, recognizer=recognizer, model=model)
    runtime = PrototypeRuntime(session, capture, recognizer)
    play_started = None
    play_ended = None
    first_text_at = None
    full_at = None
    try:
        session.start()
        runtime.start()
        if not recognizer.wait_ready(25):
            raise SystemExit("STT helper did not become ready")
        time.sleep(3.0)
        play_started = time.perf_counter()
        winsound.PlaySound(str(WAV_PATH), winsound.SND_FILENAME)
        play_ended = time.perf_counter()
        deadline = time.perf_counter() + 20.0
        while time.perf_counter() < deadline:
            if session.first_text_at is not None and first_text_at is None:
                first_text_at = session.first_text_at
            if session.answer and session.status == "ожидание" and session.question:
                full_at = time.perf_counter()
                break
            time.sleep(0.05)
        question_end = play_ended
        print("capture_method", getattr(capture, "method", "wasapi-loopback"))
        print("wav_s", round(wav_duration_s(WAV_PATH), 3))
        print("question", session.question)
        print("answer", session.answer)
        print("status", session.status)
        print("used", (session.last_timing or {}).get("used"))
        print("model", (model.last_result or {}).get("model"))
        print("http_status", (model.last_result or {}).get("http_status"))
        print("ultra_calls", (model.last_result or {}).get("ultra_calls"))
        print("groq_calls", (model.last_result or {}).get("groq_calls"))
        if play_ended is not None and first_text_at is not None:
            print("first_text_from_wav_end_ms", round((first_text_at - question_end) * 1000))
        else:
            print("first_text_from_wav_end_ms", None)
        if play_ended is not None and full_at is not None:
            print("full_hint_from_wav_end_ms", round((full_at - question_end) * 1000))
        else:
            print("full_hint_from_wav_end_ms", None)
        print("play_started", play_started)
        print("error", (model.last_result or {}).get("error"))
    finally:
        runtime.stop()
        session.stop()
        model.close()
        print("capturing_after_stop", capture.is_capturing())


if __name__ == "__main__":
    main()
