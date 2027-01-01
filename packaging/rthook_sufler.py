"""Put bundled application folders on sys.path before the EXE entry script."""

from __future__ import annotations

import sys
from pathlib import Path

if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
    root = Path(sys._MEIPASS)
    for folder in (
        root / "app",
        root / "experiments" / "gigachat-test",
        root / "experiments" / "groq-test",
        root / "experiments" / "model-fallback",
        root / "experiments" / "complete-question",
    ):
        text = str(folder)
        if text not in sys.path:
            sys.path.insert(0, text)
