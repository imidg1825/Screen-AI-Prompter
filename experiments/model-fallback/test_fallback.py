"""Fallback tests with simulated Ultra and Groq streams. No live model calls."""

from __future__ import annotations

import unittest

from fallback import (
    FIRST_TEXT_TIMEOUT_S,
    NORMAL_FULL_BUDGET_S,
    FALLBACK_FULL_BUDGET_S,
    RECOGNITION_DELAY_S,
    ScriptedProvider,
    answer_with_fallback,
)


def _ok(text: str, *, first_at: float = 0.2, done_at: float = 0.4) -> list[dict]:
    return [
        {"at": first_at, "type": "fragment", "text": text[: max(1, len(text) // 2)]},
        {"at": done_at, "type": "fragment", "text": text[max(1, len(text) // 2) :]},
        {"at": done_at, "type": "done"},
    ]


class FallbackPolicyTests(unittest.TestCase):
    def test_working_ultra_does_not_call_groq(self) -> None:
        ultra = ScriptedProvider("ultra", _ok("Список изменяемый."))
        groq = ScriptedProvider("groq", _ok("Резервный ответ."))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Список изменяемый.")
        self.assertEqual(result.used, "ultra")
        self.assertFalse(result.switched)
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 0)
        self.assertNotIn("Резервный", result.answer)

    def test_http_error_switches_to_groq_without_mixing(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [{"at": 0.05, "type": "error", "http_status": 500, "text": "HTTP 500"}],
        )
        groq = ScriptedProvider("groq", _ok("Ответ резерва."))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Ответ резерва.")
        self.assertEqual(result.used, "groq")
        self.assertTrue(result.switched)
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 1)
        self.assertTrue(ultra.cancelled)
        self.assertNotIn("HTTP 500", result.answer)

    def test_quota_error_switches_to_groq(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [{"at": 0.02, "type": "quota", "http_status": 429, "text": "quota"}],
        )
        groq = ScriptedProvider("groq", _ok("Ответ после квоты."))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Ответ после квоты.")
        self.assertEqual(groq.calls, 1)
        self.assertEqual(result.used, "groq")

    def test_five_second_timeout_without_first_text_switches(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [
                {"at": 8.0, "type": "fragment", "text": "поздний текст Ultra"},
                {"at": 8.1, "type": "done"},
            ],
        )
        groq = ScriptedProvider("groq", _ok("Своевременный резерв.", first_at=0.1, done_at=0.3))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Своевременный резерв.")
        self.assertTrue(result.switched)
        self.assertGreaterEqual(result.switch_s or 0.0, FIRST_TEXT_TIMEOUT_S)
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 1)
        self.assertTrue(ultra.cancelled)
        self.assertNotIn("поздний текст Ultra", result.answer)

    def test_late_ultra_fragments_are_ignored_after_switch(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [
                {"at": 5.2, "type": "fragment", "text": "Ultra после таймаута"},
                {"at": 5.3, "type": "done"},
            ],
        )
        groq = ScriptedProvider("groq", _ok("Только резерв."))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Только резерв.")
        self.assertNotIn("Ultra после таймаута", result.answer)
        self.assertEqual(result.answer.count("Только резерв."), 1)

    def test_started_ultra_answer_is_not_glued_to_groq(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [
                {"at": 0.3, "type": "fragment", "text": "Начало Ultra. "},
                {"at": 6.0, "type": "fragment", "text": "Конец Ultra."},
                {"at": 6.1, "type": "done"},
            ],
        )
        groq = ScriptedProvider("groq", _ok("Не должен появиться."))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "Начало Ultra. Конец Ultra.")
        self.assertEqual(result.used, "ultra")
        self.assertFalse(result.switched)
        self.assertEqual(groq.calls, 0)
        self.assertNotIn("Не должен появиться.", result.answer)

    def test_both_models_fail_without_invented_answer(self) -> None:
        ultra = ScriptedProvider(
            "ultra",
            [{"at": 0.01, "type": "error", "http_status": 503, "text": "ultra down"}],
        )
        groq = ScriptedProvider(
            "groq",
            [{"at": 0.01, "type": "error", "http_status": 503, "text": "groq down"}],
        )
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertEqual(result.answer, "")
        self.assertTrue(result.error)
        self.assertEqual(ultra.calls, 1)
        self.assertEqual(groq.calls, 1)
        self.assertIsNone(result.used)

    def test_budget_from_question_end_includes_recognition_delay(self) -> None:
        ultra = ScriptedProvider("ultra", _ok("Быстрый ответ.", first_at=0.2, done_at=0.5))
        groq = ScriptedProvider("groq", _ok("резерв"))
        result = answer_with_fallback(ultra, groq, "вопрос")
        self.assertAlmostEqual(
            result.full_from_question_end_s,
            RECOGNITION_DELAY_S + 0.5,
            places=3,
        )
        self.assertEqual(result.budget_s, NORMAL_FULL_BUDGET_S)
        self.assertFalse(result.budget_exceeded)

        ultra_slow = ScriptedProvider(
            "ultra",
            [{"at": 0.01, "type": "error", "http_status": 500, "text": "fail"}],
        )
        groq_slow = ScriptedProvider(
            "groq",
            _ok("Медленный резерв.", first_at=0.2, done_at=6.0),
        )
        fallback = answer_with_fallback(ultra_slow, groq_slow, "вопрос")
        self.assertEqual(fallback.budget_s, FALLBACK_FULL_BUDGET_S)
        self.assertGreater(fallback.full_from_question_end_s, FALLBACK_FULL_BUDGET_S)
        self.assertTrue(fallback.budget_exceeded)


if __name__ == "__main__":
    unittest.main()
