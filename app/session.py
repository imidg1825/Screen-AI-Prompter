"""Session pipeline: Start/Stop, complete question, one short answer."""

from __future__ import annotations

import sys
import time
import inspect
import re
import threading
from diagnostics import event
from pathlib import Path
from typing import NamedTuple

from bundle_paths import app_dir, experiment_dir, project_root

APP_DIR = app_dir()
PROJECT_ROOT = project_root()
DETECTOR_DIR = experiment_dir("complete-question")
if str(DETECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTOR_DIR))

from detector import QuestionDetector, _is_choice_prompt  # noqa: E402

_MORE_DETAIL = re.compile(
    r"подробн|more detail|in more detail|explain more|tell me more|elaborate",
    re.IGNORECASE,
)


def compose_hint_prompt(question: str, last_pair: tuple[str, str] | None = None) -> str:
    if last_pair and _MORE_DETAIL.search(question or ""):
        previous_question, previous_answer = last_pair
        return (
            "Собеседник явно просит объяснить подробнее.\n"
            f"Последний вопрос: {previous_question}\n"
            f"Последний ответ: {previous_answer}\n"
            f"Текущая реплика: {question}"
        )
    return question


def _prepare_transcript(text: str) -> str:
    value = (text or "").strip()
    if "?" in value:
        return value
    first = value[:1].lower()
    if _is_choice_prompt(value) or first in {"а", "б", "в", "г", "a", "b", "c", "d"}:
        return value.rstrip(".!…")
    return value


class Hint(NamedTuple):
    question: str
    answer: str
    model: str | None


class PrototypeSession:
    def __init__(self, capture, recognizer, model, end_pause_ms: int = 700) -> None:
        self.capture = capture
        self.recognizer = recognizer
        self.model = model
        self.end_pause_ms = end_pause_ms
        self.status = "ожидание"
        self.question = ""
        self.answer = ""
        self.saved_audio = False
        self.saved_transcript = False
        self.last_timing: dict = {}
        self.question_log: list[dict] = []
        self._hints: list[Hint] = []
        self._display_lock = threading.Lock()
        self._active_request = None
        self.first_text_at: float | None = None
        self.pending_stt: dict = {}
        self._running = False
        self.cancelled = threading.Event()
        self.active_id = self.finished_at = self.speech_end = None
        self.ui_delivered = None
        self._detector = QuestionDetector(end_pause_ms=end_pause_ms)
        self._question_seq = 0

    def start(self) -> None:
        if self._running:
            return
        self.cancelled = threading.Event()
        self.active_id = self.finished_at = self.speech_end = None
        event("start")
        try:
            self.capture.start()
            event("capture_ready", rate=getattr(self.capture, "sample_rate", None),
                  channels=getattr(self.capture, "channels", None))
            self.recognizer.start()
        except Exception:
            self.stop()
            self.status = "ошибка запуска захвата или STT"
            event("start_failed")
            return
        self._detector = QuestionDetector(end_pause_ms=self.end_pause_ms)
        self._running = True
        if hasattr(self.model, "status"):
            self.model.status.reset()
        self.status = "слушает"
        self.last_timing = {}
        self.question_log = []
        self.pending_stt = {}
        self._question_seq = 0

    @property
    def history(self) -> list[tuple[str, str]]:
        with self._display_lock:
            return [(hint.question, hint.answer) for hint in self._hints]

    def _restore_last_hint(self):
        self.question, self.answer = self._hints[-1][:2] if self._hints else ("", "")

    def clear_history(self) -> None:
        with self._display_lock:
            self._hints.clear()
            if self._active_request is None:
                self.question = self.answer = ""
                self.active_id = self.finished_at = self.speech_end = None
                self.last_timing = {}

    def display_snapshot(self, offset):
        with self._display_lock:
            return (self._hints[offset:], self.question, self.answer, self.active_id,
                    self.finished_at, self.speech_end, self._active_request is not None)

    def cancel_generation(self):
        with self._display_lock:
            self.cancelled.set()
            self._active_request = None
            self.active_id = self.finished_at = self.speech_end = None
            self._restore_last_hint()

    def stop(self) -> None:
        self._running = False
        self.cancel_generation()
        if self.ui_delivered is not None:
            self.ui_delivered.set()
        try:
            self.recognizer.stop()
        finally:
            self.capture.stop()
        self.pending_stt = {}
        event("stop")
        self._detector = QuestionDetector(end_pause_ms=self.end_pause_ms)
        self.status = "ожидание"

    def feed_transcript(self, text: str, is_final: bool = True) -> None:
        if not self._running:
            return
        self.status = "распознаёт"
        emitted = self._detector.feed(_prepare_transcript(text), is_final=is_final)
        if is_final:
            event("detector", self.pending_stt.get("question_id"), emitted=len(emitted))
        self._handle_questions(emitted)
        if self._running and not emitted:
            self.status = "слушает"

    def notify_pause(self, duration_ms: int) -> None:
        if not self._running:
            return
        emitted = self._detector.mark_pause(duration_ms)
        if emitted:
            event("pause_complete", self.pending_stt.get("question_id"), emitted=len(emitted))
        self._handle_questions(emitted)

    def note_stt(self, payload: dict) -> None:
        self.pending_stt = {
            k: payload.get(k) for k in ("question_id", "speech_ended_at", "stt_ms", "stt_source")
        }

    def _handle_questions(self, questions: list[str]) -> None:
        cancelled = self.cancelled
        for question in questions:
            request = object()
            with self._display_lock:
                if cancelled.is_set():
                    return
                self.status = "отвечает"
                self.question = question
                self.answer = ""
                self.first_text_at = None
                self._question_seq += 1
                question_id = str(self.pending_stt.get("question_id") or f"q{self._question_seq}")
                speech_ended_at = self.pending_stt.get("speech_ended_at")
                self.active_id = question_id
                self.speech_end = speech_ended_at
                self.finished_at = None
                self.last_timing = {}
                self._active_request = request
            event("model_start", question_id)
            stt_ms = self.pending_stt.get("stt_ms")
            answer_started = time.perf_counter()

            def on_fragment(text: str, request=request) -> None:
                with self._display_lock:
                    if cancelled.is_set() or self._active_request is not request:
                        return
                    if text.strip() and self.first_text_at is None:
                        self.first_text_at = time.perf_counter()
                        event("first_text", question_id)
                    self.answer = text

            ask = self.model.ask
            try:
                params = inspect.signature(ask).parameters
                kwargs = {}
                if "on_fragment" in params:
                    kwargs["on_fragment"] = on_fragment
                if "cancelled" in params:
                    kwargs["cancelled"] = cancelled
                with self._display_lock:
                    last_pair = self._hints[-1][:2] if self._hints else None
                result = ask(compose_hint_prompt(question, last_pair), **kwargs) or {}
            except Exception:
                result = {"error": True}
            with self._display_lock:
                if cancelled.is_set() or self._active_request is not request:
                    return
                self.answer = str(result.get("answer") or self.answer)
                model_full_s = result.get("full_s")
                model_first_s = result.get("first_text_s")
                ended = time.perf_counter()
                first = self.first_text_at or (ended if self.answer.strip() else None)
                first_ms = (first-speech_ended_at)*1000 if first and speech_ended_at is not None else None
                total_ms = None
                if isinstance(speech_ended_at, (int, float)):
                    total_ms = (ended - float(speech_ended_at)) * 1000
                elif model_full_s is not None and stt_ms is not None:
                    total_ms = float(stt_ms) + float(model_full_s) * 1000
                self.last_timing = {
                    "question_id": question_id,
                    "first_text_s": model_first_s,
                    "full_s": model_full_s,
                    "used": result.get("used"),
                    "stt_ms": None if stt_ms is None else float(stt_ms),
                    "stt_source": self.pending_stt.get("stt_source"),
                    "model_first_ms": None if model_first_s is None else float(model_first_s) * 1000,
                    "model_full_ms": None
                    if model_full_s is None
                    else float(model_full_s) * 1000,
                    "total_from_speech_end_ms": total_ms,
                    "first_from_speech_end_ms": first_ms,
                    "answer_started_at": answer_started,
                }
                self.question_log.append(dict(self.last_timing))
                ok = bool(self.answer.strip()) and not result.get("error")
                self._active_request = None
                if ok:
                    model = result.get("model")
                    name = " ".join(model.split()) if isinstance(model, str) else None
                    self._hints.append(Hint(question, self.answer, name))
                else:
                    self._restore_last_hint()
                    self.active_id = None
                event("model_end", question_id, ok=ok, backup=result.get("used") == "groq",
                      http=result.get("http_status"), first_ms=first_ms, full_ms=total_ms)
                delivery = self.ui_delivered
                if delivery is not None:
                    delivery.clear()
                self.finished_at = ended
                self.pending_stt = {}
                if self._running:
                    self.status = "слушает" if ok else "ошибка ответа"
            if delivery is not None and ok:
                # Let Tk consume the final answer before processing another queued question.
                delivery.wait(timeout=0.25)
