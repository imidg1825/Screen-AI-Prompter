"""Extract completed questions from transcript fragments. No model calls."""

from __future__ import annotations

import re
from collections.abc import Callable

_SPACE = re.compile(r"\s+")
_VOCATIVE = re.compile(r"^[А-ЯЁA-Z][а-яёa-zA-Z\-]+,\s*")
_FILLER = re.compile(
    r"^(?:ну смотри|слушай|короче говоря|в общем|ну|смотри)(?:[, ]+|$)",
    re.IGNORECASE,
)
_LEADING_AND = re.compile(r"^и\s+", re.IGNORECASE)
_NAME_ONLY = re.compile(r"^[А-ЯЁA-Z][а-яёa-zA-Z\-]+[?!.…]*$")
_OPTION = re.compile(
    r"(?:^|[\s,;:])(?:вариант\s+)?([абвгabcd])(?:[\).\:]|\s|$)",
    re.IGNORECASE,
)
_CHOICE_PROMPT = re.compile(
    r"выбер(?:и|ите)\s+(?:все\s+)?правильн",
    re.IGNORECASE,
)
_MULTI_CONDITION = re.compile(
    r"(?:все правильн|можно выбрать несколько|несколько правильн|более одного)",
    re.IGNORECASE,
)
_INTERROGATIVE = re.compile(
    r"(?:^|\s)(?:кто|что|где|когда|почему|зачем|как|какой|какая|какие|какое|"
    r"чем|сколько|куда|откуда|зачем|можно ли|правда ли|верно ли|"
    r"означает ли|является ли|нужно ли)\b",
    re.IGNORECASE,
)
_UNFINISHED_START = re.compile(
    r"^(?:если|когда|пока|чтобы|при условии)\b",
    re.IGNORECASE,
)
_UNFINISHED_END = re.compile(
    r"(?:[,:]|\b(?:и|или|что|если|когда|чтобы|либо|при|для|без|на|в|с|к|по))$",
    re.IGNORECASE,
)
_RHETORICAL = (
    re.compile(r"это же очевидно", re.IGNORECASE),
    re.compile(r"кто бы мог подумать", re.IGNORECASE),
    re.compile(r"^ну и что[?!.…]*$", re.IGNORECASE),
    re.compile(r"понятно же", re.IGNORECASE),
    re.compile(r"^да ладно[?!.…]*$", re.IGNORECASE),
)
_REQUIRED_OPTIONS = ("а", "б", "в", "г")


def _normalize(text: str) -> str:
    return _SPACE.sub(" ", (text or "").strip())


def _strip_leaders(text: str) -> str:
    cleaned = _normalize(text)
    changed = True
    while cleaned and changed:
        changed = False
        updated = _VOCATIVE.sub("", cleaned, count=1)
        if updated != cleaned:
            cleaned = updated.strip()
            changed = True
            continue
        updated = _FILLER.sub("", cleaned, count=1)
        if updated != cleaned:
            cleaned = updated.strip(" ,")
            changed = True
            continue
        updated = _LEADING_AND.sub("", cleaned, count=1)
        if updated != cleaned:
            cleaned = updated.strip()
            changed = True
    return cleaned


def clean_question(text: str) -> str:
    cleaned = _strip_leaders(text).rstrip("?.!…")
    if cleaned:
        cleaned += "?"
    return cleaned


def _is_statement(text: str) -> bool:
    value = _normalize(text)
    if not value or "?" in value:
        return False
    return value.endswith((".", "!", "…"))


def _is_name_only(text: str) -> bool:
    value = _strip_leaders(text).rstrip("?.!… ")
    return bool(_NAME_ONLY.fullmatch(_normalize(text).rstrip() or " ")) or bool(
        value and _NAME_ONLY.fullmatch(value)
    )


def _is_rhetorical(text: str) -> bool:
    value = _strip_leaders(text)
    return any(pattern.search(value) for pattern in _RHETORICAL)


def _is_choice_prompt(text: str) -> bool:
    return bool(_CHOICE_PROMPT.search(text or ""))


def _found_options(text: str) -> set[str]:
    found = set()
    for match in _OPTION.finditer(text or ""):
        letter = match.group(1).lower()
        mapping = {"a": "а", "b": "б", "c": "в", "d": "г"}
        found.add(mapping.get(letter, letter))
    return found


def _options_complete(text: str) -> bool:
    return set(_REQUIRED_OPTIONS).issubset(_found_options(text))


def _looks_like_question(text: str) -> bool:
    value = _strip_leaders(text)
    if not value or _is_name_only(value) or _is_rhetorical(value) or _is_statement(value):
        return False
    if "?" in (text or ""):
        return True
    if _is_choice_prompt(value):
        return True
    return bool(_INTERROGATIVE.search(value))


def _is_unfinished(text: str) -> bool:
    value = _normalize(text)
    if not value:
        return False
    if _is_choice_prompt(value) and not _options_complete(value):
        return True
    if _UNFINISHED_END.search(value):
        return True
    if _UNFINISHED_START.search(value) and not _INTERROGATIVE.search(value):
        return True
    return False


class QuestionDetector:
    def __init__(
        self,
        on_complete: Callable[[str], None] | None = None,
        end_pause_ms: int = 700,
    ) -> None:
        self.on_complete = on_complete
        self.end_pause_ms = end_pause_ms
        self._buffer = ""
        self._partial = ""
        self.state = "idle"

    def feed(self, text: str, is_final: bool = True) -> list[str]:
        piece = _normalize(text)
        if not is_final:
            self._partial = piece
            if piece and self.state == "idle":
                self.state = "accumulating"
            return []
        self._partial = ""
        if piece:
            self._buffer = _normalize(f"{self._buffer} {piece}")
            self.state = (
                "collecting_options" if _is_choice_prompt(self._buffer) else "accumulating"
            )
        return self._emit_marked_questions()

    def mark_pause(self, duration_ms: int) -> list[str]:
        if duration_ms < self.end_pause_ms:
            return []
        return self._close_if_ready(force=False)

    def flush(self) -> list[str]:
        emitted = self._emit_marked_questions()
        emitted.extend(self._close_if_ready(force=True))
        self._partial = ""
        if not self._buffer:
            self.state = "idle"
        return emitted

    def _emit_marked_questions(self) -> list[str]:
        emitted: list[str] = []
        while "?" in self._buffer:
            if _is_choice_prompt(self._buffer) and not _options_complete(self._buffer):
                self.state = "collecting_options"
                break
            raw, rest = self._buffer.split("?", 1)
            candidate = _normalize(raw)
            self._buffer = _normalize(rest)
            emitted.extend(self._accept_candidate(candidate, marked=True))
        if not self._buffer and not emitted:
            self.state = "idle"
        return emitted

    def _close_if_ready(self, force: bool) -> list[str]:
        text = self._buffer
        if not text:
            self.state = "idle"
            return []
        if _is_name_only(text) or _is_rhetorical(text) or _is_statement(text):
            self._buffer = ""
            self.state = "idle"
            return []
        if _is_choice_prompt(text):
            if _options_complete(text):
                self._buffer = ""
                self.state = "idle"
                return self._accept_candidate(text, marked=False, keep_wording=True)
            self.state = "collecting_options"
            return []
        if _is_unfinished(text):
            self.state = "accumulating"
            return []
        if _looks_like_question(text):
            self._buffer = ""
            self.state = "idle"
            return self._accept_candidate(text, marked=False)
        if force:
            self._buffer = ""
            self.state = "idle"
        return []

    def _accept_candidate(
        self,
        text: str,
        *,
        marked: bool,
        keep_wording: bool = False,
    ) -> list[str]:
        if _is_name_only(text) or _is_rhetorical(text):
            return []
        if keep_wording:
            question = _strip_leaders(text)
        else:
            if not marked and not _looks_like_question(text):
                return []
            question = clean_question(text)
        if not question or question == "?":
            return []
        if self.on_complete is not None:
            self.on_complete(question)
        return [question]
