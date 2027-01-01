"""Tests for complete-question extraction from synthetic transcripts. No model calls."""

from __future__ import annotations

import unittest

from detector import QuestionDetector


class RecordingSink:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def __call__(self, question: str) -> None:
        self.sent.append(question)


def play(chunks: list[tuple[str, int | None]]) -> tuple[list[str], RecordingSink]:
    sink = RecordingSink()
    detector = QuestionDetector(on_complete=sink)
    emitted: list[str] = []
    for text, pause_ms in chunks:
        if text:
            emitted.extend(detector.feed(text))
        if pause_ms is not None:
            emitted.extend(detector.mark_pause(pause_ms))
    emitted.extend(detector.flush())
    return emitted, sink


class CompleteQuestionTests(unittest.TestCase):
    def test_intermediate_words_are_not_forwarded(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink)
        self.assertEqual(detector.feed("чем отличается"), [])
        self.assertEqual(sink.sent, [])
        self.assertEqual(detector.feed("список от кортежа"), [])
        self.assertEqual(sink.sent, [])

    def test_name_address_keeps_question_and_drops_vocative(self) -> None:
        emitted, sink = play(
            [
                ("Иван,", 200),
                ("чем отличается список от кортежа?", 800),
            ]
        )
        self.assertEqual(emitted, ["чем отличается список от кортежа?"])
        self.assertEqual(sink.sent, ["чем отличается список от кортежа?"])

    def test_introductory_words_are_not_sent(self) -> None:
        emitted, sink = play(
            [
                ("Ну смотри,", 250),
                ("как работает GIL в Python?", 800),
            ]
        )
        self.assertEqual(emitted, ["как работает GIL в Python?"])
        self.assertEqual(sink.sent, ["как работает GIL в Python?"])

    def test_long_question_keeps_all_conditions(self) -> None:
        question = (
            "Если у нас список из миллиона элементов и нужно часто проверять наличие, "
            "что лучше использовать, список или множество?"
        )
        emitted, sink = play(
            [
                ("Если у нас список из миллиона элементов", 350),
                ("и нужно часто проверять наличие,", 300),
                ("что лучше использовать, список или множество?", 800),
            ]
        )
        self.assertEqual(emitted, [question])
        self.assertEqual(sink.sent, [question])

    def test_mid_question_pause_does_not_emit_partial_question(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink)
        self.assertEqual(detector.feed("Если сервис вернул 200"), [])
        self.assertEqual(detector.mark_pause(400), [])
        self.assertEqual(sink.sent, [])
        emitted = detector.feed("это значит, что оплата прошла?")
        self.assertEqual(
            emitted,
            ["Если сервис вернул 200 это значит, что оплата прошла?"],
        )
        self.assertEqual(sink.sent, emitted)

    def test_statement_without_question_is_not_sent(self) -> None:
        emitted, sink = play(
            [
                ("Список в Python изменяемый.", 900),
            ]
        )
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])

    def test_two_sequential_questions_are_sent_separately(self) -> None:
        emitted, sink = play(
            [
                ("Что такое GIL?", 200),
                ("И почему он мешает потокам?", 800),
            ]
        )
        self.assertEqual(
            emitted,
            ["Что такое GIL?", "почему он мешает потокам?"],
        )
        self.assertEqual(sink.sent, emitted)

    def test_statement_with_word_kak_is_not_a_false_question(self) -> None:
        emitted, sink = play(
            [
                ("Так как сервис уже запущен, можно продолжать.", 900),
            ]
        )
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])

    def test_standalone_name_address_is_not_sent(self) -> None:
        emitted, sink = play([("Иван?", 800)])
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])
        emitted, sink = play([("Иван", 900)])
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])

    def test_confident_rhetorical_remarks_are_not_sent(self) -> None:
        emitted, sink = play([("Ну это же очевидно?", 800)])
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])
        emitted, sink = play([("Кто бы мог подумать?", 800)])
        self.assertEqual(emitted, [])
        self.assertEqual(sink.sent, [])

    def test_complete_question_without_mark_is_emitted_after_speech_ends(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink, end_pause_ms=800)
        self.assertEqual(detector.feed("чем отличается список от кортежа", is_final=True), [])
        self.assertEqual(sink.sent, [])
        emitted = detector.mark_pause(900)
        self.assertEqual(emitted, ["чем отличается список от кортежа?"])
        self.assertEqual(sink.sent, ["чем отличается список от кортежа?"])

    def test_pause_inside_unfinished_question_without_mark_does_not_emit(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink, end_pause_ms=800)
        self.assertEqual(
            detector.feed("Если нужно часто проверять наличие", is_final=True),
            [],
        )
        self.assertEqual(detector.mark_pause(1200), [])
        self.assertEqual(sink.sent, [])
        self.assertEqual(
            detector.feed(
                "что лучше использовать список или множество",
                is_final=True,
            ),
            [],
        )
        emitted = detector.mark_pause(1200)
        self.assertEqual(
            emitted,
            [
                "Если нужно часто проверять наличие что лучше использовать список или множество?"
            ],
        )
        self.assertEqual(sink.sent, emitted)

    def test_partial_fragments_are_never_forwarded(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink, end_pause_ms=800)
        self.assertEqual(detector.feed("чем отличается", is_final=False), [])
        self.assertEqual(detector.feed("чем отличается список от кортежа?", is_final=False), [])
        self.assertEqual(sink.sent, [])
        emitted = detector.feed("чем отличается список от кортежа?", is_final=True)
        self.assertEqual(emitted, ["чем отличается список от кортежа?"])
        self.assertEqual(sink.sent, emitted)

    def test_multiple_choice_waits_for_all_dictated_options(self) -> None:
        sink = RecordingSink()
        detector = QuestionDetector(on_complete=sink, end_pause_ms=800)
        self.assertEqual(detector.feed("Выберите правильный ответ", is_final=True), [])
        self.assertEqual(detector.mark_pause(900), [])
        self.assertEqual(detector.feed("А список", is_final=True), [])
        self.assertEqual(detector.feed("Б кортеж", is_final=True), [])
        self.assertEqual(detector.feed("В множество", is_final=True), [])
        self.assertEqual(sink.sent, [])
        self.assertEqual(detector.feed("Г словарь", is_final=True), [])
        emitted = detector.mark_pause(900)
        self.assertEqual(len(emitted), 1)
        question = emitted[0]
        self.assertIn("Выберите правильный ответ", question)
        self.assertIn("А список", question)
        self.assertIn("Б кортеж", question)
        self.assertIn("В множество", question)
        self.assertIn("Г словарь", question)
        self.assertEqual(sink.sent, emitted)

    def test_multiple_correct_options_condition_is_preserved(self) -> None:
        emitted, sink = play(
            [
                ("Выберите все правильные ответы, можно выбрать несколько", 400),
                ("А изменяемый список", 200),
                ("Б неизменяемый кортеж", 200),
                ("В ключ словаря из списка", 200),
                ("Г ключ словаря из кортежа хешируемых элементов", 900),
            ]
        )
        self.assertEqual(len(emitted), 1)
        question = emitted[0]
        self.assertIn("можно выбрать несколько", question)
        self.assertIn("А изменяемый список", question)
        self.assertIn("Б неизменяемый кортеж", question)
        self.assertIn("В ключ словаря из списка", question)
        self.assertIn("Г ключ словаря из кортежа хешируемых элементов", question)
        self.assertEqual(sink.sent, emitted)


if __name__ == "__main__":
    unittest.main()
