"""Settings window: masked keys, explicit check, no automatic generation."""

from __future__ import annotations

import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from session import PrototypeSession
from test_session import FakeCapture, FakeModel, FakeRecognizer
from window import PrompterWindow

FAKE_GIGA = "giga-test-secret-do-not-leak-0123456789"
FAKE_GROQ = "gsk_test_fake_key_do_not_leak_0123456789"


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.session = PrototypeSession(FakeCapture(), FakeRecognizer(), FakeModel())
        self.window = PrompterWindow(self.root, self.session)
        self.root.update_idletasks()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_settings_button_opens_masked_fields_without_network(self) -> None:
        self.assertTrue(self.window.settings_button.winfo_exists())
        self.assertEqual(self.window.settings_button.cget("text"), "Настройки")
        with patch("settings.check_gigachat") as giga, patch("settings.check_groq") as groq:
            self.window.settings_button.invoke()
            dialog = self.window.settings_dialog
            self.assertIsNotNone(dialog)
            self.assertEqual(dialog.giga_entry.cget("show"), "*")
            self.assertEqual(dialog.groq_entry.cget("show"), "*")
            self.assertIn("GigaChat-3-Ultra", dialog.primary_var.get())
            self.assertIn("gpt-oss-120b", dialog.backup_var.get())
            giga.assert_not_called()
            groq.assert_not_called()
        self.assertFalse(self.session.capture.is_capturing())

    def test_saved_keys_are_masked_and_absent_from_store_report(self) -> None:
        import secrets_store
        with patch.object(secrets_store, "store_dir", return_value=Path(self.tmp.name)):
            secrets_store.save_keys(FAKE_GIGA, FAKE_GROQ)
            loaded = secrets_store.load_saved_keys()
            self.assertEqual(loaded["gigachat"], FAKE_GIGA)
            self.assertEqual(loaded["groq"], FAKE_GROQ)
            blob = b"".join(path.read_bytes() for path in Path(self.tmp.name).rglob("*") if path.is_file())
            self.assertNotIn(FAKE_GIGA.encode(), blob)
            self.assertNotIn(FAKE_GROQ.encode(), blob)
            report = secrets_store.public_status()
            self.assertNotIn(FAKE_GIGA, report)
            self.assertNotIn(FAKE_GROQ, report)

    def test_existing_word_keys_remain_fallback(self) -> None:
        import secrets_store
        with patch.object(secrets_store, "store_dir", return_value=Path(self.tmp.name)), \
             patch.object(secrets_store, "load_auth_key", return_value="word-giga"), \
             patch.object(secrets_store, "load_api_key", return_value="word-groq"):
            self.assertEqual(secrets_store.resolve_gigachat_key(), "word-giga")
            self.assertEqual(secrets_store.resolve_groq_key(), "word-groq")
            secrets_store.save_keys(FAKE_GIGA, FAKE_GROQ)
            self.assertEqual(secrets_store.resolve_gigachat_key(), FAKE_GIGA)
            self.assertEqual(secrets_store.resolve_groq_key(), FAKE_GROQ)

    def test_check_runs_only_on_explicit_button_and_hides_key(self) -> None:
        import secrets_store
        with patch.object(secrets_store, "store_dir", return_value=Path(self.tmp.name)):
            secrets_store.save_keys(FAKE_GIGA, FAKE_GROQ)
            self.window.open_settings()
            dialog = self.window.settings_dialog
            with patch("settings.check_gigachat", return_value="Подключение работает") as giga, \
                 patch("settings.check_groq", return_value="недействительный ключ") as groq:
                giga.assert_not_called()
                groq.assert_not_called()
                dialog.check_button.invoke()
                giga.assert_called_once()
                groq.assert_called_once()
            text = dialog.result_var.get()
            self.assertIn("Подключение работает", text)
            self.assertIn("недействительный ключ", text)
            self.assertNotIn(FAKE_GIGA, text)
            self.assertNotIn(FAKE_GROQ, text)
            self.assertEqual(dialog.giga_entry.get(), FAKE_GIGA)
            self.assertEqual(dialog.giga_entry.cget("show"), "*")

    def test_cloudflare_token_is_masked_and_check_skips_workers_ai(self) -> None:
        import secrets_store
        fake_token = "cf_test_token_do_not_leak_0123456789"
        with patch.object(secrets_store, "store_dir", return_value=Path(self.tmp.name)):
            secrets_store.save_cloudflare("acct_test_do_not_leak", fake_token)
            self.window.open_settings()
            dialog = self.window.settings_dialog
            self.assertEqual(dialog.cf_token_entry.cget("show"), "*")
            self.assertEqual(dialog.cf_token_entry.get(), fake_token)
            with patch("settings.check_gigachat", return_value="Подключение работает"), \
                 patch("settings.check_groq", return_value="Подключение работает"), \
                 patch("stt_cloudflare.urlopen") as cloudflare_http:
                dialog.check_button.invoke()
                cloudflare_http.assert_not_called()
            self.assertNotIn(fake_token, dialog.result_var.get())


if __name__ == "__main__":
    unittest.main()
