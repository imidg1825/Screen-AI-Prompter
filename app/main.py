"""Minimal always-on-top prototype window."""

from __future__ import annotations

import os
import ctypes
import threading
import time
from ctypes import wintypes
import sys
import tkinter as tk
from pathlib import Path

from bundle_paths import app_dir

APP_DIR = app_dir()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from live_providers import LiveFallbackModel
from settings import load_settings
from runtime import PrototypeRuntime
from session import PrototypeSession
from stt_chrome import ChromeSttRecognizer
from stt_cloudflare import CloudflareWhisperClient
from stt_fallback import FallbackTranscriber
from stt_whisper import GroqWhisperClient, GroqWhisperRecognizer
from wasapi_loopback import WasapiLoopback
from window import PrompterWindow
from diagnostics import enable, event

WINDOW_MARKER = "ScreenPrompter.Main.Window"
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.GetPropW.restype = wintypes.HANDLE
user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]


def activate_existing():
    # A fast second click may arrive while the first process is creating Tk.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        hwnd = None
        while hwnd := user32.FindWindowExW(None, hwnd, "TkTopLevel", "Экранный суфлёр"):
            if user32.GetPropW(hwnd, WINDOW_MARKER):
                if user32.IsIconic(hwnd):
                    user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                return
        time.sleep(0.05)


class MeteredCapture(WasapiLoopback):
    def stop(self):
        super().stop()
        self.last_block = None

    def __init__(self) -> None:
        super().__init__()
        self.last_block = None

    def read(self, timeout_s: float = 0.2):
        block = super().read(timeout_s=timeout_s)
        if block is not None:
            self.last_block = block
        return block


def create_recognizer(capture, engine: str | None = None, transcriber=None):
    preferred = ""
    try:
        preferred = load_settings().get("stt") or ""
    except Exception:
        preferred = ""
    selected = (engine or os.environ.get("SUFLER_STT") or preferred or "whisper").strip().lower()
    if selected == "whisper-large-v3-turbo":
        selected = "whisper"
    if selected in {"webspeech", "web-speech", "chrome"}:
        return ChromeSttRecognizer(capture, autostart=True)
    if transcriber is None:
        transcriber = FallbackTranscriber(GroqWhisperClient(), CloudflareWhisperClient())
    return GroqWhisperRecognizer(capture, transcriber=transcriber)


def acquire_instance():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    handle = create(None, False, r"Local\ScreenPrompter.Main")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return None
    return handle  # Windows releases the handle when this process exits.


def main() -> None:
    if not acquire_instance():
        activate_existing()
        return
    enable()
    event("launch", parent=os.getppid())
    capture = MeteredCapture()
    recognizer = create_recognizer(capture)
    event("engine", whisper=isinstance(recognizer, GroqWhisperRecognizer))
    model = LiveFallbackModel()
    if isinstance(recognizer, GroqWhisperRecognizer):
        recognizer.on_limits = model.status.whisper
        from stt_cloudflare import FREE_NEURONS, CloudflareWhisperClient, readiness
        client = getattr(getattr(recognizer, "transcriber", None), "backup", None)
        left = client.remaining_neurons() if isinstance(client, CloudflareWhisperClient) else None
        model.status.set_cloudflare({
            "ready": readiness(),
            "neurons_left": left,
            "low": left is not None and left <= FREE_NEURONS * 0.1,
        })
        recognizer.on_cloudflare = model.status.set_cloudflare
    session = PrototypeSession(capture=capture, recognizer=recognizer, model=model)
    runtime = PrototypeRuntime(session, capture, recognizer)

    root = tk.Tk()
    window = PrompterWindow(root, session)
    if hasattr(model, "refresh_balance"):
        model.refresh_balance()
    root.iconbitmap(str(APP_DIR / "sufler.ico"))
    root.update_idletasks()
    hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT, Tk's native wrapper
    user32.SetPropW(hwnd, WINDOW_MARKER, 1)

    original_start = window.on_start
    original_stop = window.on_stop

    def on_start() -> None:
        if session._running:
            return
        original_start()
        if not session._running:
            return
        runtime.start()
        window.refresh()

    def on_stop() -> None:
        session.cancel_generation()
        runtime.stop()
        original_stop()

    def tick() -> None:
        root.after(50, tick)
        window.refresh()

    def heartbeat():
        event("window_alive", running=session._running)
        if hasattr(model, "refresh_if_due"):
            model.refresh_if_due()
        root.after(15000, heartbeat)

    def close():
        event("window_close")
        try:
            if session._running:
                on_stop()
        finally:
            model.close()
            root.destroy()

    def failed(*_):
        event("worker_error")
        session.status = "ошибка приложения"

    window.start_button.configure(command=on_start)
    window.stop_button.configure(command=on_stop)
    threading.excepthook = failed
    root.report_callback_exception = failed
    root.protocol("WM_DELETE_WINDOW", close)
    tick()
    heartbeat()
    try:
        root.mainloop()
    finally:
        event("mainloop_exit")


if __name__ == "__main__":
    main()
