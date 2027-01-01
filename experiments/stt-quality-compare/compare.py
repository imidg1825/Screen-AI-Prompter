"""Scoring, catalog, quota gate, and conservative technical context for STT compare."""

from __future__ import annotations

import os
import re
import wave
from pathlib import Path

STAND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = STAND_DIR.parent.parent
AUDIO_DIR = STAND_DIR / "audio"

QUESTIONS = (
    {
        "id": 1,
        "original": "Чем список отличается от кортежа в питоне?",
        "wav": "q1-list-tuple.wav",
        "source": "experiments/e2e-audio-gigachat/audio/q1-regular.wav",
        "terms": ("список", "кортеж", "питон"),
    },
    {
        "id": 2,
        "original": "Как в питоне открыть текстовый файл?",
        "wav": "q2-open-file.wav",
        "source": "experiments/stt-web-speech/q2-programming.wav",
        "terms": ("питон", "файл"),
    },
    {
        "id": 3,
        "original": "Зачем нужен цикл фор в питоне?",
        "wav": "q3-for-loop.wav",
        "source": "experiments/stt-web-speech/q5-after-silence.wav",
        "terms": ("цикл", "фор", "питон"),
    },
    {
        "id": 4,
        "original": "Что делает return в функции питона?",
        "wav": "q4-return.wav",
        "source": "%TEMP%/sufler-accept-2026-12-30/q4-return.wav",
        "terms": ("return", "функц", "питон"),
    },
    {
        "id": 5,
        "original": "Чем словарь отличается от списка в питоне?",
        "wav": "q5-dict.wav",
        "source": "%TEMP%/sufler-accept-2026-12-30/q5-dict.wav",
        "terms": ("словарь", "список", "питон"),
    },
)

PYTHON_MARKERS = ("питон", "python", "питоне", "питона", "питоном", "питону")
PROGRAMMING_MARKERS = (
    "список",
    "кортеж",
    "файл",
    "цикл",
    "функц",
    "словарь",
    "питон",
    "python",
    "фор",
    "return",
    "ретёрн",
    "ретерн",
)
FREE_RPD = 100


def normalize(text: str) -> str:
    value = (text or "").lower().replace("ё", "е")
    value = re.sub(r"[^\w\s/+-]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def has_stem(text: str, stems: tuple[str, ...]) -> bool:
    norm = normalize(text)
    return any(stem in norm for stem in stems)


def has_python(text: str) -> bool:
    return has_stem(text, PYTHON_MARKERS)


def has_programming_context(text: str) -> bool:
    norm = normalize(text)
    return any(marker in norm for marker in PROGRAMMING_MARKERS)


def resolve_wav(item: dict) -> Path:
    local = AUDIO_DIR / item["wav"]
    if local.is_file():
        return local
    source = item["source"]
    if source.startswith("%TEMP%/"):
        return Path(os.environ["TEMP"]) / source[len("%TEMP%/") :]
    return PROJECT_ROOT / source


def wav_meta(path: Path) -> dict:
    with wave.open(str(path), "rb") as handle:
        frames = handle.getnframes()
        rate = handle.getframerate()
        return {
            "channels": handle.getnchannels(),
            "sample_rate": rate,
            "sample_width": handle.getsampwidth(),
            "frames": frames,
            "duration_s": frames / float(rate) if rate else 0.0,
        }


def _has_exact_for_term(norm: str) -> bool:
    return bool(re.search(r"(^|\s)(for|фор)(\s|$)", norm))


def _has_for_term(norm: str) -> bool:
    return bool(re.search(r"(^|\s)(for|фор|форы|фора|форе)(\s|$)", norm))


def _has_return_term(norm: str) -> bool:
    return bool(re.search(r"(return|ретерн|ретёрн|ретурн)", norm))


def evaluate_transcript(question_id: int, text: str) -> dict:
    item = next(q for q in QUESTIONS if q["id"] == question_id)
    norm = normalize(text)
    errors: list[str] = []
    term_notes: dict[str, str] = {}
    python_ok = has_python(text)
    if not python_ok:
        errors.append("термин Python/питоне не сохранён")
        term_notes["python"] = "нет"
    else:
        term_notes["python"] = "есть"

    if question_id == 1:
        list_ok = has_stem(text, ("список", "списка", "списке", "списком"))
        tuple_ok = has_stem(text, ("кортеж",))
        complete = list_ok and tuple_ok
        terms_ok = complete and python_ok
        semantic_ok = complete and python_ok
        if not tuple_ok:
            errors.append("нет термина кортеж")
        if not list_ok:
            errors.append("нет термина список")
    elif question_id == 2:
        file_ok = has_stem(text, ("файл",))
        complete = file_ok and ("открыть" in norm or "открыт" in norm)
        terms_ok = python_ok and file_ok
        semantic_ok = complete and python_ok
        if not file_ok:
            errors.append("нет термина файл")
    elif question_id == 3:
        complete = "цикл" in norm
        for_ok = _has_for_term(norm)
        exact_for = _has_exact_for_term(norm)
        terms_ok = complete and exact_for and python_ok
        semantic_ok = complete and python_ok and for_ok
        if for_ok and not exact_for:
            term_notes["for/фор"] = "смысл сохранён, форма слова искажена"
            errors.append("цикл фор распознан неточно")
        elif exact_for:
            term_notes["for/фор"] = "есть"
        else:
            term_notes["for/фор"] = "нет"
            errors.append("нет термина for/фор")
    elif question_id == 4:
        complete = "функц" in norm
        return_ok = _has_return_term(norm)
        terms_ok = return_ok and python_ok and complete
        semantic_ok = return_ok and python_ok
        if return_ok:
            term_notes["return"] = "есть"
        else:
            term_notes["return"] = "нет"
            errors.append("нет термина return")
        if "функц" not in norm:
            errors.append("нет слова функция")
    else:
        dict_ok = has_stem(text, ("словар",))
        list_ok = has_stem(text, ("список", "списка", "списке", "списком"))
        complete = dict_ok and list_ok
        terms_ok = complete and python_ok
        semantic_ok = complete and python_ok
        if not dict_ok:
            errors.append("нет термина словарь")
        if not list_ok:
            errors.append("нет термина список")

    if not complete:
        errors.append("вопрос распознан не полностью")
    return {
        "id": question_id,
        "original": item["original"],
        "text": text,
        "complete": complete,
        "terms_ok": terms_ok,
        "semantic_ok": semantic_ok,
        "errors": errors,
        "term_notes": term_notes,
    }


def score_series(rows: list[dict]) -> dict:
    evaluated = [evaluate_transcript(int(row["id"]), row.get("text") or "") for row in rows]
    return {
        "total": len(evaluated),
        "complete_pass": sum(1 for item in evaluated if item["complete"]),
        "terms_pass": sum(1 for item in evaluated if item["terms_ok"]),
        "semantic_pass": sum(1 for item in evaluated if item["semantic_ok"]),
        "items": evaluated,
    }


def apply_tech_context(text: str) -> str:
    """Restore known programming mishearings only when the phrase already looks technical."""
    original = text or ""
    if not has_programming_context(original):
        return original
    restored = original
    lowered = restored.lower()
    if "петуни" in lowered and not has_python(restored):
        restored = re.sub(r"петуни[а-я]*", "питоне", restored, flags=re.IGNORECASE)
        lowered = restored.lower()
    if re.search(r"цикл\s+фор[аые]?", lowered):
        restored = re.sub(r"(цикл\s+)фор[аые]?", r"\1фор", restored, flags=re.IGNORECASE)
        lowered = restored.lower()
    if "функц" in lowered:
        restored = re.sub(r"ретирн\w*", "return", restored, flags=re.IGNORECASE)
        lowered = restored.lower()
        if "питани" in lowered and not has_python(restored):
            restored = re.sub(r"питани[а-я]*", "питона", restored, flags=re.IGNORECASE)
    return restored


def free_tier_decision(*, http_status: int | None, rate_limits: dict | None) -> dict:
    limits = rate_limits or {}
    if http_status in (401, 402, 403):
        return {
            "allow": False,
            "plan": "blocked",
            "reason": f"HTTP {http_status}: доступ или оплата не подтверждены как бесплатные",
        }
    if http_status == 429:
        return {
            "allow": False,
            "plan": "quota",
            "reason": "бесплатная квота исчерпана",
        }
    limit = limits.get("limit_requests_per_day")
    if http_status == 200 and limit == FREE_RPD:
        return {"allow": True, "plan": "free", "reason": "лимит запросов в сутки равен 100"}
    if limit is None:
        return {
            "allow": False,
            "plan": "unclear",
            "reason": "заголовок суточного лимита запросов отсутствует",
        }
    return {
        "allow": False,
        "plan": "not-free-or-unclear",
        "reason": f"суточный лимит {limit} не совпадает с бесплатными 100 запросами",
    }
