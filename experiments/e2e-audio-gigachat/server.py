"""Local e2e stand server. Secrets stay on the server and are never returned."""

from __future__ import annotations

import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from model_client import UltraSession
from pipeline import E2EPipeline

STAND_DIR = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8780

SESSION = UltraSession()
PIPELINE = E2EPipeline(ask_model=SESSION.ask, end_pause_ms=800)
RUN = {
    "oauth": None,
    "clips": [],
    "error": None,
}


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
        path = urlparse(self.path).path
        if path == "/api/report":
            self._send(
                200,
                {
                    "oauth": RUN["oauth"],
                    "error": RUN["error"],
                    "model_requests": PIPELINE.model_requests,
                    "results": PIPELINE.results,
                },
            )
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        data = self._read_json()
        try:
            if path == "/api/run-start":
                SESSION.close()
                RUN["oauth"] = SESSION.open()
                RUN["error"] = None
                PIPELINE.model_requests = 0
                PIPELINE.results = []
                self._send(200, {"ok": True, "oauth": RUN["oauth"]})
                return
            if path == "/api/clip-start":
                PIPELINE.start_clip(str(data.get("clip_id") or "clip"))
                self._send(200, {"ok": True})
                return
            if path == "/api/interim":
                PIPELINE.on_interim(str(data.get("text") or ""), float(data.get("at_ms") or 0))
                self._send(200, {"ok": True, "model_requests": PIPELINE.model_requests})
                return
            if path == "/api/final":
                PIPELINE.on_final(str(data.get("text") or ""), float(data.get("at_ms") or 0))
                self._send(200, {"ok": True, "clip": PIPELINE.results[-1]})
                return
            if path == "/api/audio-ended":
                PIPELINE.on_audio_ended(float(data.get("at_ms") or 0))
                self._send(200, {"ok": True})
                return
            if path == "/api/recognition-closed":
                PIPELINE.on_recognition_closed(float(data.get("at_ms") or 0))
                self._send(200, {"ok": True})
                return
            if path == "/api/tick":
                PIPELINE.on_tick(float(data.get("at_ms") or 0))
                self._send(200, {"ok": True, "clip": PIPELINE.results[-1] if PIPELINE.results else None})
                return
            if path == "/api/run-stop":
                SESSION.close()
                self._send(200, {"ok": True, "results": PIPELINE.results})
                return
        except Exception as exc:
            RUN["error"] = type(exc).__name__
            self._send(500, {"error": type(exc).__name__})
            return
        self._send(404, {"error": "not found"})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"e2e stand http://{HOST}:{PORT}/", flush=True)
    try:
        server.serve_forever()
    finally:
        SESSION.close()
        server.server_close()


if __name__ == "__main__":
    main()
