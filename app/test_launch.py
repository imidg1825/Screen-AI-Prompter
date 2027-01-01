"""Exercise ordinary window commands with fake capture, STT and model only."""
import unittest
from unittest.mock import Mock, patch
import tkinter as tk

import main
from test_session import FakeCapture, FakeModel, FakeRecognizer


class LaunchTests(unittest.TestCase):
    def test_second_launch_activates_without_constructing_pipeline(self):
        with patch.object(main, "acquire_instance", return_value=None), \
             patch.object(main, "activate_existing", create=True) as activate, \
             patch.object(main, "MeteredCapture") as capture:
            main.main()
        activate.assert_called_once_with()
        capture.assert_not_called()

    def test_idle_start_stop_and_close_with_active_capture(self):
        capture = FakeCapture()
        recognizer = FakeRecognizer()
        model = FakeModel()
        model.close = Mock()
        runtime = Mock()
        root = tk.Tk()
        root.withdraw()
        def cleanup():
            try:
                root.destroy()
            except tk.TclError:
                pass
        self.addCleanup(cleanup)
        panels = []
        panel_class = main.PrompterWindow

        def build(*args):
            panel = panel_class(*args)
            panels.append(panel)
            return panel

        def run():
            panel, = panels
            self.assertEqual(capture.start_calls, 0)
            self.assertIn("ожидание", panel.status_var.get())
            panel.start_button.invoke()
            panel.start_button.invoke()
            self.assertEqual(capture.start_calls, 1)
            runtime.start.assert_called_once()
            panel.stop_button.invoke()
            self.assertFalse(capture.is_capturing())
            self.assertTrue(recognizer.stopped)
            panel.start_button.invoke()
            self.assertTrue(capture.is_capturing())
            root.tk.call(root.protocol("WM_DELETE_WINDOW"))

        with patch.object(main, "acquire_instance", return_value=1), \
             patch.object(main, "enable"), patch.object(main, "event"), \
             patch.object(main, "MeteredCapture", return_value=capture), \
             patch.object(main, "create_recognizer", return_value=recognizer), \
             patch.object(main, "LiveFallbackModel", return_value=model), \
             patch.object(main, "PrototypeRuntime", return_value=runtime), \
             patch.object(main.tk, "Tk", return_value=root), \
             patch.object(main.threading, "excepthook"), \
             patch.object(main, "PrompterWindow", side_effect=build), \
             patch.object(root, "mainloop", side_effect=run):
            main.main()
        self.assertEqual(runtime.stop.call_count, 2)
        self.assertFalse(capture.is_capturing())
        self.assertTrue(recognizer.stopped)
        model.close.assert_called_once()

