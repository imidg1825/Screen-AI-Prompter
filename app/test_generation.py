"""Fallback policy tests with fake providers. No live model calls."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from generation import answer_question


class ScriptedProvider:
    def __init__(self, name: str, events: list[dict]) -> None:
        self.name = name
        self.events = list(events)
        self.calls = 0
        self.cancelled = False

    def start(self, prompt: str) -> None:
        del prompt
        self.calls += 1
        self.cancelled = False

    def poll(self) -> list[dict]:
        events = self.events
        self.events = []
        return events

    def cancel(self) -> None:
        self.cancelled = True


class GenerationTests(unittest.TestCase):
    def test_stop_does_not_activate_reserve(self):
        import threading
        stop = threading.Event()
        primary = ScriptedProvider("ultra", [])
        backup = ScriptedProvider("groq", [])
        answer_question(primary, backup, "test", cancelled=stop, sleeper=lambda _: stop.set())
        self.assertTrue(primary.cancelled)
        self.assertEqual(backup.calls, 0)

    def test_no_meaningful_text_until_five_seconds(self):
        now = [0]
        primary = ScriptedProvider("ultra", [{"type":"fragment","text":" "}])
        backup = ScriptedProvider("groq", [{"type":"fragment","text":"ok"}, {"type":"done"}])
        result = answer_question(primary, backup, "test", clock=lambda:now[0],
                                 sleeper=lambda _: now.__setitem__(0, now[0]+1))
        self.assertEqual(now[0], 5)
        self.assertEqual(result["answer"], "ok")
        self.assertEqual(backup.calls, 1)

    def test_working_ultra_does_not_call_groq(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [
                {"type": "fragment", "text": "Список изменяемый."},
                {"type": "done"},
            ],
        )
        groq = ScriptedProvider("groq", [{"type": "fragment", "text": "не должен появиться"}, {"type": "done"}])
        result = answer_question(ultra, groq, "Чем список отличается от кортежа?")
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 0)
        self.assertEqual(result["used"], "ultra")
        self.assertEqual(result["answer"], "Список изменяемый.")
        self.assertFalse(result["switched"])

    def test_explicit_ultra_error_switches_to_one_groq_answer(self) -> None:
        ultra = ScriptedProvider("ultra", [{"type": "error", "text": "HTTP 500"}])
        groq = ScriptedProvider(
            "groq",
            [
                {"type": "fragment", "text": "Кортеж неизменяемый."},
                {"type": "done"},
            ],
        )
        result = answer_question(ultra, groq, "Чем список отличается от кортежа?")
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 1)
        self.assertTrue(ultra.cancelled)
        self.assertEqual(result["used"], "groq")
        self.assertEqual(result["answer"], "Кортеж неизменяемый.")
        self.assertNotIn("HTTP 500", result["answer"])

    def test_started_ultra_text_is_not_mixed_with_groq(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [
                {"type": "fragment", "text": "Список можно менять."},
                {"type": "error", "text": "stream broke"},
            ],
        )
        groq = ScriptedProvider(
            "groq",
            [{"type": "fragment", "text": "Текст резерва."}, {"type": "done"}],
        )
        result = answer_question(ultra, groq, "Чем список отличается от кортежа?")
        self.assertEqual(groq.calls, 0)
        self.assertEqual(result["answer"], "Список можно менять.")
        self.assertNotIn("Текст резерва.", result["answer"])


if __name__ == "__main__":
    unittest.main()
