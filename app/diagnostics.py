"""Local numeric events only. No provider bodies, transcripts or device names."""
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
_path = None


def enable():
    global _path
    directory = Path(__file__).resolve().parent / ".local"
    directory.mkdir(exist_ok=True)
    _path = directory / "events.jsonl"


def event(stage, qid=None, **metrics):
    if _path is None:
        return
    row = dict(at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
               pid=os.getpid(), stage=stage)
    if isinstance(qid, str) and qid.startswith("q") and qid[1:].isdigit():
        row["id"] = qid
    for key, value in metrics.items():
        if type(value) in (int, float, bool):
            row[key] = round(value, 2) if isinstance(value, float) else value
    try:
        with _lock, _path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")
    except OSError:
        pass
