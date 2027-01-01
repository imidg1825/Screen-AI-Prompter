"""Status lamp follows actual session and capture state."""

from __future__ import annotations

import sys
import threading
import tkinter as tk
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from session import PrototypeSession
from test_session import FakeCapture, FakeModel, FakeRecognizer
from window import PrompterWindow


class IndicatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.capture = FakeCapture()
        self.session = PrototypeSession(self.capture, FakeRecognizer(), FakeModel())
        self.window = PrompterWindow(self.root, self.session)
        self.root.update_idletasks()

    def tearDown(self) -> None:
        self.root.destroy()

    def _lamp(self):
        self.window.refresh()
        return self.window.indicator_color, self.window.indicator_var.get().lower()

    def test_idle_and_stop_are_red_and_keep_history(self) -> None:
        color, caption = self._lamp()
        self.assertEqual(color, "red")
        self.assertIn("останов", caption)
        self.window.on_start()
        self.session.feed_transcript("Что такое переменная?")
        self.window.on_stop()
        color, caption = self._lamp()
        self.assertEqual(color, "red")
        self.assertIn("останов", caption)
        self.assertTrue(self.session.history)

    def test_start_listens_yellow_only_while_capture_runs(self) -> None:
        self.window.on_start()
        color, caption = self._lamp()
        self.assertEqual(color, "yellow")
        self.assertIn("слуш", caption)
        self.capture.started = False
        color, caption = self._lamp()
        self.assertEqual(color, "red")
        self.assertTrue(caption)

    def test_ordinary_speech_stays_yellow_until_question(self) -> None:
        self.window.on_start()
        self.session.feed_transcript("сегодня хорошая погода", is_final=True)
        color, caption = self._lamp()
        self.assertEqual(color, "yellow")
        self.assertNotIn("ответ", caption)

    def test_recognized_question_is_green_then_yellow(self) -> None:
        started, release = threading.Event(), threading.Event()

        def delayed(question, on_fragment=None, cancelled=None):
            if on_fragment:
                on_fragment("Переменная хранит значение.")
            started.set()
            release.wait(2)
            return {"answer": "Переменная хранит значение."}

        self.session.model.ask = delayed
        self.window.on_start()
        worker = threading.Thread(
            target=self.session.feed_transcript, args=("Что такое переменная?",)
        )
        worker.start()
        self.assertTrue(started.wait(1))
        color, caption = self._lamp()
        self.assertEqual(color, "green")
        self.assertTrue(caption)
        release.set()
        worker.join(2)
        color, caption = self._lamp()
        self.assertEqual(color, "yellow")
        self.assertIn("слуш", caption)

    def test_error_is_red_with_reason(self) -> None:
        self.window.on_start()
        self.session.status = "ошибка запуска захвата или STT"
        color, caption = self._lamp()
        self.assertEqual(color, "red")
        self.assertIn("ошибка", caption)
        self.assertIn("захват", caption)


if __name__ == "__main__":
    unittest.main()
