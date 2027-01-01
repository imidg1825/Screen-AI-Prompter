"""Chrome Web Speech bridge fed by WASAPI Loopback PCM. Not tab audio."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue

from bundle_paths import app_dir

APP_DIR = app_dir()
CHROME_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)
HOST = "127.0.0.1"
PORT = 8791


class ChromeSttRecognizer:
    def __init__(self, capture, autostart: bool = True) -> None:
        self.capture = capture
        self.autostart = autostart
        self.events: Queue = Queue()
        self.started = False
        self._httpd = None
        self._server_thread = None
        self._pump_thread = None
        self._chrome = None
        self._pcm_clients: list = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._flush_final = False
        self.sample_rate = 48000

    def start(self) -> None:
        if self.started:
            return
        self._stop.clear()
        self._ready.clear()
        self._flush_final = False
        self.sample_rate = int(getattr(self.capture, "sample_rate", 48000) or 48000)
        handler = self._make_handler()
        self._httpd = ThreadingHTTPServer((HOST, PORT), handler)
        self._server_thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._server_thread.start()
        self._pump_thread = threading.Thread(target=self._pump, daemon=True)
        self._pump_thread.start()
        chrome = next((path for path in CHROME_CANDIDATES if path.is_file()), None)
        if chrome is None:
            raise OSError("Google Chrome not found")
        url = f"http://{HOST}:{PORT}/"
        profile = Path(tempfile.gettempdir()) / "sufler-stt-chrome"
        profile.mkdir(parents=True, exist_ok=True)
        self._chrome = subprocess.Popen(
            [
                str(chrome),
                f"--user-data-dir={profile}",
                f"--app={url}",
                "--start-minimized",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-features=Translate",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.started = True

    def wait_ready(self, timeout_s: float = 20.0) -> bool:
        return self._ready.wait(timeout_s)

    def stop(self) -> None:
        self._stop.set()
        self.started = False
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._chrome is not None:
            self._chrome.terminate()
            try:
                self._chrome.wait(timeout=3)
            except Exception:
                self._chrome.kill()
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self._chrome.pid), "/T", "/F"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            self._chrome = None

    def request_final(self) -> None:
        """Finish the current phrase so Chrome can emit final. Session stays open."""
        self._flush_final = True

    def poll(self) -> list[dict]:
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except Empty:
                break
        return items

    def _pump(self) -> None:
        while not self._stop.is_set():
            if not getattr(self.capture, "is_capturing", lambda: False)():
                time.sleep(0.02)
                continue
            block = self.capture.read(timeout_s=0.1)
            if block is None or getattr(block, "size", 0) == 0:
                continue
            payload = block.astype("float32").tobytes()
            with self._lock:
                clients = list(self._pcm_clients)
            for client in clients:
                try:
                    client.wfile.write(payload)
                    client.wfile.flush()
                except Exception:
                    with self._lock:
                        if client in self._pcm_clients:
                            self._pcm_clients.remove(client)

    def _make_handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A003
                return

            def do_GET(self):  # noqa: N802
                if self.path == "/":
                    html = (APP_DIR / "stt_page.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                    return
                if self.path == "/config":
                    body = json.dumps(
                        {
                            "sample_rate": owner.sample_rate,
                            "autostart": owner.autostart,
                            "capture": "wasapi-loopback",
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/command":
                    flush = bool(owner._flush_final)
                    owner._flush_final = False
                    body = json.dumps({"flush": flush}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/pcm":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    with owner._lock:
                        owner._pcm_clients.append(self)
                    while not owner._stop.is_set():
                        time.sleep(0.05)
                    return
                self.send_error(404)

            def do_POST(self):  # noqa: N802
                if self.path != "/event":
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    payload = {"type": "error", "text": "bad-json"}
                if payload.get("type") == "ready":
                    owner._ready.set()
                owner.events.put(payload)
                self.send_response(204)
                self.end_headers()

        return Handler
