"""Windows DPAPI store for GigaChat/Groq keys. Secrets stay out of the repo."""

from __future__ import annotations

import json
import os
import sys
from ctypes import POINTER, Structure, byref, c_char, cast, create_string_buffer, windll, wintypes
from pathlib import Path

from bundle_paths import app_dir, experiment_dir, project_root

APP_DIR = app_dir()
PROJECT_ROOT = project_root()
GIGA_DIR = experiment_dir("gigachat-test")
GROQ_DIR = experiment_dir("groq-test")
for path in (GIGA_DIR, GROQ_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from gigachat_stand import load_auth_key  # noqa: E402
from groq_stand import load_api_key  # noqa: E402

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DATA_BLOB(Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", POINTER(c_char))]


def store_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return root / "ScreenPrompter"


def _blob(data: bytes) -> DATA_BLOB:
    buffer = create_string_buffer(data, len(data))
    blob = DATA_BLOB(len(data), cast(buffer, POINTER(c_char)))
    blob._buffer = buffer  # keep alive
    return blob


def _protect(data: bytes) -> bytes:
    inbound, outbound = _blob(data), DATA_BLOB()
    if not windll.crypt32.CryptProtectData(
        byref(inbound), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, byref(outbound)
    ):
        raise OSError("не удалось защитить ключи")
    try:
        return bytes(cast(outbound.pbData, POINTER(c_char * outbound.cbData)).contents)
    finally:
        windll.kernel32.LocalFree(outbound.pbData)


def _unprotect(data: bytes) -> bytes:
    inbound, outbound = _blob(data), DATA_BLOB()
    if not windll.crypt32.CryptUnprotectData(
        byref(inbound), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, byref(outbound)
    ):
        raise OSError("не удалось прочитать ключи")
    try:
        return bytes(cast(outbound.pbData, POINTER(c_char * outbound.cbData)).contents)
    finally:
        windll.kernel32.LocalFree(outbound.pbData)


def _vault_path() -> Path:
    folder = store_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "keys.dpapi"


def load_saved_keys() -> dict[str, str]:
    path = store_dir() / "keys.dpapi"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(_unprotect(path.read_bytes()).decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        "gigachat": str(payload.get("gigachat") or ""),
        "groq": str(payload.get("groq") or ""),
        "cloudflare_account_id": str(payload.get("cloudflare_account_id") or ""),
        "cloudflare_token": str(payload.get("cloudflare_token") or ""),
    }


def save_keys(gigachat: str = "", groq: str = "") -> None:
    current = load_saved_keys()
    if gigachat:
        current["gigachat"] = gigachat.strip()
    if groq:
        current["groq"] = groq.strip()
    raw = json.dumps(current, ensure_ascii=False).encode("utf-8")
    _vault_path().write_bytes(_protect(raw))


def save_cloudflare(account_id: str = "", api_token: str = "") -> None:
    current = load_saved_keys()
    if account_id:
        current["cloudflare_account_id"] = account_id.strip()
    if api_token:
        current["cloudflare_token"] = api_token.strip()
    raw = json.dumps(current, ensure_ascii=False).encode("utf-8")
    _vault_path().write_bytes(_protect(raw))


def resolve_gigachat_key() -> str:
    saved = load_saved_keys().get("gigachat") or ""
    return saved or load_auth_key()


def resolve_groq_key() -> str:
    saved = load_saved_keys().get("groq") or ""
    return saved or load_api_key()


def public_status() -> str:
    saved = load_saved_keys()
    parts = []
    parts.append("GigaChat: сохранён" if saved.get("gigachat") else "GigaChat: локальный файл")
    parts.append("Groq: сохранён" if saved.get("groq") else "Groq: локальный файл")
    parts.append(
        "Cloudflare: сохранён"
        if saved.get("cloudflare_account_id") and saved.get("cloudflare_token")
        else "Cloudflare: не подключён"
    )
    return " · ".join(parts)
