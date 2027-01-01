import threading
import unittest
from unittest.mock import patch

import live_providers as live
from groq_stand import parse_rate_limit_headers
from stt_whisper import _header_map
from model_status import ModelStatus, package_tokens


class StatusTests(unittest.TestCase):
    def test_only_balance_get_and_denied(self):
        with patch.object(live, "load_auth_key", return_value="fake"), patch.object(
                live, "build_ultra_ssl"), patch.object(live, "request_access_token",
                return_value=(200, "fake", 0)), patch.object(live, "HTTPSConnection") as https:
            conn = https.return_value
            response = conn.getresponse.return_value
            response.status = 403
            response.read.return_value = b'{"status":403,"message":"Permission denied"}'
            denied = live.fetch_balance()
            self.assertIsNone(denied.tokens)
            self.assertIn("403", denied.reason)
            self.assertIn("пакет", denied.reason.lower())
            self.assertEqual(conn.request.call_args.args, ("GET", "/v1/balance"))
            headers = {key.lower(): value for key, value in conn.request.call_args.kwargs["headers"].items()}
            self.assertTrue(headers.get("user-agent"))
            self.assertTrue(headers.get("authorization", "").startswith("Bearer "))
            conn.close.assert_called()
            response.status = 200
            response.read.return_value = b'{"balance":[{"usage":"GigaChat-3-Ultra","value":1234}]}'
            ok = live.fetch_balance()
            self.assertEqual(ok.tokens, 1234)
            self.assertFalse(ok.reason)

    def test_panel_without_network(self):
        import tkinter as tk
        from session import PrototypeSession
        from test_session import FakeCapture, FakeRecognizer
        from window import PrompterWindow
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        model = live.LiveFallbackModel()
        panel = PrompterWindow(root, PrototypeSession(FakeCapture(), FakeRecognizer(), model))
        panel.on_start()
        model.status.whisper({"remaining_requests_per_day":0})
        panel.on_stop()
        root.update_idletasks()
        lines = [line.cget("text") for line in panel.lines]
        self.assertIn("GigaChat-3-Ultra", lines[1])
        self.assertIn("gpt-oss", lines[2])
        self.assertIn("неизвестно", lines[2])
        self.assertIn("Мало", lines[3])
        self.assertIn("0 зап.", lines[3])
        self.assertIn("Cloudflare", lines[4])
        self.assertIn("живая цепочка нет", lines[4])
        self.assertNotIn("готов ·", lines[4])
        buttons = []

        def walk(widget):
            if widget.winfo_class() == "Button":
                buttons.append(str(widget.cget("text")))
            for child in widget.winfo_children():
                walk(child)

        walk(root)
        self.assertFalse(any("Баланс" in text for text in buttons))

    def test_old_completion_cannot_update_new_session(self):
        old = self.status.begin()
        self.status.reset()
        self.status.switch(old, "тайм-аута")
        self.status.finish(old, {}, None, None)
        self.assertNotIn("тайм", self.status.rows()[0][0])

    def setUp(self):
        self.status = ModelStatus(live.ULTRA_MODEL, live.GROQ_MODEL)

    def test_only_exact_package_and_real_zero(self):
        items = [{"usage":"GigaChat-Pro", "value":100}]
        read = lambda: package_tokens({"balance":items}, live.ULTRA_MODEL)
        self.assertIsNone(read())
        items.append({"usage":"GigaChat-3-Ultra","value":0})
        self.assertEqual(read(), 0)
        items.append(items[-1])
        self.assertIsNone(read())
        reason = live.balance_reason(
            {"balance": [{"usage": "GigaChat-Pro", "value": 100}]}, live.ULTRA_MODEL)
        self.assertIn("GigaChat-3-Ultra", reason)
        self.assertIn("GigaChat-Pro", reason)
        ultra_package = {"balance": [
            {"usage": "GigaChat-Ultra", "value": 4321},
            {"usage": "GigaChat-Pro", "value": 100},
            {"usage": "GigaChat", "value": 50},
        ]}
        self.assertEqual(package_tokens(ultra_package, live.ULTRA_MODEL), 4321)

    def test_background_failure_duplicate_and_warning(self):
        gate = threading.Event()
        def fetch():
            gate.wait(2)
            raise OSError("private")
        thread = self.status.refresh(fetch)
        self.assertIsNone(self.status.refresh(fetch))
        gate.set()
        thread.join(2)
        row = self.status.rows()[1][0]
        self.assertIn("сеть", row.lower())
        self.assertNotIn("неизвестно", row)
        self.assertNotIn("private", row)
        self.status.refresh(lambda: live.BalanceLookup(950, "")).join(2)
        row, warn = self.status.rows()[1]
        self.assertTrue(warn)
        self.assertIn("950", row)
        self.assertRegex(row, r"\d\d:\d\d:\d\d")

    def test_switch_and_distinct_headers(self):
        model = live.LiveFallbackModel()
        status = model.status
        status.whisper(_header_map({"X-RateLimit-Remaining-Requests":"71"}))
        def primary(p, prompt):
            p.calls = 1
            p.http_status = 429
            p._emit({"type":"quota","text":"private"})
        def backup(p, prompt):
            p.calls = 1
            p.inner.response_model = "actual-model"
            p.inner.usage = {"total_tokens":25}
            p.inner.rate_limits = parse_rate_limit_headers({
                "x-ratelimit-remaining-requests":"3", "x-ratelimit-limit-requests":"100",
                "x-ratelimit-remaining-tokens":"899"})
        with patch.object(live.LiveUltraProvider,"start",primary), patch.object(
                live.GroqPollAdapter,"start",backup), patch.object(live.GroqPollAdapter,
                "poll",return_value=[{"type":"fragment","text":"ok"},{"type":"done"}]):
            model.ask("test")
        active, ultra, groq, stt, _cloudflare = status.rows()
        self.assertIn("actual-model",active[0])
        self.assertIn("429",active[0])
        self.assertNotIn("private",active[0])
        self.assertTrue(groq[1])
        for number in ("3/100","899","25"):
            self.assertIn(number,groq[0])
        self.assertIn("71",stt[0])
        self.assertNotIn("899",stt[0])
        self.assertIn("неизвестно",stt[0])
        status.reset()
        self.assertNotIn("actual-model",status.rows()[0][0])
        self.assertIn("сеанс 0",status.rows()[2][0])

    def test_usage_once_per_answer(self):
        model = live.LiveFallbackModel()
        def primary(p, prompt):
            p.calls = 1
            p._consume(['{"choices":[{"delta":{"content":"yes"}}],"usage":{"total_tokens":7}}',
                        '{"usage":{"total_tokens":7}}'])
            p._emit({"type":"done"})
        with patch.object(live.LiveUltraProvider,"start",primary):
            model.ask("test")
            model.ask("test")
        self.assertIn("сеанс 14",model.status.rows()[1][0])
