"""Resolve project folders for source runs and the frozen Windows EXE."""

from __future__ import annotations

import sys
from pathlib import Path


def project_root() -> Path:
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def app_dir() -> Path:
    return project_root() / "app"


def experiment_dir(name: str) -> Path:
    return project_root() / "experiments" / name
