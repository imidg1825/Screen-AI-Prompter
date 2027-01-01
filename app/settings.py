"""Settings window for existing keys, connected models and explicit checks."""

from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bundle_paths import app_dir, experiment_dir, project_root

APP_DIR = app_dir()
PROJECT_ROOT = project_root()
GIGA_DIR = experiment_dir("gigachat-test")
GROQ_DIR = experiment_dir("groq-test")
for path in (GIGA_DIR, GROQ_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from gigachat_stand import (  # noqa: E402
    StandError as UltraStandError,
    build_ssl_context as build_ultra_ssl,
    request_access_token,
)
from groq_stand import USER_AGENT as GROQ_USER_AGENT  # noqa: E402
from groq_stand import build_ssl_context as build_groq_ssl  # noqa: E402
from secrets_store import (  # noqa: E402
    load_saved_keys,
    public_status,
    resolve_gigachat_key,
    resolve_groq_key,
    save_cloudflare,
    save_keys,
    store_dir,
)

PRIMARY_MODELS = ("GigaChat-3-Ultra",)
BACKUP_MODELS = ("openai/gpt-oss-120b",)
STT_MODELS = ("whisper-large-v3-turbo", "webspeech")
GIGA_MODELS_URL = "https://api.giga.chat/v1/models"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
USER_AGENT = "ScreenPrompter/1.0"


def settings_path() -> Path:
    folder = store_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "settings.json"


def load_settings() -> dict[str, str]:
    defaults = {
        "primary": PRIMARY_MODELS[0],
        "backup": BACKUP_MODELS[0],
        "stt": STT_MODELS[0],
    }
    path = store_dir() / "settings.json"
    if not path.is_file():
        return defaults
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return defaults
    if not isinstance(payload, dict):
        return defaults
    for key, allowed in (
        ("primary", PRIMARY_MODELS),
        ("backup", BACKUP_MODELS),
        ("stt", STT_MODELS),
    ):
        value = str(payload.get(key) or "")
        if value in allowed:
            defaults[key] = value
    return defaults


def save_settings(primary: str, backup: str, stt: str) -> None:
    payload = load_settings()
    if primary in PRIMARY_MODELS:
        payload["primary"] = primary
    if backup in BACKUP_MODELS:
        payload["backup"] = backup
    if stt in STT_MODELS:
        payload["stt"] = stt
    settings_path().write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _reason(status: int | None, body: str = "") -> str:
    text = (body or "").lower()
    if status in {401, 403} or "invalid" in text or "unauthorized" in text:
        return "недействительный ключ"
    if status == 404 or "not found" in text or "no access" in text:
        return "нет доступа к модели"
    if status in {402, 429} or "quota" in text or "limit" in text:
        return "лимит"
    if status:
        return f"сеть или сервис (HTTP {status})"
    return "сеть"


def _model_ids(payload) -> set[str]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return set()
    names = set()
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            names.add(str(item["id"]))
    return names


def check_gigachat(key: str | None = None, model: str = PRIMARY_MODELS[0]) -> str:
    secret = (key or "").strip() or resolve_gigachat_key()
    try:
        context = build_ultra_ssl()
        _status, token, _oauth_ms = request_access_token(secret, context=context, timeout=8)
        request = Request(
            GIGA_MODELS_URL,
            method="GET",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        with urlopen(request, context=context, timeout=8) as response:
            payload = json.loads(response.read(65536).decode("utf-8"))
        names = _model_ids(payload)
        if names and model not in names and "GigaChat-Ultra" not in names:
            return "нет доступа к модели"
        return "Подключение работает"
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")[:200] if exc.fp else ""
        return _reason(int(exc.code), raw.replace(secret, ""))
    except (URLError, TimeoutError, OSError, UltraStandError, ValueError, json.JSONDecodeError):
        return "сеть"


def check_groq(key: str | None = None, model: str = BACKUP_MODELS[0]) -> str:
    secret = (key or "").strip() or resolve_groq_key()
    try:
        request = Request(
            GROQ_MODELS_URL,
            method="GET",
            headers={
                "Authorization": f"Bearer {secret}",
                "Accept": "application/json",
                "User-Agent": GROQ_USER_AGENT,
            },
        )
        with urlopen(request, context=build_groq_ssl(), timeout=8) as response:
            payload = json.loads(response.read(65536).decode("utf-8"))
        names = _model_ids(payload)
        if names and model not in names:
            return "нет доступа к модели"
        return "Подключение работает"
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")[:200] if exc.fp else ""
        return _reason(int(exc.code), raw.replace(secret, ""))
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return "сеть"


class SettingsDialog:
    def __init__(self, parent: tk.Tk) -> None:
        self.win = tk.Toplevel(parent)
        self.win.title("Настройки")
        self.win.transient(parent)
        self.win.resizable(False, False)
        saved = load_saved_keys()
        current = load_settings()
        pad = {"padx": 10, "pady": 4}

        tk.Label(self.win, text="Ключ GigaChat").grid(row=0, column=0, sticky="w", **pad)
        self.giga_entry = tk.Entry(self.win, show="*", width=42)
        self.giga_entry.grid(row=0, column=1, **pad)
        if saved.get("gigachat"):
            self.giga_entry.insert(0, saved["gigachat"])

        tk.Label(self.win, text="Ключ Groq").grid(row=1, column=0, sticky="w", **pad)
        self.groq_entry = tk.Entry(self.win, show="*", width=42)
        self.groq_entry.grid(row=1, column=1, **pad)
        if saved.get("groq"):
            self.groq_entry.insert(0, saved["groq"])

        tk.Label(self.win, text="Cloudflare Account ID").grid(row=2, column=0, sticky="w", **pad)
        self.cf_account_entry = tk.Entry(self.win, width=42)
        self.cf_account_entry.grid(row=2, column=1, **pad)
        if saved.get("cloudflare_account_id"):
            self.cf_account_entry.insert(0, saved["cloudflare_account_id"])

        tk.Label(self.win, text="Cloudflare API token").grid(row=3, column=0, sticky="w", **pad)
        self.cf_token_entry = tk.Entry(self.win, show="*", width=42)
        self.cf_token_entry.grid(row=3, column=1, **pad)
        if saved.get("cloudflare_token"):
            self.cf_token_entry.insert(0, saved["cloudflare_token"])

        tk.Label(self.win, text="Основная модель").grid(row=4, column=0, sticky="w", **pad)
        self.primary_var = tk.StringVar(value=current["primary"])
        ttk.Combobox(
            self.win, textvariable=self.primary_var, values=PRIMARY_MODELS, state="readonly", width=39
        ).grid(row=4, column=1, **pad)

        tk.Label(self.win, text="Резервная модель").grid(row=5, column=0, sticky="w", **pad)
        self.backup_var = tk.StringVar(value=current["backup"])
        ttk.Combobox(
            self.win, textvariable=self.backup_var, values=BACKUP_MODELS, state="readonly", width=39
        ).grid(row=5, column=1, **pad)

        tk.Label(self.win, text="Распознавание").grid(row=6, column=0, sticky="w", **pad)
        self.stt_var = tk.StringVar(value=current["stt"])
        ttk.Combobox(
            self.win, textvariable=self.stt_var, values=STT_MODELS, state="readonly", width=39
        ).grid(row=6, column=1, **pad)

        buttons = tk.Frame(self.win)
        buttons.grid(row=7, column=0, columnspan=2, sticky="ew", **pad)
        tk.Button(buttons, text="Сохранить", command=self.save).pack(side="left")
        self.check_button = tk.Button(buttons, text="Проверить подключение", command=self.check)
        self.check_button.pack(side="left", padx=(8, 0))

        self.result_var = tk.StringVar(value=public_status())
        tk.Label(self.win, textvariable=self.result_var, wraplength=420, justify="left").grid(
            row=8, column=0, columnspan=2, sticky="w", **pad
        )

    def save(self) -> None:
        save_keys(self.giga_entry.get(), self.groq_entry.get())
        save_cloudflare(self.cf_account_entry.get(), self.cf_token_entry.get())
        save_settings(self.primary_var.get(), self.backup_var.get(), self.stt_var.get())
        self.result_var.set("Сохранено. " + public_status())

    def check(self) -> None:
        giga = check_gigachat(self.giga_entry.get(), self.primary_var.get())
        groq = check_groq(self.groq_entry.get(), self.backup_var.get())
        self.result_var.set(f"GigaChat: {giga}. Groq: {groq}.")
