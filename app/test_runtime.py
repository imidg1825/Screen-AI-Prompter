"""Runtime tests for STT final delivery. Synthetic events only, no model network."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

import numpy as np

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from runtime import PrototypeRuntime
from session import PrototypeSession
from test_session import FakeCapture, FakeModel


class EnergyCapture(FakeCapture):
    def __init__(self) -> None:
        super().__init__()
        self.last_block = np.array([0.2, -0.18, 0.16], dtype=np.float32)

    def speak(self) -> None:
        self.last_block = np.array([0.2, -0.18, 0.16], dtype=np.float32)

    def silence(self) -> None:
        self.last_block = np.array([0.0, 0.0, 0.0], dtype=np.float32)


class LiveLikeRecognizer:
    """Shows phrases as interim first, like continuous Web Speech on captured audio."""

    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.flush_calls = 0
        self._events: list[dict] = []
        self._pending_interim = ""

    def start(self) -> None:
        self.started = True
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.started = False

    def push_interim(self, text: str) -> None:
        self._pending_interim = text
        self._events.append({"type": "interim", "text": text})

    def push_final(self, text: str) -> None:
        self._pending_interim = ""
        self._events.append({"type": "final", "text": text})

    def request_final(self) -> None:
        self.flush_calls += 1
        if self._pending_interim:
            text = self._pending_interim
            self._pending_interim = ""
            self._events.append({"type": "final", "text": text})

    def poll(self) -> list[dict]:
        items = self._events
        self._events = []
        return items


class RuntimeFinalDeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.capture = EnergyCapture()
        self.recognizer = LiveLikeRecognizer()
        self.model = FakeModel()
        self.session = PrototypeSession(
            capture=self.capture,
            recognizer=self.recognizer,
            model=self.model,
            end_pause_ms=700,
        )
        self.runtime = PrototypeRuntime(self.session, self.capture, self.recognizer)

    def tearDown(self) -> None:
        self.runtime.stop()
        if self.session._running:
            self.session.stop()

    def _start(self) -> None:
        self.session.start()
        self.runtime.start()
        time.sleep(0.15)

    def test_interim_phrase_is_not_sent_before_final(self) -> None:
        self._start()
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        time.sleep(0.25)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.session.question, "")
        self.assertTrue(self.session._running)

    def test_silence_after_interim_only_still_delivers_complete_question(self) -> None:
        self._start()
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        time.sleep(0.2)
        self.capture.silence()
        deadline = time.time() + 2.5
        while time.time() < deadline and not self.model.questions:
            time.sleep(0.05)
        self.assertEqual(
            self.model.questions,
            ["чем список отличается от кортежа в питоне?"],
        )
        self.assertEqual(self.session.question, "чем список отличается от кортежа в питоне?")
        self.assertTrue(self.session._running)
        self.assertTrue(self.capture.is_capturing())
        self.assertFalse(self.recognizer.stopped)

    def test_short_pause_does_not_force_final_or_close_long_question(self) -> None:
        self._start()
        self.recognizer.push_interim("если в питоне список изменяемый")
        time.sleep(0.2)
        self.capture.silence()
        time.sleep(0.5)
        self.assertEqual(self.recognizer.flush_calls, 0)
        self.assertEqual(self.model.questions, [])
        self.capture.speak()
        self.recognizer.push_interim(
            "если в питоне список изменяемый чем он отличается от кортежа"
        )
        time.sleep(0.2)
        self.assertEqual(self.model.questions, [])
        self.assertTrue(self.session._running)

    def test_delayed_interim_after_silence_still_delivers_complete_question(self) -> None:
        self._start()
        self.capture.speak()
        time.sleep(0.2)
        self.capture.silence()
        time.sleep(1.5)
        self.assertEqual(self.model.questions, [])
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        deadline = time.time() + 2.5
        while time.time() < deadline and not self.model.questions:
            time.sleep(0.05)
        self.assertEqual(
            self.model.questions,
            ["чем список отличается от кортежа в питоне?"],
        )
        self.assertTrue(self.session._running)
        self.assertTrue(self.capture.is_capturing())
        self.assertFalse(self.recognizer.stopped)

    def test_growing_delayed_interim_waits_for_the_full_phrase(self) -> None:
        self._start()
        self.capture.speak()
        time.sleep(0.2)
        self.capture.silence()
        time.sleep(1.5)
        self.recognizer.push_interim("чем список")
        time.sleep(0.25)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.recognizer.flush_calls, 0)
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        deadline = time.time() + 2.5
        while time.time() < deadline and not self.model.questions:
            time.sleep(0.05)
        self.assertEqual(
            self.model.questions,
            ["чем список отличается от кортежа в питоне?"],
        )
        self.assertTrue(self.session._running)

    def test_natural_final_still_completes_after_pause(self) -> None:
        self._start()
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        time.sleep(0.15)
        self.recognizer.push_final("чем список отличается от кортежа в питоне")
        time.sleep(0.15)
        self.capture.silence()
        deadline = time.time() + 2.5
        while time.time() < deadline and not self.model.questions:
            time.sleep(0.05)
        self.assertEqual(
            self.model.questions,
            ["чем список отличается от кортежа в питоне?"],
        )
        self.assertEqual(self.recognizer.flush_calls, 0)

    def test_aborted_after_phrase_flush_does_not_fail_or_end_session(self) -> None:
        self._start()
        self.recognizer.push_interim("чем список отличается от кортежа в питоне")
        time.sleep(0.2)
        self.capture.silence()
        deadline = time.time() + 2.5
        while time.time() < deadline and not self.model.questions:
            time.sleep(0.05)
        self.recognizer._events.append({"type": "error", "text": "aborted"})
        time.sleep(0.25)
        self.assertEqual(
            self.model.questions,
            ["чем список отличается от кортежа в питоне?"],
        )
        self.assertNotEqual(self.session.status, "ошибка")
        self.assertTrue(self.session._running)
        self.assertFalse(self.recognizer.stopped)

    def test_stop_still_ends_listening_session(self) -> None:
        self._start()
        self.runtime.stop()
        self.session.stop()
        self.assertFalse(self.capture.is_capturing())
        self.assertTrue(self.recognizer.stopped)
        self.assertEqual(self.session.status, "ожидание")


if __name__ == "__main__":
    unittest.main()
