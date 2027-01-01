"""STT final diagnostic server. No model calls and no secrets."""

from __future__ import annotations

import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from extractor import QuestionExtractor

STAND_DIR = Path(__file__).resolve().parent
AUDIO_DIR = STAND_DIR.parent / "e2e-audio-gigachat" / "audio"
HOST = "127.0.0.1"
PORT = 8782

EXTRACTOR = QuestionExtractor(end_pause_ms=800)
RUN: dict = {"results": []}
CURRENT: dict | None = None


def _json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STAND_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        return

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _send(self, status: int, payload: dict) -> None:
        body = _json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/api/report":
            self._send(200, {"results": RUN["results"]})
            return
        if path.startswith("/audio/"):
            name = Path(path).name
            target = AUDIO_DIR / name
            if not target.is_file():
                self._send(404, {"error": "not found"})
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def do_POST(self) -> None:
        global CURRENT
        path = urlparse(self.path).path
        data = self._read_json()
        try:
            if path == "/api/run-start":
                RUN["results"] = []
                CURRENT = None
                self._send(200, {"ok": True})
                return
            if path == "/api/clip-start":
                EXTRACTOR.start_clip(str(data.get("clip_id") or "clip"))
                CURRENT = {
                    "mode": data.get("mode"),
                    "clip_id": data.get("clip_id"),
                    "recognized_parts": [],
                    "interim": "",
                    "extracted_question": None,
                    "wav_ended_at_ms": None,
                    "last_final_at_ms": None,
                    "final_delay_ms": None,
                    "native_final": False,
                    "promoted_interim": False,
                    "events": [],
                }
                RUN["results"].append(CURRENT)
                self._send(200, {"ok": True})
                return
            if path == "/api/event":
                if CURRENT is not None:
                    CURRENT["events"].append(data)
                self._send(200, {"ok": True})
                return
            if path == "/api/interim":
                text = str(data.get("text") or "")
                EXTRACTOR.on_interim(text, float(data.get("at_ms") or 0))
                if CURRENT is not None:
                    CURRENT["interim"] = text
                self._send(200, {"ok": True})
                return
            if path == "/api/final":
                text = str(data.get("text") or "")
                at_ms = float(data.get("at_ms") or 0)
                EXTRACTOR.on_final(text, at_ms)
                if CURRENT is not None:
                    CURRENT["recognized"] = EXTRACTOR.recognized_text()
                    CURRENT["last_final_at_ms"] = at_ms
                    CURRENT["native_final"] = True
                    CURRENT["interim"] = ""
                    ended = CURRENT.get("wav_ended_at_ms")
                    if ended is not None:
                        CURRENT["final_delay_ms"] = max(0.0, at_ms - ended)
                self._send(200, {"ok": True})
                return
            if path == "/api/wav-ended":
                at_ms = float(data.get("at_ms") or 0)
                if CURRENT is not None:
                    CURRENT["wav_ended_at_ms"] = at_ms
                    last_final = CURRENT.get("last_final_at_ms")
                    if last_final is not None:
                        CURRENT["final_delay_ms"] = max(0.0, last_final - at_ms)
                self._send(200, {"ok": True})
                return
            if path == "/api/silence":
                EXTRACTOR.on_silence(float(data.get("silence_ms") or 0))
                if CURRENT is not None:
                    questions = EXTRACTOR.extracted_questions()
                    CURRENT["extracted_question"] = questions[-1] if questions else None
                    CURRENT["extracted_questions"] = questions
                    CURRENT["recognized"] = EXTRACTOR.recognized_text()
                self._send(200, {"ok": True, "clip": CURRENT})
                return
            if path == "/api/run-stop":
                self._send(200, {"ok": True, "results": RUN["results"]})
                return
        except Exception as exc:
            self._send(500, {"error": type(exc).__name__})
            return
        self._send(404, {"error": "not found"})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"stt final stand http://{HOST}:{PORT}/", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
