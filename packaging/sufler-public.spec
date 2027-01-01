# -*- mode: python ; coding: utf-8 -*-
"""Public one-file windowed build. Same recipe as sufler.spec; different EXE name."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "app" / "sufler.ico"), "app"),
    (str(ROOT / "app" / "stt_page.html"), "app"),
    (
        str(ROOT / "experiments" / "gigachat-test" / "certs" / "russian_trusted_root_ca_pem.crt"),
        "experiments/gigachat-test/certs",
    ),
    (
        str(ROOT / "experiments" / "gigachat-test" / "certs" / "russian_trusted_sub_ca_pem.crt"),
        "experiments/gigachat-test/certs",
    ),
]

a = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[
        str(ROOT / "app"),
        str(ROOT / "experiments" / "gigachat-test"),
        str(ROOT / "experiments" / "groq-test"),
        str(ROOT / "experiments" / "model-fallback"),
        str(ROOT / "experiments" / "complete-question"),
    ],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "bundle_paths",
        "detector",
        "gigachat_stand",
        "groq_stand",
        "live_groq",
        "numpy",
        "tkinter",
        "tkinter.scrolledtext",
        "tkinter.ttk",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(ROOT / "packaging" / "rthook_sufler.py")],
    excludes=["pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Screen-Prompter-Windows",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "app" / "sufler.ico"),
)
