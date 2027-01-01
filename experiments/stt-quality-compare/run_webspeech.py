"""Recognize the five synthetic WAVs with Chrome Web Speech via file PCM."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from compare import QUESTIONS, apply_tech_context, evaluate_transcript, resolve_wav
from webspeech_file import FileWebSpeech, recognize_wav

STAND_DIR = Path(__file__).resolve().parent
RESULTS = STAND_DIR / "results"


def main() -> int:
    RESULTS.mkdir(exist_ok=True)
    engine = FileWebSpeech()
    items = []
    try:
        engine.start()
        if not engine.wait_ready(25.0):
            raise RuntimeError("Chrome Web Speech helper did not become ready")
        for item in QUESTIONS:
            wav = resolve_wav(item)
            heard = recognize_wav(engine, wav)
            scored = evaluate_transcript(item["id"], heard["text"])
            restored = apply_tech_context(heard["text"])
            row = {
                "id": item["id"],
                "original": item["original"],
                "wav": wav.name,
                "text": heard["text"],
                "final": heard["final"],
                "flush_used": heard["flush_used"],
                "after_audio_ms": round(heard["after_audio_ms"], 1),
                "errors": heard["errors"],
                "score": scored,
                "context_restored": restored,
                "context_score": evaluate_transcript(item["id"], restored),
            }
            items.append(row)
            sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    finally:
        engine.stop()
    report = {
        "engine": "chrome-web-speech",
        "input": "wav-pcm-file-no-speakers",
        "playback": False,
        "items": items,
    }
    path = RESULTS / "webspeech-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.write(f"wrote {path}\n")
    return 0 if len(items) == 5 else 1


if __name__ == "__main__":
    raise SystemExit(main())
