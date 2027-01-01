"""Prototype session tests. No model secrets and no saved call audio."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from session import PrototypeSession


class FakeCapture:
    method = "wasapi-loopback"

    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.start_calls = 0
        self.stop_calls = 0

    def start(self) -> None:
        self.started = True
        self.stopped = False
        self.start_calls += 1

    def stop(self) -> None:
        self.stopped = True
        self.started = False
        self.stop_calls += 1

    def is_capturing(self) -> bool:
        return self.started and not self.stopped


class FakeRecognizer:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.started = False


class FakeModel:
    def __init__(self) -> None:
        self.questions: list[str] = []

    def ask(self, question: str) -> dict:
        self.questions.append(question)
        return {
            "answer": "Кортеж неизменяемый, список можно менять.",
            "first_text_s": 0.2,
            "full_s": 0.5,
            "used": "ultra",
        }


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.capture = FakeCapture()
        self.recognizer = FakeRecognizer()
        self.model = FakeModel()
        self.session = PrototypeSession(
            capture=self.capture,
            recognizer=self.recognizer,
            model=self.model,
            end_pause_ms=700,
        )

    def test_idle_session_does_not_capture(self) -> None:
        self.assertFalse(self.capture.is_capturing())
        self.assertFalse(self.recognizer.started)
        self.assertEqual(self.session.status, "ожидание")

    def test_completed_pairs_survive_stop_and_next_start_but_not_new_instance(self):
        from unittest.mock import Mock
        self.model.ask = Mock(side_effect=[{"answer":"Первый."}, {"answer":"Второй."}])
        self.session.start()
        self.session.feed_transcript("Что такое ветер?")
        self.session.feed_transcript("Почему идёт дождь?")
        self.session.stop()
        pairs = [("Что такое ветер?", "Первый."), ("Почему идёт дождь?", "Второй.")]
        self.assertEqual(self.session.history, pairs)
        self.assertEqual((self.session.question, self.session.answer), pairs[-1])
        self.session.start()
        self.assertEqual(self.session.history, pairs)
        self.assertEqual(PrototypeSession(self.capture, self.recognizer, self.model).history, [])
        self.session.clear_history()
        self.assertFalse(self.session.history)
        self.assertTrue(self.capture.is_capturing())
        self.session.stop()
        self.assertFalse(self.session.answer)

    def test_cancelled_answer_does_not_replace_completed_pair(self):
        import threading
        self.session.start()
        self.session.feed_transcript("Что такое ветер?")
        before = (self.session.question, self.session.answer)
        started, release = threading.Event(), threading.Event()
        def delayed(question, on_fragment, cancelled):
            on_fragment("Незаконченный")
            started.set()
            release.wait(2)
            on_fragment("Поздний ответ.")
            return {"answer":"Поздний ответ."}
        self.model.ask = delayed
        thread = threading.Thread(target=self.session.feed_transcript, args=("Где север?",))
        thread.start()
        self.assertTrue(started.wait(1))
        self.session.stop()
        self.session.start()
        release.set()
        thread.join(2)
        self.assertEqual((self.session.question, self.session.answer), before)
        self.assertEqual(self.session.history, [before])
        self.session.stop()

    def test_start_begins_loopback_capture(self) -> None:
        self.session.start()
        self.assertTrue(self.capture.is_capturing())
        self.assertTrue(self.recognizer.started)
        self.assertEqual(self.session.status, "слушает")
        self.assertEqual(self.capture.method, "wasapi-loopback")

    def test_unfinished_phrase_is_not_sent(self) -> None:
        self.session.start()
        self.session.feed_transcript("чем отличается список", is_final=False)
        self.session.feed_transcript("чем отличается список", is_final=True)
        self.session.notify_pause(300)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.session.question, "")
        self.assertEqual(self.session.answer, "")

    def test_complete_question_is_sent_once_and_answer_is_shown(self) -> None:
        self.session.start()
        self.session.feed_transcript(
            "Чем отличается список от кортежа в Python?",
            is_final=True,
        )
        self.assertEqual(
            self.model.questions,
            ["Чем отличается список от кортежа в Python?"],
        )
        self.assertEqual(
            self.session.question,
            "Чем отличается список от кортежа в Python?",
        )
        self.assertEqual(
            self.session.answer,
            "Кортеж неизменяемый, список можно менять.",
        )
        self.assertEqual(self.session.status, "слушает")

    def test_choice_question_waits_for_spoken_options(self) -> None:
        self.session.start()
        self.session.feed_transcript(
            "Выберите все правильные варианты.",
            is_final=True,
        )
        self.session.notify_pause(800)
        self.assertEqual(self.model.questions, [])
        self.session.feed_transcript(
            "А список. Б кортеж. В словарь. Г множество.",
            is_final=True,
        )
        self.session.notify_pause(800)
        self.assertEqual(len(self.model.questions), 1)
        sent = self.model.questions[0].lower()
        self.assertIn("выберите все правильные", sent)
        self.assertIn("а список", sent)
        self.assertIn("б кортеж", sent)
        self.assertIn("в словарь", sent)
        self.assertIn("г множество", sent)

    def test_stop_ends_capture_and_recognition(self) -> None:
        self.session.start()
        self.session.stop()
        self.assertFalse(self.capture.is_capturing())
        self.assertTrue(self.capture.stopped)
        self.assertTrue(self.recognizer.stopped)
        self.assertEqual(self.session.status, "ожидание")

    def test_ordinary_question_is_sent_without_prior_context(self) -> None:
        self.session.start()
        self.session.feed_transcript("Что такое переменная?")
        self.assertEqual(self.model.questions, ["Что такое переменная?"])
        self.session.feed_transcript("Что такое функция?")
        self.assertEqual(self.model.questions[-1], "Что такое функция?")
        self.assertNotIn("Переменная", self.model.questions[-1])

    def test_explicit_detail_request_sends_only_last_pair_and_clears_with_history(self) -> None:
        self.session.start()
        self.session.feed_transcript("Что такое переменная?")
        last_question, last_answer = self.session.history[-1]
        self.session.feed_transcript("Можешь объяснить подробнее?")
        sent = self.model.questions[-1]
        self.assertIn("Можешь объяснить подробнее?", sent)
        self.assertIn(last_question, sent)
        self.assertIn(last_answer, sent)
        self.session.clear_history()
        self.session.feed_transcript("Расскажи подробнее?")
        self.assertEqual(self.model.questions[-1], "Расскажи подробнее?")
        leftovers = list(Path(APP_DIR).glob("*.wav")) + list(
            Path(APP_DIR).glob("*transcript*")
        )
        self.assertEqual(leftovers, [])

    def test_default_session_does_not_write_audio_or_transcript(self) -> None:
        self.session.start()
        self.session.feed_transcript(
            "Какая столица Франции?",
            is_final=True,
        )
        self.session.stop()
        leftovers = list(Path(APP_DIR).glob("*.wav")) + list(
            Path(APP_DIR).glob("*transcript*")
        )
        self.assertEqual(leftovers, [])
        self.assertFalse(self.session.saved_audio)
        self.assertFalse(self.session.saved_transcript)


if __name__ == "__main__":
    unittest.main()
