"""One gated clean run: recognize first, call Ultra only if the question is intact."""

from __future__ import annotations

import re
import sys
import threading
import time
import tkinter as tk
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
from window import PrompterWindow

WAV_PATH = PROJECT_ROOT / "experiments" / "e2e-audio-gigachat" / "audio" / "q1-regular.wav"
EXPECTED = "чем список отличается от кортежа в python"
_SPACE = re.compile(r"\s+")


class HoldModel:
    def __init__(self) -> None:
        self.questions: list[str] = []

    def ask(self, question: str, on_fragment=None) -> dict:
        self.questions.append(question)
        return {"answer": "", "used": None, "first_text_s": None, "full_s": None}


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def normalize(text: str) -> str:
    value = (text or "").lower().replace("ё", "е")
    value = value.replace("питоне", "python").replace("питон", "python")
    value = value.replace("?", " ")
    return _SPACE.sub(" ", value).strip()


def question_is_clean(text: str) -> tuple[bool, str]:
    value = normalize(text)
    if not value:
        return False, "законченный вопрос не выделен"
    required = ("список", "отлич", "кортеж", "python")
    missing = [item for item in required if item not in value]
    if missing:
        return False, "в распознанном вопросе нет обязательных частей: " + ", ".join(missing)
    extras = (
        "зовут",
        "бетон",
        "петун",
        "карт",
        "ждем",
        "результат",
        "прогон",
        "привет",
    )
    found_extra = [item for item in extras if item in value]
    if found_extra:
        return False, "в вопрос попали посторонние или искажённые слова: " + ", ".join(found_extra)
    allowed = set(EXPECTED.split()) | {"в", "от", "чем"}
    tokens = value.split()
    unexpected = [token for token in tokens if token not in allowed]
    if unexpected:
        return False, "лишние слова в запросе: " + ", ".join(unexpected)
    if value != EXPECTED:
        return False, f"распознанный текст не совпал с исходным вопросом: {text}"
    return True, "исходный вопрос распознан целиком"


def ms(later: float | None, earlier: float | None) -> int | None:
    if later is None or earlier is None:
        return None
    return int(round((later - earlier) * 1000))


def main() -> None:
    capture = MeteredCapture()
    recognizer = ChromeSttRecognizer(capture, autostart=True)
    hold = HoldModel()
    session = PrototypeSession(capture=capture, recognizer=recognizer, model=hold)
    runtime = PrototypeRuntime(session, capture, recognizer)
    live_model = LiveFallbackModel()

    root = tk.Tk()
    window = PrompterWindow(root, session)
    window.start_button.configure(state="disabled")
    window.stop_button.configure(state="disabled")

    report: dict = {
        "played_once": False,
        "stt_finals": [],
        "stt_interims": [],
        "held_questions": [],
        "recognition_ok": False,
        "recognition_reason": "",
        "ultra_called": False,
    }

    def ui(fn) -> None:
        root.after(0, fn)

    def refresh() -> None:
        window.refresh()

    def run() -> None:
        play_started = play_ended = None
        first_audio_at = last_speech_at = None
        stt_final_at = question_ready_at = None
        first_text_at = full_at = None
        ultra_started_at = None
        try:
            original_poll = recognizer.poll

            def logging_poll():
                items = original_poll()
                now = time.perf_counter()
                for item in items:
                    kind = item.get("type")
                    text = item.get("text") or ""
                    if kind == "interim" and text:
                        report["stt_interims"].append(text)
                    elif kind == "final" and text:
                        report["stt_finals"].append(text)
                        report["stt_final_at"] = now
                return items

            recognizer.poll = logging_poll
            session.start()
            runtime.start()
            ui(refresh)
            if not recognizer.wait_ready(25):
                report["recognition_reason"] = "помощник распознавания не стал готов"
                session.status = "ошибка"
                ui(refresh)
                return
            time.sleep(0.8)
            recognizer.poll()
            session._detector = session._detector.__class__(end_pause_ms=session.end_pause_ms)
            hold.questions.clear()
            session.question = ""
            session.answer = ""
            runtime.heard_speech = False
            runtime.last_speech_at = None
            runtime.question_end_at = None
            runtime._closed_after_silence = False
            runtime._pending_interim = False
            runtime._last_interim_at = None
            runtime._final_requested = False
            ui(refresh)

            play_started = time.perf_counter()
            winsound.PlaySound(str(WAV_PATH), winsound.SND_FILENAME)
            play_ended = time.perf_counter()
            report["played_once"] = True

            deadline = time.perf_counter() + 12.0
            while time.perf_counter() < deadline:
                if runtime.last_speech_at is not None:
                    last_speech_at = runtime.last_speech_at
                    if first_audio_at is None:
                        first_audio_at = runtime.last_speech_at
                if report.get("stt_final_at") is not None:
                    stt_final_at = report["stt_final_at"]
                if hold.questions:
                    question_ready_at = time.perf_counter()
                    break
                time.sleep(0.05)

            report["held_questions"] = list(hold.questions)
            recognized = hold.questions[0] if hold.questions else ""
            session.question = recognized
            ok, reason = question_is_clean(recognized)
            if len(hold.questions) > 1:
                ok = False
                reason = "в сеанс попало больше одного законченного вопроса"
            report["recognition_ok"] = ok
            report["recognition_reason"] = reason
            ui(refresh)

            actual_end = last_speech_at or play_ended
            report.update(
                {
                    "wav_s": round(wav_duration_s(WAV_PATH), 3),
                    "play_started": play_started,
                    "play_ended": play_ended,
                    "actual_question_end": actual_end,
                    "capture_recognition_ms": ms(stt_final_at, play_started),
                    "question_complete_ms": ms(question_ready_at, actual_end),
                    "stt_final_from_end_ms": ms(stt_final_at, actual_end),
                    "recognized": recognized,
                }
            )

            if not ok:
                session.status = "ошибка"
                session.answer = "Распознавание не подтверждено, Ultra не вызывался."
                ui(refresh)
                return

            session.status = "отвечает"
            ui(refresh)
            ultra_started_at = time.perf_counter()

            def on_fragment(text: str) -> None:
                nonlocal first_text_at
                if text.strip() and first_text_at is None:
                    first_text_at = time.perf_counter()
                session.answer = text
                ui(refresh)

            result = live_model.ask(recognized, on_fragment=on_fragment)
            full_at = time.perf_counter()
            report["ultra_called"] = True
            session.answer = str(result.get("answer") or session.answer)
            session.last_timing = {
                "first_text_s": result.get("first_text_s"),
                "full_s": result.get("full_s"),
                "used": result.get("used"),
            }
            session.status = "ожидание"
            report.update(
                {
                    "answer": session.answer,
                    "used": result.get("used"),
                    "model": result.get("model"),
                    "http_status": result.get("http_status"),
                    "ultra_calls": result.get("ultra_calls"),
                    "groq_calls": result.get("groq_calls"),
                    "error": result.get("error"),
                    "first_text_from_end_ms": ms(first_text_at, actual_end),
                    "full_answer_from_end_ms": ms(full_at, actual_end),
                    "model_first_text_ms": None
                    if result.get("first_text_s") is None
                    else int(round(float(result["first_text_s"]) * 1000)),
                    "model_full_ms": None
                    if result.get("full_s") is None
                    else int(round(float(result["full_s"]) * 1000)),
                    "ultra_started_at": ultra_started_at,
                }
            )
            ui(refresh)
        except Exception as exc:
            report["recognition_reason"] = f"сбой прогона: {type(exc).__name__}: {exc}"
            session.status = "ошибка"
            ui(refresh)
        finally:
            runtime.stop()
            session.stop()
            live_model.close()
            report["capturing_after_stop"] = capture.is_capturing()
            print("REPORT_BEGIN", flush=True)
            for key in (
                "played_once",
                "wav_s",
                "stt_interims",
                "stt_finals",
                "held_questions",
                "recognized",
                "recognition_ok",
                "recognition_reason",
                "ultra_called",
                "capture_recognition_ms",
                "stt_final_from_end_ms",
                "question_complete_ms",
                "first_text_from_end_ms",
                "full_answer_from_end_ms",
                "model_first_text_ms",
                "model_full_ms",
                "answer",
                "used",
                "model",
                "http_status",
                "ultra_calls",
                "groq_calls",
                "error",
                "capturing_after_stop",
            ):
                print(f"{key}: {report.get(key)}", flush=True)
            print("REPORT_END", flush=True)
            ui(refresh)

    threading.Thread(target=run, daemon=True).start()

    def tick() -> None:
        window.refresh()
        root.after(100, tick)

    tick()
    root.mainloop()
    runtime.stop()
    session.stop()
    live_model.close()


if __name__ == "__main__":
    main()
