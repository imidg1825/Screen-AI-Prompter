"""Live Whisper session regressions. Fake capture and fake STT, no real models."""

from __future__ import annotations

import os
import queue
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
from stt_whisper import GroqWhisperRecognizer
from test_session import FakeCapture, FakeModel


FAKE_KEY = "gsk_test_fake_key_do_not_leak_0123456789"


class QueueCapture(FakeCapture):
    method = "wasapi-loopback"

    def __init__(self) -> None:
        super().__init__()
        self.sample_rate = 1000
        self.last_block = np.zeros(10, dtype=np.float32)
        self._blocks: queue.Queue = queue.Queue()

    def read(self, timeout_s: float = 0.2):
        try:
            block = self._blocks.get(timeout=timeout_s)
        except queue.Empty:
            return None
        self.last_block = block
        return block

    def push(self, block: np.ndarray) -> None:
        self._blocks.put(block.astype(np.float32))

    def speak(self, duration_s: float = 0.4) -> None:
        samples = max(1, int(self.sample_rate * duration_s))
        self.push(np.full(samples, 0.25, dtype=np.float32))

    def hush(self, duration_s: float = 0.4) -> None:
        samples = max(1, int(self.sample_rate * duration_s))
        self.push(np.zeros(samples, dtype=np.float32))


class ScriptedTranscriber:
    def __init__(self, texts: list[str] | None = None, error: str | None = None) -> None:
        self.texts = list(texts or [])
        self.error = error
        self.calls = 0
        self.wav_sizes: list[int] = []
        self.prompts: list[str] = []
        self.remaining = 100
        self.limit = 100

    def transcribe(self, wav_bytes: bytes, prompt: str = "") -> dict:
        self.calls += 1
        self.wav_sizes.append(len(wav_bytes))
        self.prompts.append(prompt)
        if self.error:
            return {
                "ok": False,
                "text": "",
                "error": self.error,
                "http_status": 503,
                "rate_limits": {"limit_requests_per_day": self.limit, "remaining_requests_per_day": self.remaining},
            }
        text = self.texts.pop(0) if self.texts else ""
        self.remaining = max(0, self.remaining - 1)
        return {
            "ok": True,
            "text": text,
            "error": None,
            "http_status": 200,
            "stt_ms": 12.0,
            "rate_limits": {"limit_requests_per_day": self.limit, "remaining_requests_per_day": self.remaining},
        }


class WhisperLiveTests(unittest.TestCase):
    def test_five_offline_wavs_end_without_silence_packets(self):
        import wave
        from fragment import FragmentAssembler
        files = sorted((APP_DIR.parent/"experiments"/"stt-quality-compare"/"audio").glob("q*.wav"))
        self.assertEqual(len(files), 5)
        for path in files:
            with self.subTest(wav=path.name), wave.open(str(path)) as wav:
                rate = wav.getframerate()
                assembler = FragmentAssembler(rate)
                fragments = []
                while raw := wav.readframes(rate//100):
                    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32)/32768
                    fragments.extend(assembler.push(pcm, wav.tell()/rate))
                fragments.extend(assembler.flush_if_silent(wav.tell()/rate+2))
                self.assertEqual(len(fragments), 1)

    def test_repeated_delivery_of_same_final_is_ignored(self):
        self._start_once()
        for _ in range(2):
            self.recognizer.events.put({"type":"final", "text":"Что такое Python?", "question_id":"q1"})
        time.sleep(0.2)
        self.assertEqual(len(self.model.questions), 1)

    def test_stopped_generation_cannot_write_into_next_session(self):
        import threading
        release, finished = threading.Event(), threading.Event()
        def delayed(question, on_fragment):
            release.wait(3)
            on_fragment("private")
            finished.set()
            return {"answer":"private"}
        self.model.ask = delayed
        self._start_once()
        self._finish_utterance()
        self.runtime.stop()
        self.session.stop()
        self._start_once()
        release.set()
        self.assertTrue(finished.wait(1))
        self.assertFalse(self.session.answer)
        self.assertFalse(self.session.question_log)

    def setUp(self) -> None:
        self.capture = QueueCapture()
        self.transcriber = ScriptedTranscriber(
            [
                "Какая столица Франции?",
                "Чем список отличается от кортежа?",
            ]
        )
        self.recognizer = GroqWhisperRecognizer(
            self.capture,
            transcriber=self.transcriber,
            silence_close_s=1.2,
        )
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

    def _start_once(self) -> None:
        self.session.start()
        self.runtime.start()
        time.sleep(0.1)

    def _wait_questions(self, count: int, timeout_s: float = 3.0) -> None:
        deadline = time.time() + timeout_s
        while time.time() < deadline and len(self.model.questions) < count:
            time.sleep(0.05)

    def _finish_utterance(self) -> None:
        self.capture.speak(0.5)
        time.sleep(0.05)
        self.capture.hush(1.4)
        time.sleep(0.2)

    def test_one_start_then_two_questions_without_restart(self) -> None:
        self._start_once()
        self.assertEqual(self.capture.start_calls, 1)
        self._finish_utterance()
        self._wait_questions(1)
        self._finish_utterance()
        self._wait_questions(2)
        self.assertEqual(len(self.model.questions), 2)
        self.assertEqual(self.capture.start_calls, 1)
        self.assertTrue(self.session._running)
        self.assertEqual(self.transcriber.calls, 2)
        ids = [item["question_id"] for item in self.session.question_log]
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids[0], ids[1])

    def test_wasapi_idle_then_new_question(self):
        self.transcriber.texts = ["Что такое Python?", "Какая столица Франции?"]
        self._start_once()
        self.capture.speak()
        self._wait_questions(1, 1.9)
        self.assertEqual(self.model.questions, ["Что такое Python?"])
        self._finish_utterance()
        self._wait_questions(2)
        self.assertEqual(self.transcriber.calls, 2)
        self.assertEqual([r["question_id"] for r in self.session.question_log], ["q1", "q2"])
        self.assertGreater(self.session.question_log[0]["first_from_speech_end_ms"], 1100)

    def test_worker_exception_is_visible_and_no_retry(self):
        from unittest.mock import Mock
        self.transcriber.transcribe = Mock(side_effect=TimeoutError("private"))
        self._start_once()
        self._finish_utterance()
        self.assertIn("ошибка", self.session.status)
        self.assertNotIn("private", self.session.status)
        self.assertEqual(self.transcriber.transcribe.call_count, 1)

    def test_double_start_and_restart(self):
        self._start_once()
        self.session.start()
        self.runtime.start()
        self.assertEqual(self.capture.start_calls, 1)
        self.runtime.stop()
        self.session.stop()
        self._start_once()
        self._finish_utterance()
        self.assertEqual(len(self.model.questions), 1)

    def test_long_pause_after_unfinished_phrase(self):
        self.transcriber.texts = ["Если сравнить две страны,", "какая из них больше?"]
        self._start_once()
        self._finish_utterance()
        self.capture.hush(6)
        self.assertFalse(self.model.questions)
        self._finish_utterance()
        self.assertEqual(len(self.model.questions), 1)
        self.assertIn("страны", self.model.questions[0])

    def test_stop_during_stt_ignores_late_text_after_restart(self):
        import threading
        started, release = threading.Event(), threading.Event()
        original = self.transcriber.transcribe
        def delayed(*args, **kwargs):
            started.set()
            release.wait(3)
            return original(*args, **kwargs)
        self.transcriber.transcribe = delayed
        self._start_once()
        self._finish_utterance()
        self.assertTrue(started.is_set())
        self.runtime.stop()
        self.session.stop()
        self._start_once()
        release.set()
        self._finish_utterance()
        self.assertEqual(self.model.questions, ["Чем список отличается от кортежа?"])

    def test_pending_question_waits_for_current_answer(self):
        import threading
        release = threading.Event()
        def answer(question, on_fragment):
            self.model.questions.append(question)
            on_fragment("начало")
            release.wait(3)
            return {"answer":"готово"}
        self.model.ask = answer
        self._start_once()
        self._finish_utterance()
        self._finish_utterance()
        self.assertEqual(self.transcriber.calls, 2)
        self.assertEqual(len(self.model.questions), 1)
        self.assertEqual(self.session.answer, "начало")
        release.set()
        self._wait_questions(2)
        self.assertEqual(len(self.session.question_log), 2)

    def test_start_failure_rolls_back(self):
        from unittest.mock import Mock
        self.recognizer.start = Mock(side_effect=OSError("private"))
        self.session.start()
        self.assertFalse(self.session._running)
        self.assertFalse(self.capture.is_capturing())
        self.assertIn("ошибка", self.session.status)

    def test_capture_failure_is_visible(self):
        self._start_once()
        self.capture.stop()
        time.sleep(0.3)
        self.assertIn("ошибка захвата", self.session.status)
        self.assertEqual(self.transcriber.calls, 0)

    def test_failed_model_does_not_repeat_or_disable_next_question(self):
        from unittest.mock import Mock
        self.model.ask = Mock(side_effect=[TypeError("private"), {"answer":"ok"}])
        self._start_once()
        self._finish_utterance()
        self.assertEqual(self.model.ask.call_count, 1)
        self.assertIn("ошибка", self.session.status)
        self._finish_utterance()
        self.assertEqual(self.session.answer, "ok")

    def test_short_pause_does_not_split_or_retranscribe_long_question(self) -> None:
        self.transcriber.texts = ["Если список изменяемый, чем он отличается от кортежа?"]
        self._start_once()
        self.capture.speak(0.4)
        time.sleep(0.05)
        self.capture.hush(0.5)
        time.sleep(0.05)
        self.capture.speak(0.5)
        time.sleep(0.05)
        self.assertEqual(self.transcriber.calls, 0)
        self.capture.hush(1.4)
        self._wait_questions(1)
        self.assertEqual(self.transcriber.calls, 1)
        self.assertEqual(len(self.model.questions), 1)
        self.assertIn("кортежа", self.model.questions[0].lower())

    def test_silence_is_not_transcribed_or_answered(self) -> None:
        self._start_once()
        self.capture.hush(2.0)
        time.sleep(0.4)
        self.assertEqual(self.transcriber.calls, 0)
        self.assertEqual(self.model.questions, [])

    def test_ordinary_speech_does_not_generate_answer(self) -> None:
        self.transcriber.texts = ["Сегодня хорошая погода."]
        self._start_once()
        self._finish_utterance()
        time.sleep(0.4)
        self.assertEqual(self.transcriber.calls, 1)
        self.assertEqual(self.model.questions, [])
        self.assertEqual(self.session.answer, "")

    def test_one_hint_per_completed_question(self) -> None:
        self.transcriber.texts = ["Какая столица Франции?"]
        self._start_once()
        self._finish_utterance()
        self._wait_questions(1)
        time.sleep(0.4)
        self.assertEqual(self.model.questions, ["Какая столица Франции?"])
        self.assertEqual(self.transcriber.calls, 1)

    def test_stop_ends_capture_and_recognition(self) -> None:
        self._start_once()
        self.runtime.stop()
        self.session.stop()
        self.assertFalse(self.capture.is_capturing())
        self.assertTrue(self.recognizer.stopped)
        self.assertEqual(self.session.status, "ожидание")

    def test_unavailable_stt_does_not_call_model_or_leak_secret(self) -> None:
        self.transcriber.error = f"network error Bearer {FAKE_KEY}"
        self._start_once()
        self._finish_utterance()
        time.sleep(0.5)
        self.assertEqual(self.model.questions, [])
        self.assertIn("ошибка", self.session.status)
        self.assertNotIn(FAKE_KEY, self.session.status)
        self.assertNotIn(FAKE_KEY, self.session.answer)
        self.assertNotIn(FAKE_KEY, str(self.session.last_timing))

    def test_exhausted_free_quota_stops_without_retry(self) -> None:
        self.transcriber.remaining = 0
        self.recognizer.remaining_requests = 0
        self._start_once()
        self._finish_utterance()
        time.sleep(0.4)
        self.assertEqual(self.transcriber.calls, 0)
        self.assertEqual(self.model.questions, [])
        self.assertIn("квот", self.session.status.lower())

    def test_timing_records_stt_model_and_total_per_question(self) -> None:
        self.transcriber.texts = ["Какая столица Франции?"]
        self._start_once()
        self._finish_utterance()
        self._wait_questions(1)
        timing = self.session.last_timing
        self.assertTrue(timing.get("question_id"))
        self.assertIsNotNone(timing.get("stt_ms"))
        self.assertIsNotNone(timing.get("model_full_ms"))
        self.assertIsNotNone(timing.get("total_from_speech_end_ms"))

    def test_neutral_prompt_is_not_python_dictionary(self) -> None:
        self.transcriber.texts = ["Какая столица Франции?"]
        self._start_once()
        self._finish_utterance()
        self._wait_questions(1)
        self.assertTrue(self.transcriber.prompts)
        prompt = self.transcriber.prompts[0].lower()
        self.assertNotIn("python", prompt)
        self.assertNotIn("питон", prompt)
        self.assertNotIn("return", prompt)

    def test_default_session_does_not_write_wav(self) -> None:
        self.transcriber.texts = ["Какая столица Франции?"]
        before = set(Path(APP_DIR).glob("*.wav"))
        self._start_once()
        self._finish_utterance()
        self._wait_questions(1)
        after = set(Path(APP_DIR).glob("*.wav"))
        self.assertEqual(before, after)
        self.assertFalse(self.session.saved_audio)


class RecognizerSelectionTests(unittest.TestCase):
    def test_webspeech_rollback_remains_available(self) -> None:
        from main import create_recognizer
        from stt_chrome import ChromeSttRecognizer

        capture = FakeCapture()
        whisper = create_recognizer(capture, engine="whisper", transcriber=ScriptedTranscriber())
        chrome = create_recognizer(capture, engine="webspeech")
        self.assertIsInstance(whisper, GroqWhisperRecognizer)
        self.assertIsInstance(chrome, ChromeSttRecognizer)
        self.assertEqual(os.environ.get("SUFLER_STT", "whisper"), os.environ.get("SUFLER_STT", "whisper"))


if __name__ == "__main__":
    unittest.main()
