"""Speech-end and extraction tests. No live STT and no model calls."""

from __future__ import annotations

import unittest

from extractor import QuestionExtractor
from speech_end import (
    accept_recognition_text,
    recognition_should_stop,
    speech_has_ended,
)


class SpeechEndPolicyTests(unittest.TestCase):
    def test_wav_end_is_not_used_to_decide_speech_end(self) -> None:
        self.assertFalse(
            speech_has_ended(
                heard_speech=True,
                silence_ms=200,
                wav_ended=True,
                silence_needed_ms=400,
            )
        )

    def test_silence_after_speech_ends_utterance_without_wav_marker(self) -> None:
        self.assertTrue(
            speech_has_ended(
                heard_speech=True,
                silence_ms=400,
                wav_ended=False,
                silence_needed_ms=400,
            )
        )

    def test_silence_before_any_speech_does_not_end_utterance(self) -> None:
        self.assertFalse(
            speech_has_ended(
                heard_speech=False,
                silence_ms=2000,
                wav_ended=False,
                silence_needed_ms=400,
            )
        )

    def test_natural_mode_does_not_force_stop(self) -> None:
        self.assertFalse(
            recognition_should_stop(
                mode="natural",
                heard_speech=True,
                silence_ms=1500,
                wav_ended=True,
                wav_elapsed_ms=1500,
                native_final_after_silence=False,
            )
        )

    def test_forced_1200_stops_after_current_timeout(self) -> None:
        self.assertTrue(
            recognition_should_stop(
                mode="forced-1200",
                heard_speech=True,
                silence_ms=1200,
                wav_ended=True,
                wav_elapsed_ms=1200,
                native_final_after_silence=False,
            )
        )

    def test_shorter_mode_stops_on_silence_not_on_wav_clock(self) -> None:
        self.assertFalse(
            recognition_should_stop(
                mode="silence-400",
                heard_speech=True,
                silence_ms=200,
                wav_ended=True,
                wav_elapsed_ms=1200,
                native_final_after_silence=False,
            )
        )
        self.assertTrue(
            recognition_should_stop(
                mode="silence-400",
                heard_speech=True,
                silence_ms=400,
                wav_ended=False,
                wav_elapsed_ms=0,
                native_final_after_silence=False,
            )
        )

    def test_interim_is_not_promoted_to_final(self) -> None:
        self.assertIsNone(accept_recognition_text("чем список отличается", is_final=False))
        self.assertEqual(
            accept_recognition_text("чем список отличается от кортежа", is_final=True),
            "чем список отличается от кортежа",
        )


class ExtractorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.extractor = QuestionExtractor(end_pause_ms=800)

    def test_interim_does_not_extract_question(self) -> None:
        self.extractor.start_clip("q1")
        self.extractor.on_interim("чем список отличается от кортежа", 100)
        self.extractor.on_silence(900)
        self.assertEqual(self.extractor.extracted_questions(), [])

    def test_mid_question_pause_does_not_extract_unfinished_phrase(self) -> None:
        self.extractor.start_clip("q2")
        self.extractor.on_final("если в питоне список изменяемый", 300)
        self.extractor.on_silence(1200)
        self.assertEqual(self.extractor.extracted_questions(), [])
        self.extractor.on_final("чем он отличается от кортежа", 2800)
        self.extractor.on_silence(900)
        questions = self.extractor.extracted_questions()
        self.assertEqual(len(questions), 1)
        self.assertIn("если в питоне список изменяемый", questions[0].lower())
        self.assertIn("кортежа", questions[0].lower())

    def test_complete_question_is_extracted_after_silence(self) -> None:
        self.extractor.start_clip("q1")
        self.extractor.on_final("чем список отличается от кортежа в питоне", 400)
        self.extractor.on_silence(800)
        questions = self.extractor.extracted_questions()
        self.assertEqual(len(questions), 1)
        self.assertIn("кортежа", questions[0].lower())

    def test_incomplete_choice_is_not_guessed(self) -> None:
        self.extractor.start_clip("q3")
        self.extractor.on_final("выберите правильный ответ какой тип данных изменяемый", 200)
        self.extractor.on_final("вариант список", 400)
        self.extractor.on_final("вариант б кортеж", 600)
        self.extractor.on_final("вариант множества", 800)
        self.extractor.on_final("вариант г словарь", 1000)
        self.extractor.on_silence(900)
        self.assertEqual(self.extractor.extracted_questions(), [])

    def test_complete_choice_keeps_task_formulation(self) -> None:
        self.extractor.start_clip("q3")
        self.extractor.on_final(
            "выберите правильный ответ какой тип данных изменяемый",
            200,
        )
        self.extractor.on_final("вариант а список", 400)
        self.extractor.on_final("вариант б кортеж", 600)
        self.extractor.on_final("вариант в множество", 800)
        self.extractor.on_final("вариант г словарь", 1000)
        self.extractor.on_silence(900)
        questions = self.extractor.extracted_questions()
        self.assertEqual(len(questions), 1)
        text = questions[0].lower()
        self.assertIn("какой тип данных изменяемый", text)
        self.assertIn("вариант а список", text)
        self.assertIn("вариант г словарь", text)


if __name__ == "__main__":
    unittest.main()
