"""Inspect both production HTTP payloads in memory, without credentials or network."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_providers as providers
import live_groq
from generation import answer_question
from test_generation import ScriptedProvider


class HintTests(unittest.TestCase):
    def test_interrupted_backup_is_not_a_completed_hint(self):
        primary = ScriptedProvider("ultra", [{"type":"error"}])
        backup = ScriptedProvider("groq", [{"type":"fragment", "text":"Начало"},
                                            {"type":"error", "text":"interrupted"}])
        result = answer_question(primary, backup, "Вопрос?")
        self.assertTrue(result["error"])
        self.assertEqual(backup.calls, 1)

    def test_identical_short_system_message_and_unmodified_user_question(self):
        question = "При каком условии вода кипит при 100 °C?"
        ultra = providers.LiveUltraProvider()
        groq = providers.GroqPollAdapter().inner
        with patch.object(ultra, "_ensure_token"), patch.object(providers, "urlopen", side_effect=OSError) as primary, \
             patch.object(live_groq, "load_api_key", return_value="fake"), \
             patch.object(live_groq, "build_ssl_context"), patch.object(live_groq, "urlopen", side_effect=OSError) as backup:
            ultra._run(question)
            groq._run(question)
        payloads = [json.loads(call.call_args.args[0].data) for call in (primary, backup)]
        self.assertEqual([p["model"] for p in payloads], ["GigaChat-3-Ultra","openai/gpt-oss-120b"])
        self.assertEqual(payloads[0]["messages"], payloads[1]["messages"])
        system, user = payloads[0]["messages"]
        self.assertEqual(user, {"role":"user","content":question})
        self.assertEqual(system["role"], "system")
        prompt = system["content"].lower()
        for part in ("устн", "язык", "два коротк", "простыми", "бытов", "терминолог",
                     "подробн", "справк", "без вступлен", "повтор", "услови", "обращен",
                     "канцелярит", "скоб", "кода", "термин"):
            self.assertIn(part, prompt)
        self.assertNotRegex(prompt, "python|питон|кортеж|словар|append|insert")
        self.assertTrue(all(p["stream"] for p in payloads))

    def test_long_qualifier_is_preserved_in_both_paths(self):
        answer = "Да. " + "Важное условие " * 22 + "сохраняется целиком."
        for use_backup in (False, True):
            stream = [{"type":"fragment","text":answer[:5]}, {"type":"fragment","text":answer[5:]}, {"type":"done"}]
            primary = ScriptedProvider("ultra", [{"type":"error"}] if use_backup else stream)
            backup = ScriptedProvider("groq", stream)
            result = answer_question(primary, backup, "Вопрос?")
            self.assertEqual(result["answer"], answer)
            self.assertEqual(result["used"], "groq" if use_backup else "ultra")

