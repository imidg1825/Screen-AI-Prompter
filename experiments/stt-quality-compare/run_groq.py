"""Transcribe the five synthetic acceptance WAVs with Groq Whisper. No chat models."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from compare import QUESTIONS, apply_tech_context, evaluate_transcript, free_tier_decision, resolve_wav
from groq_stt import TRANSCRIBE_MODEL, transcribe_file

STAND_DIR = Path(__file__).resolve().parent
GROQ_TEST = STAND_DIR.parent / "groq-test"
sys.path.insert(0, str(GROQ_TEST))
from groq_stand import load_api_key  # noqa: E402

RESULTS = STAND_DIR / "results"
PROMPT = (
    "Короткий учебный вопрос по программированию на Python. "
    "Правильное написание терминов: Python, питоне, питона, for, цикл for, "
    "return, список, кортеж, словарь, текстовый файл."
)


def _print(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def run_pass(api_key: str, *, prompt: str | None, label: str) -> dict:
    items = []
    last_limits = {}
    last_raw = {}
    decision = None
    for item in QUESTIONS:
        wav = resolve_wav(item)
        result = transcribe_file(api_key, wav, prompt=prompt)
        last_limits = result.rate_limits or last_limits
        last_raw = result.raw_headers or last_raw
        decision = free_tier_decision(
            http_status=result.http_status,
            rate_limits=result.rate_limits,
        )
        scored = evaluate_transcript(item["id"], result.text)
        restored = apply_tech_context(result.text)
        items.append(
            {
                "id": item["id"],
                "original": item["original"],
                "wav": wav.name,
                "http_status": result.http_status,
                "model_requested": TRANSCRIBE_MODEL,
                "model_response": result.model,
                "text": result.text,
                "after_audio_ms": None if result.total_ms is None else round(result.total_ms, 1),
                "error": result.error,
                "score": scored,
                "context_restored": restored,
                "context_score": evaluate_transcript(item["id"], restored),
                "rate_limits": result.rate_limits,
            }
        )
        _print(
            json.dumps(
                {
                    "pass": label,
                    "id": item["id"],
                    "status": result.http_status,
                    "text": result.text,
                    "ms": None if result.total_ms is None else round(result.total_ms, 1),
                    "allow_continue": decision["allow"],
                    "plan": decision["plan"],
                    "limits": result.rate_limits,
                },
                ensure_ascii=False,
            )
        )
        if not decision["allow"]:
            break
        if result.http_status != 200:
            break
    return {
        "label": label,
        "prompt_used": bool(prompt),
        "decision": decision,
        "rate_limits": last_limits,
        "raw_limit_headers": last_raw,
        "items": items,
    }


def main() -> int:
    RESULTS.mkdir(exist_ok=True)
    api_key = load_api_key()
    primary = run_pass(api_key, prompt=None, label="no-prompt")
    report = {
        "engine": "groq-whisper",
        "model": TRANSCRIBE_MODEL,
        "input": "synthetic-wav-file",
        "chat_called": False,
        "primary": primary,
    }
    if primary.get("decision", {}).get("allow") and len(primary["items"]) == 5:
        report["prompt"] = run_pass(api_key, prompt=PROMPT, label="whisper-prompt")
    path = RESULTS / "groq-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print(f"wrote {path}")
    decision = (report.get("prompt") or primary).get("decision") or {}
    return 0 if decision.get("allow") else 2


if __name__ == "__main__":
    raise SystemExit(main())
