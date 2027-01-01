"""Extract completed questions from finals. Interim never extracts. No model."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from speech_end import accept_recognition_text

STAND_DIR = Path(__file__).resolve().parent
DETECTOR_DIR = STAND_DIR.parent / "complete-question"
E2E_DIR = STAND_DIR.parent / "e2e-audio-gigachat"
if str(DETECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTOR_DIR))
if str(E2E_DIR) not in sys.path:
    sys.path.insert(0, str(E2E_DIR))

from detector import QuestionDetector  # noqa: E402
from pipeline import normalize_stt_text  # noqa: E402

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


class QuestionExtractor:
    def __init__(self, end_pause_ms: int = 800) -> None:
        self.end_pause_ms = end_pause_ms
        self._detector = QuestionDetector(end_pause_ms=end_pause_ms)
        self._clip_id = ""
        self._parts: list[str] = []
        self._extracted: list[str] = []

    def start_clip(self, clip_id: str) -> None:
        self._detector = QuestionDetector(end_pause_ms=self.end_pause_ms)
        self._clip_id = clip_id
        self._parts = []
        self._extracted = []

    def on_interim(self, text: str, at_ms: float) -> None:
        del at_ms
        accepted = accept_recognition_text(text, is_final=False)
        if accepted is None:
            self._detector.feed((text or "").strip(), is_final=False)

    def on_final(self, text: str, at_ms: float) -> None:
        del at_ms
        accepted = accept_recognition_text(text, is_final=True)
        if not accepted:
            return
        piece = normalize_stt_text(accepted)
        self._parts.append(piece)
        questions = self._detector.feed(piece, is_final=True)
        if _is_choice_prompt(self.recognized_text()):
            return
        self._remember(questions)

    def on_silence(self, silence_ms: float) -> None:
        recognized = self.recognized_text()
        if _is_choice_prompt(recognized):
            if silence_ms >= self.end_pause_ms and _options_complete(recognized):
                self._remember([recognized])
            return
        questions = self._detector.mark_pause(int(silence_ms))
        self._remember(questions)

    def recognized_text(self) -> str:
        return " ".join(self._parts).strip()

    def extracted_questions(self) -> list[str]:
        return list(self._extracted)

    def _remember(self, questions: list[str]) -> None:
        for question in questions:
            if question and question not in self._extracted:
                self._extracted.append(question)
