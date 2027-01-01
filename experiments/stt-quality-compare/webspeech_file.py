"""Feed synthetic WAV PCM into Chrome Web Speech without speaker playback."""

from __future__ import annotations

import array
import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue

STAND_DIR = Path(__file__).resolve().parent
CHROME_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)
HOST = "127.0.0.1"
PORT = 8793


def wav_float32(path: Path) -> tuple[bytes, int, float]:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError("expected mono 16-bit WAV")
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
        duration_s = handle.getnframes() / float(rate)
    samples = array.array("h")
    samples.frombytes(frames)
    floats = array.array("f", (sample / 32768.0 for sample in samples))
    return floats.tobytes(), rate, duration_s


class FileWebSpeech:
    def __init__(self) -> None:
        self.events: Queue = Queue()
        self.sample_rate = 22050
        self._httpd = None
        self._server_thread = None
        self._chrome = None
        self._pcm_clients: list = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._flush_final = False
        self._pcm_queue: Queue = Queue()
        self._pump_thread = None

    def start(self) -> None:
        self._stop.clear()
        self._ready.clear()
        handler = self._make_handler()
        self._httpd = ThreadingHTTPServer((HOST, PORT), handler)
        self._server_thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._server_thread.start()
        self._pump_thread = threading.Thread(target=self._pump, daemon=True)
        self._pump_thread.start()
        chrome = next((path for path in CHROME_CANDIDATES if path.is_file()), None)
        if chrome is None:
            raise OSError("Google Chrome not found")
        profile = Path(tempfile.gettempdir()) / "sufler-stt-quality-chrome"
        profile.mkdir(parents=True, exist_ok=True)
        self._chrome = subprocess.Popen(
            [
                str(chrome),
                f"--user-data-dir={profile}",
                f"--app=http://{HOST}:{PORT}/",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-features=Translate",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait_ready(self, timeout_s: float = 25.0) -> bool:
        return self._ready.wait(timeout_s)

    def request_final(self) -> None:
        self._flush_final = True

    def poll(self) -> list[dict]:
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except Empty:
                break
        return items

    def stream_wav(self, path: Path) -> float:
        payload, rate, duration_s = wav_float32(path)
        self.sample_rate = rate
        chunk_samples = max(1, int(rate * 0.02))
        chunk_bytes = chunk_samples * 4
        started = time.perf_counter()
        offset = 0
        while offset < len(payload) and not self._stop.is_set():
            piece = payload[offset : offset + chunk_bytes]
            self._pcm_queue.put(piece)
            offset += chunk_bytes
            target = started + (offset / 4) / rate
            delay = target - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
        return duration_s

    def stop(self) -> None:
        self._stop.set()
        self._pcm_queue.put(None)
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
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            self._chrome = None

    def _pump(self) -> None:
        while not self._stop.is_set():
            piece = self._pcm_queue.get()
            if piece is None:
                break
            with self._lock:
                clients = list(self._pcm_clients)
            for client in clients:
                try:
                    client.wfile.write(piece)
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
                    html = (STAND_DIR / "stt_page.html").read_bytes()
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
                            "autostart": True,
                            "capture": "wav-pcm-file",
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


def recognize_wav(engine: FileWebSpeech, path: Path, wait_final_s: float = 1.2) -> dict:
    engine.poll()
    duration_s = engine.stream_wav(path)
    ended = time.perf_counter()
    last_interim = ""
    final_text = ""
    flush_used = False
    errors: list[str] = []
    deadline = ended + wait_final_s
    while time.perf_counter() < deadline:
        for event in engine.poll():
            kind = event.get("type")
            text = str(event.get("text") or "")
            if kind == "interim" and text:
                last_interim = text
            elif kind == "final" and text:
                final_text = text
            elif kind == "error" and text not in ("no-speech", "aborted"):
                errors.append(text)
        if final_text:
            break
        time.sleep(0.05)
    if not final_text:
        engine.request_final()
        flush_used = True
        flush_deadline = time.perf_counter() + 3.0
        while time.perf_counter() < flush_deadline:
            for event in engine.poll():
                kind = event.get("type")
                text = str(event.get("text") or "")
                if kind == "interim" and text:
                    last_interim = text
                elif kind == "final" and text:
                    final_text = text
                elif kind == "error" and text not in ("no-speech", "aborted"):
                    errors.append(text)
            if final_text:
                break
            time.sleep(0.05)
    ready = time.perf_counter()
    text = final_text or last_interim
    return {
        "text": text,
        "final": bool(final_text),
        "flush_used": flush_used,
        "duration_s": duration_s,
        "after_audio_ms": (ready - ended) * 1000,
        "errors": errors,
        "last_interim": last_interim,
    }
