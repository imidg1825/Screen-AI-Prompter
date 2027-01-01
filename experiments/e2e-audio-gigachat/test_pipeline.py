"""Pipeline tests: one model request per completed question. No live LLM."""

from __future__ import annotations

import unittest

from pipeline import E2EPipeline
from wait_policy import can_decide_question, recognition_should_stop


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, ms: float) -> None:
        self.now += ms / 1000.0


class FakeModel:
    def __init__(self) -> None:
        self.questions: list[str] = []
        self.http_started_at_ms = 10_000.0

    def __call__(self, question: str) -> dict:
        self.questions.append(question)
        return {
            "answer": "короткий ответ",
            "first_fragment_ms": 900.0,
            "total_ms": 910.0,
            "model": "GigaChat-3-Ultra:test",
            "http_status": 200,
            "http_sent_at_ms": self.http_started_at_ms,
            "first_text_at_ms": self.http_started_at_ms + 900.0,
        }


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.model = FakeModel()
        self.pipeline = E2EPipeline(
            ask_model=self.model,
            end_pause_ms=800,
            clock=self.clock,
        )

    def test_interim_fragments_are_not_sent(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_interim("чем список", 10)
        self.pipeline.on_interim("чем список отличается от кортежа", 20)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.pipeline.model_requests, 0)

    def test_statement_is_not_sent(self) -> None:
        self.pipeline.start_clip("q4")
        self.pipeline.on_final("Список в питоне изменяемый.", 100)
        self.pipeline.on_audio_ended(120)
        self.pipeline.on_recognition_closed(200)
        self.clock.advance(900)
        self.pipeline.on_tick(1020)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.pipeline.results[-1]["extracted_question"], None)
        self.assertEqual(self.pipeline.results[-1]["model_requests"], 0)

    def test_completed_question_sends_exactly_one_request(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_interim("чем список отличается", 50)
        self.pipeline.on_final("Чем список отличается от кортежа в питоне?", 400)
        self.pipeline.on_audio_ended(420)
        self.pipeline.on_recognition_closed(430)
        self.clock.advance(50)
        self.pipeline.on_tick(470)
        self.assertEqual(len(self.model.questions), 1)
        self.assertEqual(self.pipeline.model_requests, 1)
        self.assertIn("кортежа", self.model.questions[0].lower())

    def test_mid_question_pause_does_not_send_early(self) -> None:
        self.pipeline.start_clip("q2")
        self.pipeline.on_final("Если в питоне список изменяемый", 300)
        self.clock.advance(400)
        self.pipeline.on_tick(700)
        self.assertEqual(self.model.questions, [])
        self.pipeline.on_final("чем он отличается от кортежа?", 1800)
        self.pipeline.on_audio_ended(1850)
        self.pipeline.on_recognition_closed(1900)
        self.clock.advance(50)
        self.pipeline.on_tick(1950)
        self.assertEqual(len(self.model.questions), 1)
        question = self.model.questions[0].lower()
        self.assertIn("если в питоне список изменяемый", question)
        self.assertIn("кортежа", question)

    def test_choice_question_waits_for_all_options(self) -> None:
        self.pipeline.start_clip("q3")
        self.pipeline.on_final("Выберите правильный ответ", 200)
        self.pipeline.on_final("А список", 400)
        self.pipeline.on_final("Б кортеж", 600)
        self.pipeline.on_final("В множество", 800)
        self.clock.advance(900)
        self.pipeline.on_tick(1700)
        self.assertEqual(self.model.questions, [])
        self.pipeline.on_final("Г словарь", 1000)
        self.pipeline.on_audio_ended(1100)
        self.pipeline.on_recognition_closed(1150)
        self.clock.advance(900)
        self.pipeline.on_tick(2000)
        self.assertEqual(len(self.model.questions), 1)
        question = self.model.questions[0]
        for part in ("Выберите правильный ответ", "А список", "Б кортеж", "В множество", "Г словарь"):
            self.assertIn(part, question)

    def test_second_final_does_not_send_duplicate_request(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_final("Чем список отличается от кортежа в питоне?", 400)
        self.pipeline.on_audio_ended(420)
        self.pipeline.on_recognition_closed(430)
        self.clock.advance(50)
        self.pipeline.on_tick(470)
        self.pipeline.on_final("Чем список отличается от кортежа в питоне?", 500)
        self.clock.advance(900)
        self.pipeline.on_tick(1400)
        self.assertEqual(len(self.model.questions), 1)

    def test_spoken_letter_names_complete_choice_question(self) -> None:
        self.pipeline.start_clip("q3")
        self.pipeline.on_final("Выберите правильный ответ", 200)
        self.pipeline.on_final("буква а список", 400)
        self.pipeline.on_final("буква бэ кортеж", 600)
        self.pipeline.on_final("буква вэ множество", 800)
        self.pipeline.on_final("буква гэ словарь", 1000)
        self.pipeline.on_audio_ended(1100)
        self.pipeline.on_recognition_closed(1150)
        self.pipeline.on_tick(2000)
        self.assertEqual(len(self.model.questions), 1)
        question = self.model.questions[0].lower()
        self.assertIn(" а ", " " + question + " ")
        self.assertIn(" б ", " " + question + " ")
        self.assertIn(" в ", " " + question + " ")
        self.assertIn(" г ", " " + question + " ")

    def test_latencies_are_recorded_separately(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_final("Чем список отличается от кортежа в питоне?", 350)
        self.pipeline.on_audio_ended(400)
        self.pipeline.on_recognition_closed(410)
        self.clock.advance(80)
        self.pipeline.on_tick(480)
        result = self.pipeline.results[-1]
        self.assertIsNotNone(result["recognition_ms"])
        self.assertIsNotNone(result["extraction_ms"])
        self.assertEqual(result["model_first_fragment_ms"], 900.0)
        self.assertIsNotNone(result["full_ms"])
        self.assertGreaterEqual(result["full_ms"], result["model_first_fragment_ms"])

    def test_timeline_marks_are_recorded(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_interim("чем список отличается", 200)
        self.pipeline.on_final("чем список отличается от кортежа в питоне", 350)
        self.pipeline.on_audio_ended(400)
        self.pipeline.on_recognition_closed(420)
        self.pipeline.on_tick(1200)
        result = self.pipeline.results[-1]
        marks = result["marks"]
        self.assertEqual(marks["audio_ended_at_ms"], 400)
        self.assertEqual(marks["last_interim_at_ms"], 200)
        self.assertEqual(marks["last_final_at_ms"], 350)
        self.assertEqual(marks["recognition_closed_at_ms"], 420)
        self.assertEqual(marks["question_ready_at_ms"], 1200)
        self.assertEqual(marks["http_sent_at_ms"], 10_000.0)
        self.assertEqual(marks["first_text_at_ms"], 10_900.0)
        self.assertEqual(len(self.model.questions), 1)

    def test_incomplete_choice_is_not_guessed(self) -> None:
        self.pipeline.start_clip("q3")
        self.pipeline.on_final(
            "Какой тип данных изменяемый выберите правильный ответ",
            200,
        )
        self.pipeline.on_final("буква список", 400)
        self.pipeline.on_final("буква б кортеж", 600)
        self.pipeline.on_final("буква в множество", 800)
        self.pipeline.on_final("буква г словарь", 1000)
        self.pipeline.on_audio_ended(1100)
        self.pipeline.on_recognition_closed(1200)
        self.pipeline.on_tick(2200)
        self.assertEqual(self.model.questions, [])
        self.assertIsNone(self.pipeline.results[-1]["extracted_question"])
        self.assertEqual(self.pipeline.results[-1]["model_requests"], 0)

    def test_full_choice_question_keeps_task_formulation(self) -> None:
        self.pipeline.start_clip("q3")
        self.pipeline.on_final(
            "Какой тип данных изменяемый? Выберите правильный ответ",
            200,
        )
        self.pipeline.on_final("вариант а список", 400)
        self.pipeline.on_final("вариант б кортеж", 600)
        self.pipeline.on_final("вариант в множество", 800)
        self.pipeline.on_final("вариант г словарь", 1000)
        self.pipeline.on_audio_ended(1100)
        self.pipeline.on_recognition_closed(1200)
        self.pipeline.on_tick(2000)
        self.assertEqual(len(self.model.questions), 1)
        question = self.model.questions[0].lower()
        self.assertIn("какой тип данных изменяемый", question)
        self.assertIn("выберите правильный ответ", question)
        for part in ("а список", "б кортеж", "в множество", "г словарь"):
            self.assertIn(part, question)

    def test_choice_formulation_with_mark_is_not_split_into_two_requests(self) -> None:
        self.pipeline.start_clip("q3")
        self.pipeline.on_final(
            "Выберите правильный ответ. Какой тип данных изменяемый?",
            200,
        )
        self.pipeline.on_final("вариант а список", 400)
        self.pipeline.on_final("вариант б кортеж", 600)
        self.pipeline.on_final("вариант в множество", 800)
        self.pipeline.on_final("вариант г словарь", 1000)
        self.assertEqual(self.model.questions, [])
        self.pipeline.on_audio_ended(1100)
        self.pipeline.on_recognition_closed(1200)
        self.pipeline.on_tick(2000)
        self.assertEqual(len(self.model.questions), 1)
        question = self.model.questions[0].lower()
        self.assertIn("какой тип данных изменяемый", question)
        self.assertIn("вариант а список", question)
        self.assertIn("вариант г словарь", question)

    def test_tick_before_recognition_closed_does_not_send(self) -> None:
        self.pipeline.start_clip("q1")
        self.pipeline.on_final("чем список отличается от кортежа в питоне", 400)
        self.pipeline.on_audio_ended(420)
        self.pipeline.on_tick(1300)
        self.assertEqual(self.model.questions, [])
        self.pipeline.on_recognition_closed(1310)
        self.pipeline.on_tick(1320)
        self.assertEqual(len(self.model.questions), 1)


class WaitPolicyTests(unittest.TestCase):
    def test_stt_can_stop_when_final_arrives_after_audio_end(self) -> None:
        self.assertTrue(
            recognition_should_stop(
                audio_ended_at_ms=1000,
                now_ms=1500,
                last_final_at_ms=1480,
                timeout_ms=1200,
            )
        )

    def test_stt_does_not_stop_on_interim_alone_before_timeout(self) -> None:
        self.assertFalse(
            recognition_should_stop(
                audio_ended_at_ms=1000,
                now_ms=1500,
                last_final_at_ms=None,
                timeout_ms=1200,
            )
        )

    def test_stt_stops_at_timeout_if_no_final(self) -> None:
        self.assertTrue(
            recognition_should_stop(
                audio_ended_at_ms=1000,
                now_ms=2200,
                last_final_at_ms=None,
                timeout_ms=1200,
            )
        )

    def test_question_is_not_decided_before_recognition_closes(self) -> None:
        self.assertFalse(
            can_decide_question(
                audio_ended_at_ms=1000,
                recognition_closed_at_ms=None,
                now_ms=2000,
                end_pause_ms=800,
            )
        )

    def test_detector_pause_overlaps_stt_close_wait(self) -> None:
        # STT closed 500 ms after WAV end. The 800 ms detector pause is counted
        # from audio end, so the question can close at 1800, not at 1500+800.
        self.assertFalse(
            can_decide_question(
                audio_ended_at_ms=1000,
                recognition_closed_at_ms=1500,
                now_ms=1700,
                end_pause_ms=800,
            )
        )
        self.assertTrue(
            can_decide_question(
                audio_ended_at_ms=1000,
                recognition_closed_at_ms=1500,
                now_ms=1800,
                end_pause_ms=800,
            )
        )

    def test_no_extra_pause_after_stt_already_waited_past_detector_pause(self) -> None:
        self.assertTrue(
            can_decide_question(
                audio_ended_at_ms=1000,
                recognition_closed_at_ms=2300,
                now_ms=2300,
                end_pause_ms=800,
            )
        )


if __name__ == "__main__":
    unittest.main()
