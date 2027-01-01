"""STT bridge command tests. No Chrome launch and no model calls."""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from stt_chrome import ChromeSttRecognizer
from test_session import FakeCapture


class SttBridgeCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recognizer = ChromeSttRecognizer(FakeCapture(), autostart=False)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.recognizer._make_handler())
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def test_request_final_is_delivered_once_to_the_stt_page(self) -> None:
        with urllib.request.urlopen(self.base + "/command", timeout=2) as response:
            idle = json.loads(response.read().decode("utf-8"))
        self.assertFalse(idle["flush"])
        self.recognizer.request_final()
        with urllib.request.urlopen(self.base + "/command", timeout=2) as response:
            first = json.loads(response.read().decode("utf-8"))
        with urllib.request.urlopen(self.base + "/command", timeout=2) as response:
            second = json.loads(response.read().decode("utf-8"))
        self.assertTrue(first["flush"])
        self.assertFalse(second["flush"])

    def test_stt_page_stops_recognition_on_flush_and_keeps_session_open(self) -> None:
        html = (APP_DIR / "stt_page.html").read_text(encoding="utf-8")
        self.assertIn('fetch("/command")', html)
        self.assertIn("recognition.stop()", html)
        self.assertIn("pollFlush()", html)
        self.assertIn("if (!running || userStopped) return;", html)
        self.assertIn('error === "aborted"', html)


if __name__ == "__main__":
    unittest.main()
