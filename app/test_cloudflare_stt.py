"""Cloudflare STT fallback regressions. Fake HTTP only, no live Workers AI calls."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

FAKE_ACCOUNT = "acct_test_do_not_leak_0123456789"
FAKE_TOKEN = "cf_test_token_do_not_leak_0123456789"
WAV = b"RIFF" + b"\x00" * 40


class CloudflareAdapterTests(unittest.TestCase):
    def test_rest_payload_uses_official_model_and_hides_token(self) -> None:
        import stt_cloudflare as cf
        captured = {}

        def fake_urlopen(request, timeout=60.0, context=None):
            captured["url"] = request.full_url
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            captured["body"] = json.loads(request.data.decode("utf-8"))
            raise HTTPError(request.full_url, 401, "no", hdrs=None, fp=BytesIO(b'{"success":false}'))

        client = cf.CloudflareWhisperClient(account_id=FAKE_ACCOUNT, api_token=FAKE_TOKEN)
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cf, "store_dir", return_value=Path(folder)), \
             patch.object(cf, "urlopen", side_effect=fake_urlopen):
            result = client.transcribe(WAV)
        self.assertIn("/accounts/" + FAKE_ACCOUNT + "/ai/run/@cf/openai/whisper-large-v3-turbo", captured["url"])
        self.assertEqual(captured["headers"].get("authorization"), "Bearer " + FAKE_TOKEN)
        self.assertEqual(captured["body"]["task"], "transcribe")
        self.assertEqual(captured["body"]["language"], "ru")
        self.assertTrue(captured["body"]["audio"])
        self.assertNotIn(FAKE_TOKEN, json.dumps(result))
        self.assertFalse(result["ok"])
        self.assertEqual(result["http_status"], 401)

    def test_success_reads_result_text(self) -> None:
        import stt_cloudflare as cf

        class Resp:
            status = 200
            headers = {}
            def read(self, _n=None):
                return b'{"success":true,"result":{"text":" \xd0\xa7\xd1\x82\xd0\xbe \xd1\x82\xd0\xb0\xd0\xba\xd0\xbe\xd0\xb5 Python? "}}'
            def close(self):
                return None

        client = cf.CloudflareWhisperClient(account_id=FAKE_ACCOUNT, api_token=FAKE_TOKEN)
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cf, "store_dir", return_value=Path(folder)), \
             patch.object(cf, "urlopen", return_value=Resp()):
            result = client.transcribe(WAV)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "Что такое Python?")

    def test_http_timeout_is_short_enough_for_a_live_call(self) -> None:
        import stt_cloudflare as cf
        import stt_whisper as groq
        captured = {}

        def fake_urlopen(request, timeout=60.0, context=None):
            captured.setdefault("timeouts", []).append(timeout)
            raise TimeoutError("slow")

        wav = WAV
        groq_client = groq.GroqWhisperClient()
        groq_client._api_key = "gsk_test_fake_key_do_not_leak_0123456789"
        cf_client = cf.CloudflareWhisperClient(account_id=FAKE_ACCOUNT, api_token=FAKE_TOKEN)
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cf, "store_dir", return_value=Path(folder)), \
             patch.object(cf, "urlopen", side_effect=fake_urlopen), \
             patch.object(groq, "urlopen", side_effect=fake_urlopen):
            groq_result = groq_client.transcribe(wav)
            cf_result = cf_client.transcribe(wav)
        self.assertTrue(captured["timeouts"])
        self.assertTrue(all(value <= 8.0 for value in captured["timeouts"]))
        self.assertFalse(groq_result["ok"])
        self.assertFalse(cf_result["ok"])
        self.assertTrue(groq_result.get("timeout") or "тайм" in str(groq_result.get("error") or "").lower())
        self.assertTrue(cf_result.get("timeout") or "тайм" in str(cf_result.get("error") or "").lower())


class FallbackSwitchTests(unittest.TestCase):
    def test_groq_success_does_not_call_cloudflare(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt=""):
                self.calls += 1
                return {"ok": True, "text": "вопрос groq", "http_status": 200, "rate_limits": {}}

        class Backup:
            calls = 0
            def transcribe(self, wav_bytes, prompt=""):
                self.calls += 1
                return {"ok": True, "text": "вопрос cf", "http_status": 200}

        primary, backup = Primary(), Backup()
        result = FallbackTranscriber(primary, backup).transcribe(WAV)
        self.assertEqual(result["text"], "вопрос groq")
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 0)

    def test_groq_limit_switches_once_without_duplicate(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt=""):
                self.calls += 1
                return {"ok": False, "text": "", "http_status": 429, "error": "limit", "rate_limits": {}}

        class Backup:
            calls = 0
            def transcribe(self, wav_bytes, prompt=""):
                self.calls += 1
                return {"ok": True, "text": "вопрос резерва", "http_status": 200, "used": "cloudflare"}

        primary, backup = Primary(), Backup()
        result = FallbackTranscriber(primary, backup).transcribe(WAV)
        self.assertEqual(result["text"], "вопрос резерва")
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 1)
        self.assertEqual(result.get("used"), "cloudflare")

    def test_groq_error_switches_immediately(self) -> None:
        from stt_fallback import FallbackTranscriber
        import time

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                return {"ok": False, "text": "", "http_status": 503, "error": "network", "rate_limits": {}}

        class Backup:
            calls = 0
            started = None
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                self.started = time.perf_counter()
                return {"ok": True, "text": "вопрос резерва", "http_status": 200}

        primary, backup = Primary(), Backup()
        started = time.perf_counter()
        result = FallbackTranscriber(primary, backup).transcribe(WAV)
        self.assertLess(time.perf_counter() - started, 0.5)
        self.assertEqual(result["text"], "вопрос резерва")
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 1)

    def test_hung_groq_switches_after_deadline_without_parallel_duplicate(self) -> None:
        from stt_fallback import FallbackTranscriber
        import threading
        import time

        started_backup = threading.Event()
        primary_running = threading.Event()

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                primary_running.set()
                time.sleep(1.2)
                return {"ok": True, "text": "поздний groq", "http_status": 200, "rate_limits": {}}

        class Backup:
            calls = 0
            overlapped = False
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                if primary_running.is_set() and not started_backup.is_set():
                    self.overlapped = True
                started_backup.set()
                return {"ok": True, "text": "вопрос резерва", "http_status": 200}

        primary, backup = Primary(), Backup()
        started = time.perf_counter()
        result = FallbackTranscriber(primary, backup, primary_timeout_s=0.2, backup_timeout_s=0.5).transcribe(WAV)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.9)
        self.assertEqual(result["text"], "вопрос резерва")
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 1)
        self.assertTrue(backup.overlapped)
        self.assertEqual(result.get("used"), "cloudflare")

    def test_exhausted_groq_is_not_retried_on_next_fragment(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                return {"ok": False, "text": "", "http_status": 429, "error": "limit", "quota": True, "rate_limits": {}}

        class Backup:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                return {"ok": True, "text": "вопрос резерва", "http_status": 200}

        primary, backup = Primary(), Backup()
        transcriber = FallbackTranscriber(primary, backup)
        first = transcriber.transcribe(WAV)
        second = transcriber.transcribe(WAV)
        self.assertEqual(first["text"], "вопрос резерва")
        self.assertEqual(second["text"], "вопрос резерва")
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 2)

    def test_temporary_groq_timeout_returns_to_primary_later(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                if self.calls == 1:
                    return {"ok": False, "text": "", "http_status": None, "timeout": True, "error": "тайм-аут Groq", "rate_limits": {}}
                return {"ok": True, "text": "вопрос groq", "http_status": 200, "rate_limits": {}}

        class Backup:
            calls = 0
            def transcribe(self, wav_bytes, prompt="", timeout=None):
                self.calls += 1
                return {"ok": True, "text": "вопрос резерва", "http_status": 200}

        primary, backup = Primary(), Backup()
        transcriber = FallbackTranscriber(primary, backup)
        first = transcriber.transcribe(WAV)
        second = transcriber.transcribe(WAV)
        self.assertEqual(first["text"], "вопрос резерва")
        self.assertEqual(second["text"], "вопрос groq")
        self.assertEqual(primary.calls, 2)
        self.assertEqual(backup.calls, 1)

    def test_missing_cloudflare_credentials_do_not_invent_text(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(self, wav_bytes, prompt=""):
                return {"ok": False, "text": "", "http_status": 503, "error": "network", "rate_limits": {}}

        class Backup:
            def transcribe(self, wav_bytes, prompt=""):
                return {"ok": False, "text": "", "error": "реквизиты Cloudflare недоступны", "http_status": None}

        result = FallbackTranscriber(Primary(), Backup()).transcribe(WAV)
        self.assertFalse(result["ok"])
        self.assertFalse(result["text"])
        self.assertIn("Cloudflare", result["error"])

    def test_exhausted_neurons_are_a_clear_quota_error(self) -> None:
        import stt_cloudflare as cf
        client = cf.CloudflareWhisperClient(account_id=FAKE_ACCOUNT, api_token=FAKE_TOKEN)
        with tempfile.TemporaryDirectory() as folder, patch.object(cf, "store_dir", return_value=Path(folder)):
            client.used_neurons = cf.FREE_NEURONS
            result = client.transcribe(WAV, duration_s=6)
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("quota"))
        self.assertIn("Neurons", result["error"])

    def test_fifty_short_questions_fit_free_neurons(self) -> None:
        import stt_cloudflare as cf
        # 50 questions * 12 s is well below 10000 / 46.63 minutes.
        needed = 50 * (12 / 60) * cf.NEURONS_PER_MINUTE
        self.assertLess(needed, cf.FREE_NEURONS)
        self.assertGreaterEqual(cf.FREE_NEURONS / (cf.NEURONS_PER_MINUTE * (12 / 60)), 50)


class RecognizerFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        import time
        from runtime import PrototypeRuntime
        from session import PrototypeSession
        from stt_whisper import GroqWhisperRecognizer
        from test_session import FakeModel
        from test_whisper_live import QueueCapture

        self.time = time
        self.capture = QueueCapture()
        self.primary_calls = 0
        self.backup_calls = 0
        self.model = FakeModel()
        self.recognizer = None
        self.session = None
        self.runtime = None
        self.GroqWhisperRecognizer = GroqWhisperRecognizer
        self.PrototypeSession = PrototypeSession
        self.PrototypeRuntime = PrototypeRuntime

    def tearDown(self) -> None:
        if self.runtime is not None:
            self.runtime.stop()
        if self.session is not None and self.session._running:
            self.session.stop()

    def _bind(self, transcriber) -> None:
        self.recognizer = self.GroqWhisperRecognizer(
            self.capture, transcriber=transcriber, silence_close_s=1.2
        )
        self.session = self.PrototypeSession(
            capture=self.capture, recognizer=self.recognizer, model=self.model, end_pause_ms=700
        )
        self.runtime = self.PrototypeRuntime(self.session, self.capture, self.recognizer)

    def _speak(self) -> None:
        self.session.start()
        self.runtime.start()
        self.time.sleep(0.1)
        self.capture.speak(0.5)
        self.time.sleep(0.05)
        self.capture.hush(1.4)
        self.time.sleep(0.4)

    def _speak_again(self) -> None:
        self.capture.speak(0.5)
        self.time.sleep(0.05)
        self.capture.hush(1.4)
        self.time.sleep(0.4)

    def _wait_questions(self, count: int, timeout_s: float = 4.0) -> None:
        deadline = self.time.time() + timeout_s
        while self.time.time() < deadline and len(self.model.questions) < count:
            self.time.sleep(0.05)

    def test_default_whisper_recognizer_keeps_groq_primary(self) -> None:
        from main import create_recognizer
        from stt_cloudflare import CloudflareWhisperClient
        from stt_fallback import FallbackTranscriber
        from stt_whisper import GroqWhisperClient

        recognizer = create_recognizer(self.capture, engine="whisper")
        self.assertIsInstance(recognizer.transcriber, FallbackTranscriber)
        self.assertIsInstance(recognizer.transcriber.primary, GroqWhisperClient)
        self.assertIsInstance(recognizer.transcriber.backup, CloudflareWhisperClient)

    def test_groq_limit_falls_back_once_and_asks_once(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(inner, wav_bytes, prompt=""):
                self.primary_calls += 1
                return {"ok": False, "text": "", "http_status": 429, "error": "limit", "rate_limits": {}}

        class Backup:
            def transcribe(inner, wav_bytes, prompt=""):
                self.backup_calls += 1
                return {
                    "ok": True,
                    "text": "Какая столица Франции?",
                    "http_status": 200,
                    "stt_ms": 11.0,
                    "used": "cloudflare",
                    "neurons_left": 9900,
                }

        self._bind(FallbackTranscriber(Primary(), Backup()))
        self._speak()
        deadline = self.time.time() + 3
        while self.time.time() < deadline and not self.model.questions:
            self.time.sleep(0.05)
        self.assertEqual(self.primary_calls, 1)
        self.assertEqual(self.backup_calls, 1)
        self.assertEqual(self.model.questions, ["Какая столица Франции?"])
        self.assertEqual(self.session.last_timing.get("stt_source"), "Cloudflare Whisper")

    def test_stop_during_hung_fallback_ignores_late_text(self) -> None:
        import threading
        from stt_fallback import FallbackTranscriber

        started, release = threading.Event(), threading.Event()

        class Primary:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.primary_calls += 1
                return {"ok": False, "text": "", "http_status": 429, "error": "limit", "rate_limits": {}}

        class Backup:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.backup_calls += 1
                started.set()
                release.wait(3)
                return {
                    "ok": True,
                    "text": "Какая столица Франции?",
                    "http_status": 200,
                    "stt_ms": 11.0,
                    "used": "cloudflare",
                }

        self._bind(FallbackTranscriber(Primary(), Backup()))
        self.session.start()
        self.runtime.start()
        self.time.sleep(0.1)
        self.capture.speak(0.5)
        self.time.sleep(0.05)
        self.capture.hush(1.4)
        self.assertTrue(started.wait(2))
        self.runtime.stop()
        self.session.stop()
        release.set()
        self.time.sleep(0.3)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.backup_calls, 1)

    def test_exhausted_groq_quota_uses_backup_only(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(inner, wav_bytes, prompt=""):
                self.primary_calls += 1
                return {"ok": True, "text": "не должен звучать", "http_status": 200, "rate_limits": {}}

        class Backup:
            def transcribe(inner, wav_bytes, prompt=""):
                self.backup_calls += 1
                return {
                    "ok": True,
                    "text": "Какая столица Франции?",
                    "http_status": 200,
                    "stt_ms": 9.0,
                    "neurons_left": 9800,
                }

        self._bind(FallbackTranscriber(Primary(), Backup()))
        self.recognizer.remaining_requests = 0
        self._speak()
        deadline = self.time.time() + 3
        while self.time.time() < deadline and not self.model.questions:
            self.time.sleep(0.05)
        self.assertEqual(self.primary_calls, 0)
        self.assertEqual(self.backup_calls, 1)
        self.assertEqual(self.model.questions, ["Какая столица Франции?"])

    def test_exhausted_cloudflare_quota_does_not_ask_model(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(inner, wav_bytes, prompt=""):
                self.primary_calls += 1
                return {"ok": False, "text": "", "http_status": 429, "error": "limit", "rate_limits": {}}

        class Backup:
            def transcribe(inner, wav_bytes, prompt=""):
                self.backup_calls += 1
                return {
                    "ok": False,
                    "text": "",
                    "error": "бесплатная квота Cloudflare Neurons исчерпана",
                    "http_status": 429,
                    "quota": True,
                    "used": "cloudflare",
                }

        self._bind(FallbackTranscriber(Primary(), Backup()))
        self._speak()
        self.time.sleep(0.4)
        self.assertEqual(self.primary_calls, 1)
        self.assertEqual(self.backup_calls, 1)
        self.assertEqual(self.model.questions, [])
        self.assertIn("Cloudflare", self.session.status)
        self.assertIn("Neurons", self.session.status)

    def test_fallback_refreshes_unverified_cloudflare_status(self) -> None:
        from model_status import ModelStatus
        from stt_fallback import FallbackTranscriber

        status = ModelStatus("GigaChat-3-Ultra", "openai/gpt-oss-120b")
        status.set_cloudflare({"ready": "WAV 5/5, живая цепочка нет", "neurons_left": 10000})

        class Primary:
            def transcribe(inner, wav_bytes, prompt=""):
                return {"ok": False, "text": "", "http_status": 503, "error": "network", "rate_limits": {}}

        class Backup:
            def transcribe(inner, wav_bytes, prompt=""):
                return {
                    "ok": True,
                    "text": "Какая столица Франции?",
                    "http_status": 200,
                    "stt_ms": 8.0,
                    "neurons_left": 9950,
                }

        self._bind(FallbackTranscriber(Primary(), Backup()))
        self.recognizer.on_cloudflare = lambda snapshot: status.set_cloudflare(snapshot)
        with patch("stt_cloudflare.credentials", return_value=(FAKE_ACCOUNT, FAKE_TOKEN)):
            self._speak()
            deadline = self.time.time() + 3
            while self.time.time() < deadline and not self.model.questions:
                self.time.sleep(0.05)
        row = status.rows()[4][0]
        self.assertIn("Cloudflare", row)
        self.assertIn("живая цепочка нет", row)
        self.assertIn("9950", row)
        self.assertNotIn("готов ·", row)

    def test_three_fragments_after_one_groq_429_use_cloudflare_without_duplicates(self) -> None:
        from stt_fallback import FallbackTranscriber

        texts = [
            "Первый пробный вопрос про список?",
            "Второй пробный вопрос про кортеж?",
            "Третий пробный вопрос про словарь?",
        ]

        class Primary:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.primary_calls += 1
                if self.primary_calls == 1:
                    return {
                        "ok": False,
                        "text": "",
                        "http_status": 429,
                        "error": "limit",
                        "quota": True,
                        "rate_limits": {},
                    }
                return {
                    "ok": True,
                    "text": "Groq не должен вернуться во время cooldown",
                    "http_status": 200,
                    "rate_limits": {},
                }

        class Backup:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.backup_calls += 1
                text = texts[self.backup_calls - 1]
                return {
                    "ok": True,
                    "text": text,
                    "http_status": 200,
                    "stt_ms": 8.0,
                    "used": "cloudflare",
                    "neurons_left": 9900,
                }

        fallback = FallbackTranscriber(Primary(), Backup())
        self._bind(fallback)
        self._speak()
        self._wait_questions(1)
        self._speak_again()
        self._wait_questions(2)
        self._speak_again()
        self._wait_questions(3)
        self.assertEqual(self.model.questions, texts)
        self.assertEqual(len(self.session.history), 3)
        self.assertEqual(self.primary_calls, 1)
        self.assertEqual(self.backup_calls, 3)
        self.assertTrue(fallback.groq_blocked)
        self.assertEqual(self.recognizer.remaining_requests, 0)
        self.assertNotIn("квот", self.session.status.lower())

    def test_both_stt_exhausted_stops_without_duplicate_or_model_ask(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.primary_calls += 1
                return {
                    "ok": False,
                    "text": "",
                    "http_status": 429,
                    "error": "limit",
                    "quota": True,
                    "rate_limits": {},
                }

        class Backup:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.backup_calls += 1
                return {
                    "ok": False,
                    "text": "",
                    "error": "бесплатная квота Cloudflare Neurons исчерпана",
                    "http_status": 429,
                    "quota": True,
                    "used": "cloudflare",
                }

        fallback = FallbackTranscriber(Primary(), Backup())
        self._bind(fallback)
        self._speak()
        self.time.sleep(0.4)
        self._speak_again()
        self.time.sleep(0.4)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.primary_calls, 1)
        self.assertEqual(self.backup_calls, 1)
        self.assertTrue(fallback.groq_blocked)
        self.assertTrue(fallback.cloudflare_blocked)
        self.assertIn("Cloudflare", self.session.status)
        self.assertIn("Neurons", self.session.status)

    def test_temporary_groq_timeout_restores_primary_on_next_fragment(self) -> None:
        from stt_fallback import FallbackTranscriber

        class Primary:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.primary_calls += 1
                if self.primary_calls == 1:
                    return {
                        "ok": False,
                        "text": "",
                        "http_status": None,
                        "timeout": True,
                        "error": "тайм-аут Groq",
                        "rate_limits": {},
                    }
                return {
                    "ok": True,
                    "text": "Какая столица Франции?",
                    "http_status": 200,
                    "rate_limits": {},
                }

        class Backup:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.backup_calls += 1
                return {
                    "ok": True,
                    "text": "Резервный вопрос не должен повториться?",
                    "http_status": 200,
                    "stt_ms": 8.0,
                    "used": "cloudflare",
                }

        fallback = FallbackTranscriber(Primary(), Backup())
        self._bind(fallback)
        self._speak()
        self._wait_questions(1)
        self._speak_again()
        self._wait_questions(2)
        self.assertEqual(
            self.model.questions,
            ["Резервный вопрос не должен повториться?", "Какая столица Франции?"],
        )
        self.assertEqual(self.primary_calls, 2)
        self.assertEqual(self.backup_calls, 1)
        self.assertFalse(fallback.groq_blocked)
        self.assertEqual(len(self.session.history), 2)

    def test_diagnostic_wrapper_keeps_three_backup_answers_after_one_groq_429(self) -> None:
        from stt_fallback import FallbackTranscriber
        from test_cf_diag_adapter import ResetGroqBlock

        texts = [
            "Первый пробный вопрос про список?",
            "Второй пробный вопрос про кортеж?",
            "Третий пробный вопрос про словарь?",
        ]

        class Primary:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.primary_calls += 1
                return {
                    "ok": False,
                    "text": "",
                    "http_status": 429,
                    "error": "local test 429",
                    "quota": True,
                    "rate_limits": {},
                }

        class Backup:
            def transcribe(inner, wav_bytes, prompt="", timeout=None):
                self.backup_calls += 1
                text = texts[min(self.backup_calls, len(texts)) - 1]
                return {
                    "ok": True,
                    "text": text,
                    "http_status": 200,
                    "stt_ms": 8.0,
                    "used": "cloudflare",
                    "neurons_left": 9992,
                }

        fallback = FallbackTranscriber(Primary(), Backup())
        self._bind(ResetGroqBlock(fallback))
        self._speak()
        self._wait_questions(1)
        self._speak_again()
        self._wait_questions(2)
        self._speak_again()
        self._wait_questions(3)
        self.assertEqual(self.model.questions, texts)
        self.assertEqual(len(self.session.history), 3)
        self.assertEqual(self.backup_calls, 3)
        self.assertEqual(self.primary_calls, 1)
        self.assertTrue(fallback.groq_blocked)
        self.assertEqual(self.recognizer.remaining_requests, 0)
        self.assertNotIn("квот", self.session.status.lower())


class CloudflareSecretTests(unittest.TestCase):
    def test_saved_cloudflare_credentials_are_encrypted_and_keep_existing_keys(self) -> None:
        import secrets_store
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(secrets_store, "store_dir", return_value=Path(folder)):
                secrets_store.save_keys("giga-keep", "groq-keep")
                secrets_store.save_cloudflare(FAKE_ACCOUNT, FAKE_TOKEN)
                saved = secrets_store.load_saved_keys()
                self.assertEqual(saved["gigachat"], "giga-keep")
                self.assertEqual(saved["groq"], "groq-keep")
                self.assertEqual(saved["cloudflare_account_id"], FAKE_ACCOUNT)
                self.assertEqual(saved["cloudflare_token"], FAKE_TOKEN)
                blob = b"".join(path.read_bytes() for path in Path(folder).rglob("*") if path.is_file())
                self.assertNotIn(FAKE_TOKEN.encode(), blob)
                report = secrets_store.public_status()
                self.assertNotIn(FAKE_TOKEN, report)
                self.assertNotIn(FAKE_ACCOUNT, report)


if __name__ == "__main__":
    unittest.main()
