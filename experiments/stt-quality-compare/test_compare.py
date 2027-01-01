"""Local tests for STT comparison scoring, quota gate, dictionary, and secrets."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO

import compare
import groq_stt
from compare import (
    QUESTIONS,
    apply_tech_context,
    evaluate_transcript,
    free_tier_decision,
    score_series,
)
from groq_stt import (
    TRANSCRIBE_URL,
    TRANSCRIBE_MODEL,
    StandError,
    assert_no_secret,
    build_multipart,
    redact,
    transcribe_file,
)

FAKE_KEY = "gsk_test_fake_key_do_not_leak_0123456789"
STAND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = STAND_DIR.parent.parent


class CatalogTests(unittest.TestCase):
    def test_five_original_questions_match_acceptance_series(self):
        self.assertEqual(len(QUESTIONS), 5)
        texts = [item["original"] for item in QUESTIONS]
        self.assertEqual(
            texts,
            [
                "Чем список отличается от кортежа в питоне?",
                "Как в питоне открыть текстовый файл?",
                "Зачем нужен цикл фор в питоне?",
                "Что делает return в функции питона?",
                "Чем словарь отличается от списка в питоне?",
            ],
        )

    def test_wav_files_exist_and_are_synthetic_mono(self):
        for item in QUESTIONS:
            path = compare.resolve_wav(item)
            self.assertTrue(path.is_file(), path)
            meta = compare.wav_meta(path)
            self.assertEqual(meta["channels"], 1)
            self.assertGreater(meta["duration_s"], 2.0)


class ScoringTests(unittest.TestCase):
    def test_q1_exact_keeps_terms_and_meaning(self):
        result = evaluate_transcript(1, "чем список отличается от кортежа в питоне")
        self.assertTrue(result["complete"])
        self.assertTrue(result["terms_ok"])
        self.assertTrue(result["semantic_ok"])
        self.assertEqual(result["errors"], [])

    def test_q2_petunia_fails_python_term_and_meaning(self):
        result = evaluate_transcript(2, "как в петунии открыть текстовый файл")
        self.assertTrue(result["complete"])
        self.assertFalse(result["terms_ok"])
        self.assertFalse(result["semantic_ok"])
        self.assertTrue(any("питон" in err.lower() or "python" in err.lower() for err in result["errors"]))

    def test_q3_fory_keeps_for_meaning(self):
        result = evaluate_transcript(3, "Зачем нужен цикл форы в питоне")
        self.assertTrue(result["complete"])
        self.assertTrue(result["semantic_ok"])
        self.assertFalse(result["terms_ok"])
        self.assertIn("for/фор", result["term_notes"])
        self.assertIn("искажена", result["term_notes"]["for/фор"])

    def test_q4_return_garbled_fails(self):
        result = evaluate_transcript(4, "Что делает ретирных функции питания")
        self.assertFalse(result["terms_ok"])
        self.assertFalse(result["semantic_ok"])

    def test_q5_dictionary_keeps_meaning(self):
        result = evaluate_transcript(5, "чем словарь отличается от списка в питоне")
        self.assertTrue(result["complete"])
        self.assertTrue(result["terms_ok"])
        self.assertTrue(result["semantic_ok"])

    def test_series_score_counts_semantic_passes(self):
        rows = [
            {"id": 1, "text": "чем список отличается от кортежа в питоне"},
            {"id": 2, "text": "как в петунии открыть текстовый файл"},
            {"id": 3, "text": "Зачем нужен цикл форы в питоне"},
            {"id": 4, "text": "Что делает ретирных функции питания"},
            {"id": 5, "text": "чем словарь отличается от списка в питоне"},
        ]
        summary = score_series(rows)
        self.assertEqual(summary["semantic_pass"], 3)
        self.assertEqual(summary["total"], 5)


class DictionaryTests(unittest.TestCase):
    def test_blind_replace_is_not_used_on_other_topics(self):
        original = "Где купить цветы петунии?"
        self.assertEqual(apply_tech_context(original), original)

    def test_other_topic_question_is_preserved(self):
        original = "Какая столица Франции?"
        self.assertEqual(apply_tech_context(original), original)

    def test_python_context_can_restore_petunia_without_rewriting_unrelated_words(self):
        restored = apply_tech_context("как в петунии открыть текстовый файл")
        self.assertIn("питон", restored.lower())
        self.assertIn("файл", restored.lower())

    def test_return_restore_requires_function_context(self):
        restored = apply_tech_context("Что делает ретирных функции питания")
        self.assertIn("return", restored.lower())
        self.assertIn("питон", restored.lower())
        untouched = apply_tech_context("Какое питание нужно спортсмену?")
        self.assertEqual(untouched, "Какое питание нужно спортсмену?")

    def test_dictionary_does_not_drop_question_mark_intent(self):
        restored = apply_tech_context("как в петунии открыть текстовый файл")
        self.assertTrue(restored.endswith("?") or "файл" in restored)


class QuotaAndClientTests(unittest.TestCase):
    def test_transcribe_url_is_not_chat(self):
        self.assertEqual(
            TRANSCRIBE_URL,
            "https://api.groq.com/openai/v1/audio/transcriptions",
        )
        self.assertNotIn("chat/completions", TRANSCRIBE_URL)
        self.assertEqual(TRANSCRIBE_MODEL, "whisper-large-v3-turbo")

    def test_free_tier_confirmed_by_100_rpd(self):
        decision = free_tier_decision(
            http_status=200,
            rate_limits={"limit_requests_per_day": 100, "remaining_requests_per_day": 99},
        )
        self.assertTrue(decision["allow"])
        self.assertEqual(decision["plan"], "free")

    def test_unclear_or_paid_limits_stop(self):
        unclear = free_tier_decision(http_status=200, rate_limits={})
        self.assertFalse(unclear["allow"])
        paid = free_tier_decision(
            http_status=200,
            rate_limits={"limit_requests_per_day": 14400, "remaining_requests_per_day": 14399},
        )
        self.assertFalse(paid["allow"])
        payment = free_tier_decision(http_status=402, rate_limits={})
        self.assertFalse(payment["allow"])

    def test_multipart_contains_model_language_and_file(self):
        body, content_type = build_multipart(
            filename="q1.wav",
            audio=b"RIFF....",
            model=TRANSCRIBE_MODEL,
            language="ru",
        )
        self.assertIn("multipart/form-data", content_type)
        self.assertIn(b"whisper-large-v3-turbo", body)
        self.assertIn(b'name="language"', body)
        self.assertIn(b"RIFF....", body)
        self.assertNotIn(b"chat/completions", body)

    def test_redact_hides_key(self):
        self.assertNotIn(FAKE_KEY, redact(f"Bearer {FAKE_KEY}", [FAKE_KEY]))
        with self.assertRaises(StandError):
            assert_no_secret(FAKE_KEY, [FAKE_KEY])

    def test_transcribe_stops_without_calling_chat(self):
        wav = compare.resolve_wav(QUESTIONS[0])

        def fake_urlopen(request, context=None, timeout=None):
            self.assertIn("/audio/transcriptions", request.full_url)
            self.assertNotIn("/chat/completions", request.full_url)
            raise HTTPError(
                request.full_url,
                402,
                "Payment Required",
                hdrs=None,
                fp=BytesIO(b'{"error":"payment"}'),
            )

        with patch("groq_stt.urlopen", side_effect=fake_urlopen):
            result = transcribe_file(FAKE_KEY, wav)
        self.assertEqual(result.http_status, 402)
        self.assertTrue(result.error)
        self.assertNotIn(FAKE_KEY, result.error or "")


class IsolationTests(unittest.TestCase):
    def test_experiment_does_not_import_main_or_answer_models(self):
        source = (STAND_DIR / "compare.py").read_text(encoding="utf-8")
        source += (STAND_DIR / "groq_stt.py").read_text(encoding="utf-8")
        self.assertNotIn("app.main", source)
        self.assertNotIn("GigaChat", source)
        self.assertNotIn("chat/completions", source)

    def test_main_py_is_outside_experiment(self):
        main_py = PROJECT_ROOT / "app" / "main.py"
        self.assertTrue(main_py.is_file())
        self.assertNotEqual(main_py.parent, STAND_DIR)


if __name__ == "__main__":
    unittest.main()
