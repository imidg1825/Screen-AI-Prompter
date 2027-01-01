"""Minimal window contract tests. Not a final visual design check."""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from test_session import FakeCapture, FakeModel, FakeRecognizer
from session import PrototypeSession
from window import PrompterWindow


class WindowTests(unittest.TestCase):
    def test_streamed_pairs_have_boundaries_and_actual_model_per_answer(self):
        snapshots = []
        results = iter([("Париж.", "GigaChat-3-Ultra:32.9.16.9"),
                        ("Лёд легче воды.", "openai/gpt-oss-120b")])

        def stream(question, on_fragment):
            answer, model = next(results)
            for text in (answer[:2], answer):
                on_fragment(text)
                self.window.refresh()
                snapshots.append(self.window.history.get("1.0", "end-1c"))
            return {"answer":answer, "model":model}

        self.session.model.ask = stream
        self.window.on_start()
        self.session.feed_transcript("Какая столица Франции?")
        self.window.refresh()
        self.session.feed_transcript("Почему лёд плавает?")
        self.window.refresh()
        self.window.on_stop()
        for text in snapshots[2:]:
            self.assertRegex(text, r"Париж\.\n─+\nВопрос\nПочему лёд плавает\?\nОтвет\nЛё")
            self.assertEqual(text.count("Париж."), 1)
            self.assertEqual(text.count("Вопрос\n"), 2)
        final = self.window.history.get("1.0", "end-1c")
        self.assertIn("Вопрос\nКакая столица Франции?\nОтвет · GigaChat-3-Ultra:32.9.16.9\nПариж.", final)
        self.assertIn("Ответ · openai/gpt-oss-120b\nЛёд легче воды.", final)
        self.assertEqual(final.count("─\n"), 1)
        self.assertEqual(final.count("Лёд легче воды."), 1)
        self.window.clear_button.invoke()
        self.assertFalse(self.window.history.get("1.0", "end-1c"))

    def test_multiple_pairs_in_one_refresh_without_reported_model(self):
        self.window.on_start()
        self.session.feed_transcript("Что такое ветер?")
        self.session.feed_transcript("Почему идёт дождь?")
        self.window.on_stop()
        text = self.window.history.get("1.0", "end-1c")
        self.assertEqual(text.count("\nОтвет\n"), 2)
        self.assertEqual(text.count("─\n"), 1)
        self.assertNotIn(" · ", text)

    def test_streaming_preview_is_replaced_once_and_error_is_not_saved(self):
        self.window.on_start()
        def stream(question, on_fragment):
            on_fragment("Вода")
            self.window.refresh()
            self.assertIn("Вода", self.window.history.get("1.0", "end"))
            on_fragment("Вода замерзает.")
            self.window.refresh()
            return {"answer":"Вода замерзает."}
        self.session.model.ask = stream
        self.session.feed_transcript("Что происходит при охлаждении?")
        self.window.refresh()
        self.session.model.ask = lambda question: {"answer":"Обрыв", "error":"failed"}
        self.session.feed_transcript("Что произошло?")
        self.window.on_stop()
        text = self.window.history.get("1.0", "end")
        self.assertEqual(text.count("Вода"), 1)
        self.assertNotIn("Обрыв", text)
        self.assertEqual(len(self.session.history), 1)

    def test_ui_keeps_history_after_thirty_seconds_stop_and_restart(self):
        import time
        self.window.on_start()
        self.session.feed_transcript("Какая столица Франции?")
        self.session.finished_at = time.perf_counter()-29
        self.window.refresh()
        self.assertTrue(self.window.answer_var.get())
        self.session.finished_at -= 2
        self.window.refresh()
        self.assertTrue(self.window.answer_var.get())
        self.session.feed_transcript("Как работает компас?")
        self.window.on_stop()
        self.assertFalse(self.session.capture.is_capturing())
        self.window.on_start()
        self.session.feed_transcript("Почему небо голубое?")
        self.window.on_stop()
        self.window.refresh()
        text = self.window.history.get("1.0", "end")
        self.assertLess(text.index("Франции"), text.index("компас"))
        self.assertLess(text.index("компас"), text.index("небо"))
        self.assertEqual(text.count("Кортеж"), 3)
        self.window.clear_button.invoke()
        self.assertFalse(self.window.history.get("1.0", "end").strip())
        self.assertFalse(self.session.history)

    def test_diagnostics_do_not_serialize_content(self):
        from unittest.mock import patch
        import tempfile
        import diagnostics
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"events.jsonl"
            with patch.object(diagnostics, "_path", path):
                diagnostics.event("test", "private", secret="private", http=403)
                self.window.on_start()
                self.session.feed_transcript("Что такое Private?")
                self.window.refresh()
            data = path.read_text().lower()
            self.assertIn("ui_full", data)
            self.assertNotIn("private", data)
            self.assertNotIn(self.session.answer.lower(), data)

    def test_idle_running_stop_controls_and_ui_measurements(self):
        from unittest.mock import patch
        import time
        self.window.refresh()
        self.assertEqual(str(self.window.stop_button["state"]), "disabled")
        self.window.on_start()
        self.assertEqual(str(self.window.start_button["state"]), "disabled")
        self.session.note_stt({"question_id":"q1", "speech_ended_at":time.perf_counter()-2})
        self.session.feed_transcript("Что такое Python?")
        with patch("window.event") as log:
            self.window.refresh()
            self.window.refresh()
            self.assertEqual([c.args[0] for c in log.call_args_list], ["ui_first", "ui_full"])
        self.window.on_stop()
        self.assertTrue(self.window.answer_var.get())
        self.assertEqual(str(self.window.start_button["state"]), "normal")

    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.session = PrototypeSession(
            capture=FakeCapture(),
            recognizer=FakeRecognizer(),
            model=FakeModel(),
        )
        self.window = PrompterWindow(self.root, self.session)
        self.root.update_idletasks()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_window_has_start_stop_status_question_and_answer(self) -> None:
        self.assertTrue(self.window.start_button.winfo_exists())
        self.assertTrue(self.window.stop_button.winfo_exists())
        self.assertIn("ожидание", self.window.status_var.get())
        self.assertEqual(self.window.question_var.get(), "")
        self.assertEqual(self.window.answer_var.get(), "")

    def test_window_is_movable_resizable_and_always_on_top(self) -> None:
        self.assertTrue(bool(self.root.resizable()[0]))
        self.assertTrue(bool(self.root.resizable()[1]))
        self.assertTrue(bool(self.root.attributes("-topmost")))
        self.assertFalse(bool(self.root.overrideredirect()))

    def test_complete_question_and_short_answer_are_displayed(self) -> None:
        self.window.on_start()
        self.session.feed_transcript(
            "Чем отличается список от кортежа в Python?",
            is_final=True,
        )
        self.window.refresh()
        self.assertIn("список", self.window.question_var.get().lower())
        self.assertIn("кортеж", self.window.question_var.get().lower())
        self.assertTrue(self.window.answer_var.get().strip())

    def test_stop_button_stops_capture(self) -> None:
        self.window.on_start()
        self.assertTrue(self.session.capture.is_capturing())
        self.window.on_stop()
        self.assertFalse(self.session.capture.is_capturing())
        self.assertIn("ожидание", self.window.status_var.get())

    def test_compact_controls_keep_full_captions_visible(self) -> None:
        captions = {
            self.window.start_button: "Старт",
            self.window.stop_button: "Стоп",
            self.window.settings_button: "Настройки",
            self.window.clear_button: "Очистить историю",
        }
        for button, text in captions.items():
            self.assertEqual(button.cget("text"), text)
            self.assertTrue(button.winfo_exists())
            self.assertGreater(button.winfo_reqwidth(), 1)
        self.assertTrue(self.window.indicator.winfo_exists())
        self.assertEqual(self.window.indicator_var.get(), "остановлен")
        self.assertIn("ожидание", self.window.status_var.get())
        self.assertEqual(self.root.title(), "Экранный суфлёр")
        width, height = (int(part) for part in self.root.geometry().split("+")[0].split("x"))
        self.assertEqual((width, height), (480, 280))

    def test_answer_stays_readable_after_stop(self) -> None:
        self.window.on_start()
        self.session.feed_transcript("Какая столица Франции?")
        self.window.refresh()
        self.window.on_stop()
        text = self.window.history.get("1.0", "end-1c")
        self.assertIn("Какая столица Франции?", text)
        self.assertTrue(self.window.answer_var.get().strip())
        self.assertIn(self.window.answer_var.get().strip(), text)
        self.assertEqual(self.window.indicator_color, "red")
        self.assertIn("останов", self.window.indicator_var.get())


class WindowModelsPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        from model_status import ModelStatus

        self.root = tk.Tk()
        self.root.withdraw()
        model = FakeModel()
        model.status = ModelStatus("GigaChat-3-Ultra", "openai/gpt-oss-120b")
        model.status.set_cloudflare({"ready": "WAV 5/5, живая цепочка нет", "neurons_left": 9977})
        self.session = PrototypeSession(FakeCapture(), FakeRecognizer(), model)
        self.window = PrompterWindow(self.root, self.session)
        self.root.update_idletasks()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_models_panel_starts_collapsed(self) -> None:
        self.assertTrue(self.window.models_toggle.winfo_exists())
        self.assertEqual(self.window.models_toggle.cget("text"), "Модели и лимиты")
        self.assertFalse(self.window.models_expanded)
        self.assertEqual(self.window.models_panel.winfo_manager(), "")
        width, height = (int(part) for part in self.root.geometry().split("+")[0].split("x"))
        self.assertEqual((width, height), (480, 280))

    def test_models_panel_expands_full_values_and_collapses_back(self) -> None:
        self.root.deiconify()
        self.root.update()
        compact = self.root.geometry().split("+")[0]
        self.window.models_toggle.invoke()
        self.root.update()
        self.assertTrue(self.window.models_expanded)
        self.assertEqual(self.window.models_panel.winfo_manager(), "pack")
        lines = [line.cget("text") for line in self.window.lines]
        joined = "\n".join(lines)
        self.assertIn("GigaChat-3-Ultra", joined)
        self.assertIn("gpt-oss-120b", joined)
        self.assertIn("Groq Whisper", joined)
        self.assertIn("Cloudflare", joined)
        self.assertIn("9977", joined)
        expanded_height = int(self.root.geometry().split("+")[0].split("x")[1])
        self.assertGreater(expanded_height, int(compact.split("x")[1]))
        self.window.models_toggle.invoke()
        self.root.update()
        self.assertFalse(self.window.models_expanded)
        self.assertEqual(self.window.models_panel.winfo_manager(), "")
        self.assertEqual(self.root.geometry().split("+")[0], compact)


if __name__ == "__main__":
    unittest.main()
