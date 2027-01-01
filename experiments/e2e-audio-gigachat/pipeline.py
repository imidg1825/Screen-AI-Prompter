"""Audio transcript to one model request per completed question. No secrets."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

from wait_policy import can_decide_question

STAND_DIR = Path(__file__).resolve().parent
DETECTOR_DIR = STAND_DIR.parent / "complete-question"
if str(DETECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTOR_DIR))

from detector import QuestionDetector  # noqa: E402

_LETTER_NAMES = (
    ("бэ", "б"),
    ("вэ", "в"),
    ("гэ", "г"),
)
_CHOICE_PROMPT = re.compile(
    r"выбер(?:и|ите)\s+(?:все\s+)?правильн",
    re.IGNORECASE,
)
_OPTION = re.compile(
    r"(?:^|[\s,;:])(?:вариант\s+|буква\s+)?([абвгabcd])(?:[\).\:]|\s|$)",
    re.IGNORECASE,
)
_REQUIRED_OPTIONS = {"а", "б", "в", "г"}
_LETTER_MAP = {"a": "а", "b": "б", "c": "в", "d": "г"}


def _is_choice_prompt(text: str) -> bool:
    return bool(_CHOICE_PROMPT.search(text or ""))


def _options_complete(text: str) -> bool:
    found = set()
    for match in _OPTION.finditer(text or ""):
        letter = match.group(1).lower()
        found.add(_LETTER_MAP.get(letter, letter))
    return _REQUIRED_OPTIONS.issubset(found)


def normalize_stt_text(text: str) -> str:
    value = text or ""
    for spoken, letter in _LETTER_NAMES:
        value = value.replace(spoken, letter).replace(spoken.capitalize(), letter)
    return value


class E2EPipeline:
    def __init__(self, ask_model, end_pause_ms: int = 800, clock=None) -> None:
        self.ask_model = ask_model
        self.end_pause_ms = end_pause_ms
        self.clock = clock or time.perf_counter
        self.model_requests = 0
        self.results: list[dict] = []
        self._detector = QuestionDetector(end_pause_ms=end_pause_ms)
        self._clip: dict | None = None

    def start_clip(self, clip_id: str) -> None:
        self._detector = QuestionDetector(end_pause_ms=self.end_pause_ms)
        self._clip = {
            "clip_id": clip_id,
            "recognized_parts": [],
            "interim": "",
            "extracted_question": None,
            "answer": None,
            "model_requests": 0,
            "audio_ended_at_ms": None,
            "last_interim_at_ms": None,
            "last_final_at_ms": None,
            "recognition_closed_at_ms": None,
            "question_ready_at_ms": None,
            "http_sent_at_ms": None,
            "first_text_at_ms": None,
            "recognition_ms": None,
            "extraction_ms": None,
            "model_first_fragment_ms": None,
            "model_total_ms": None,
            "full_ms": None,
            "response_model": None,
            "http_status": None,
            "error": None,
            "sent_questions": [],
            "marks": {
                "audio_ended_at_ms": None,
                "last_interim_at_ms": None,
                "last_final_at_ms": None,
                "recognition_closed_at_ms": None,
                "question_ready_at_ms": None,
                "http_sent_at_ms": None,
                "first_text_at_ms": None,
            },
        }
        self.results.append(self._clip)

    def on_interim(self, text: str, at_ms: float) -> None:
        clip = self._require_clip()
        clip["interim"] = (text or "").strip()
        clip["last_interim_at_ms"] = at_ms
        clip["marks"]["last_interim_at_ms"] = at_ms
        self._detector.feed(clip["interim"], is_final=False)

    def on_final(self, text: str, at_ms: float) -> None:
        clip = self._require_clip()
        piece = normalize_stt_text((text or "").strip())
        if not piece:
            return
        clip["recognized_parts"].append(piece)
        clip["interim"] = ""
        clip["last_final_at_ms"] = at_ms
        clip["marks"]["last_final_at_ms"] = at_ms
        questions = self._detector.feed(piece, is_final=True)
        if _is_choice_prompt(self.recognized_text()):
            return
        self._maybe_ask(questions, at_ms)

    def on_audio_ended(self, at_ms: float) -> None:
        clip = self._require_clip()
        clip["audio_ended_at_ms"] = at_ms
        clip["marks"]["audio_ended_at_ms"] = at_ms
        self._update_recognition_latency()
        self._update_extraction_latency()
        self._refresh_full_latency()

    def on_recognition_closed(self, at_ms: float) -> None:
        clip = self._require_clip()
        clip["recognition_closed_at_ms"] = at_ms
        clip["marks"]["recognition_closed_at_ms"] = at_ms

    def on_tick(self, at_ms: float | None = None) -> None:
        clip = self._require_clip()
        if clip["audio_ended_at_ms"] is None:
            return
        now_ms = self._now_ms() if at_ms is None else at_ms
        elapsed = now_ms - clip["audio_ended_at_ms"]
        self._update_recognition_latency()
        self._update_extraction_latency()
        if not can_decide_question(
            audio_ended_at_ms=clip["audio_ended_at_ms"],
            recognition_closed_at_ms=clip["recognition_closed_at_ms"],
            now_ms=now_ms,
            end_pause_ms=self.end_pause_ms,
        ):
            return
        recognized = self.recognized_text()
        if _is_choice_prompt(recognized):
            if _options_complete(recognized):
                self._maybe_ask([recognized], now_ms)
            self._update_recognition_latency()
            self._update_extraction_latency()
            self._refresh_full_latency()
            return
        questions = self._detector.mark_pause(int(elapsed))
        if not questions:
            questions = self._detector.flush()
        self._maybe_ask(questions, now_ms)
        self._update_recognition_latency()
        self._update_extraction_latency()
        self._refresh_full_latency()

    def recognized_text(self) -> str:
        clip = self._require_clip()
        return " ".join(clip["recognized_parts"]).strip()

    def _maybe_ask(self, questions: list[str], at_ms: float) -> None:
        clip = self._require_clip()
        for question in questions:
            if question in clip["sent_questions"]:
                continue
            clip["sent_questions"].append(question)
            clip["extracted_question"] = question
            clip["question_ready_at_ms"] = at_ms
            clip["marks"]["question_ready_at_ms"] = at_ms
            self._update_extraction_latency()
            try:
                reply = self.ask_model(question)
            except Exception as exc:
                clip["error"] = type(exc).__name__
                clip["model_requests"] += 1
                self.model_requests += 1
                continue
            clip["model_requests"] += 1
            self.model_requests += 1
            clip["answer"] = reply.get("answer")
            clip["model_first_fragment_ms"] = reply.get("first_fragment_ms")
            clip["model_total_ms"] = reply.get("total_ms")
            clip["response_model"] = reply.get("model")
            clip["http_status"] = reply.get("http_status")
            clip["error"] = reply.get("error")
            clip["http_sent_at_ms"] = reply.get("http_sent_at_ms")
            clip["first_text_at_ms"] = reply.get("first_text_at_ms")
            clip["marks"]["http_sent_at_ms"] = reply.get("http_sent_at_ms")
            clip["marks"]["first_text_at_ms"] = reply.get("first_text_at_ms")
            clip["model_started_at_ms"] = at_ms
            self._refresh_full_latency()

    def _update_recognition_latency(self) -> None:
        clip = self._require_clip()
        audio_end = clip["audio_ended_at_ms"]
        last_final = clip["last_final_at_ms"]
        if audio_end is None:
            return
        if last_final is None:
            clip["recognition_ms"] = None
            return
        clip["recognition_ms"] = max(0.0, last_final - audio_end)

    def _update_extraction_latency(self) -> None:
        clip = self._require_clip()
        audio_end = clip["audio_ended_at_ms"]
        ready = clip["question_ready_at_ms"]
        if audio_end is None or ready is None:
            return
        clip["extraction_ms"] = max(0.0, ready - audio_end)

    def _refresh_full_latency(self) -> None:
        clip = self._require_clip()
        audio_end = clip["audio_ended_at_ms"]
        started = clip.get("model_started_at_ms")
        first_ms = clip["model_first_fragment_ms"]
        if audio_end is None or first_ms is None:
            return
        waited = 0.0 if started is None else max(0.0, started - audio_end)
        clip["full_ms"] = waited + float(first_ms)

    def _now_ms(self) -> float:
        return self.clock() * 1000.0

    def _require_clip(self) -> dict:
        if self._clip is None:
            raise RuntimeError("clip is not started")
        return self._clip
