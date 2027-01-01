"""Live loop: WASAPI audio -> Chrome STT -> complete question -> model."""

from __future__ import annotations

import threading
import time

import numpy as np

SPEECH_RMS = 0.01
SILENCE_CLOSE_S = 1.2
PAUSE_CHECK_MS = 100


class PrototypeRuntime:
    def __init__(self, session, capture, recognizer) -> None:
        self.session = session
        self.capture = capture
        self.recognizer = recognizer
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_speech_at: float | None = None
        self.question_end_at: float | None = None
        self.heard_speech = False
        self._closed_after_silence = False
        self._pending_interim = False
        self._last_interim_at: float | None = None
        self._final_requested = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self.heard_speech = False
        self.last_speech_at = None
        self.question_end_at = None
        self._closed_after_silence = False
        self._pending_interim = False
        self._last_interim_at = None
        self._final_requested = False
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=0.2)
        self._thread = None

    def _run(self, stop) -> None:
        delivered = set()
        while not stop.is_set():
            now = time.perf_counter()
            for event in self.recognizer.poll():
                if stop.is_set():
                    return
                kind = event.get("type")
                text = event.get("text") or ""
                if kind == "interim" and text:
                    self.session.feed_transcript(text, is_final=False)
                    self._pending_interim = True
                    self._last_interim_at = now
                    self._final_requested = False
                elif kind == "final" and text:
                    fragment_id = event.get("question_id")
                    if fragment_id:
                        if fragment_id in delivered:
                            continue
                        delivered.add(fragment_id)
                    note_stt = getattr(self.session, "note_stt", None)
                    if callable(note_stt):
                        note_stt(event)
                    self.session.feed_transcript(text, is_final=True)
                    if stop.is_set():
                        return
                    self._pending_interim = False
                    self._final_requested = False
                    if self.question_end_at is None and self.last_speech_at is not None:
                        self.question_end_at = self.last_speech_at
                    fragment_mode = bool(getattr(self.recognizer, "fragment_mode", False))
                    if fragment_mode:
                        pause_ms = int(event.get("pause_ms") or 1200)
                        self.session.notify_pause(pause_ms)
                    elif (
                        self.last_speech_at is not None
                        and (now - self.last_speech_at) >= 0.7
                    ):
                        self.session.notify_pause(int((now - self.last_speech_at) * 1000))
                elif kind == "recognizing":
                    source = event.get("source") or ""
                    self.session.status = f"распознаёт · {source}" if source else "распознаёт"
                elif kind == "capture_error":
                    self.session.status = "ошибка захвата — Стоп, затем Старт"
                    return
                elif kind == "quota":
                    self.session.status = text or "бесплатная квота STT исчерпана"
                elif kind == "error":
                    if text in {"aborted", "no-speech"}:
                        continue
                    self.session.status = "ошибка STT" if getattr(
                        self.recognizer, "fragment_mode", False
                    ) else "ошибка"
            if getattr(self.recognizer, "fragment_mode", False):
                stop.wait(0.03)
                continue
            block = None
            if getattr(self.capture, "is_capturing", lambda: False)():
                # Recognizer pump already consumes capture; peek via last energy if present.
                block = getattr(self.recognizer, "last_block", None)
                if block is None:
                    block = getattr(self.capture, "last_block", None)
            if block is not None and getattr(block, "size", 0):
                rms = float(np.sqrt(np.mean(np.square(block.astype(np.float64)))))
                if rms >= SPEECH_RMS:
                    self.heard_speech = True
                    self.last_speech_at = now
                    self._closed_after_silence = False
                    self._final_requested = False
            if (
                self.heard_speech
                and self.last_speech_at is not None
                and (now - self.last_speech_at) >= SILENCE_CLOSE_S
                and not self._closed_after_silence
            ):
                self.question_end_at = self.last_speech_at
                pause_ms = int((now - self.last_speech_at) * 1000)
                self.session.notify_pause(pause_ms)
                self._closed_after_silence = True
            settle_s = max(0.7, float(getattr(self.session, "end_pause_ms", 700)) / 1000.0)
            if (
                self.heard_speech
                and self.last_speech_at is not None
                and (now - self.last_speech_at) >= SILENCE_CLOSE_S
                and self._pending_interim
                and not self._final_requested
                and self._last_interim_at is not None
                and (now - self._last_interim_at) >= settle_s
            ):
                request_final = getattr(self.recognizer, "request_final", None)
                if callable(request_final):
                    request_final()
                    self._final_requested = True
            time.sleep(PAUSE_CHECK_MS / 1000.0)
