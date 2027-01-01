"""Minimal always-on-top panel for the prototype."""

from __future__ import annotations

import tkinter as tk
from tkinter.scrolledtext import ScrolledText
import time
import threading
from diagnostics import event

BG = "#2b3036"
PANEL = "#343a40"
FG = "#f3f4f6"
MUTED = "#c5cdd6"
LINE = "#4b5560"
BTN = "#3d444c"
BTN_ACTIVE = "#4a535c"
FONT = ("Segoe UI", 9)
FONT_HINT = ("Segoe UI", 11)
FONT_HEAD = ("Segoe UI", 10, "bold")
FONT_SMALL = ("Segoe UI", 8)
COMPACT = "480x280"
PAD = 8


def enable_dpi_awareness() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class PrompterWindow:
    def __init__(self, root: tk.Tk, session) -> None:
        enable_dpi_awareness()
        self.root = root
        self.session = session
        self.session.ui_delivered = threading.Event()
        self._shown_first = self._shown_full = None
        root.title("Экранный суфлёр")
        root.configure(bg=BG)
        root.geometry(COMPACT + "+40+40")
        root.minsize(420, 240)
        root.resizable(True, True)
        root.attributes("-topmost", True)
        self._compact_size = COMPACT

        controls = tk.Frame(root, bg=BG)
        controls.pack(fill="x", padx=PAD, pady=(PAD, 4))
        self.start_button = self._button(controls, "Старт", self.on_start)
        self.start_button.pack(side="left")
        self.stop_button = self._button(controls, "Стоп", self.on_stop)
        self.stop_button.pack(side="left", padx=(6, 0))
        self.settings_button = self._button(controls, "Настройки", self.open_settings)
        self.settings_button.pack(side="left", padx=(6, 0))
        self.settings_dialog = None
        self.indicator = tk.Canvas(controls, width=12, height=12, highlightthickness=0, bg=BG)
        self.indicator.pack(side="left", padx=(10, 4))
        self._lamp = self.indicator.create_oval(2, 2, 10, 10, fill="#c0392b", outline="")
        self.indicator_color = "red"
        self.indicator_var = tk.StringVar(value="остановлен")
        tk.Label(controls, textvariable=self.indicator_var, bg=BG, fg=FG, font=FONT).pack(side="left")
        self.clear_button = self._button(controls, "Очистить историю", self.clear_history)
        self.clear_button.pack(side="right")

        status_row = tk.Frame(root, bg=BG)
        status_row.pack(fill="x", padx=PAD, pady=(0, 4))
        self.status_var = tk.StringVar(value=f"Статус: {session.status}")
        self.status_label = tk.Label(
            status_row, textvariable=self.status_var, bg=BG, fg=FG, font=FONT,
            anchor="w", justify="left", wraplength=450,
        )
        self.status_label.pack(fill="x")
        self.timing_var = tk.StringVar(value="")
        self.timing_label = tk.Label(
            root, textvariable=self.timing_var, bg=BG, fg=MUTED, font=FONT_SMALL, anchor="w",
        )
        self.timing_label.pack(fill="x", padx=PAD)

        self.models = getattr(session.model, "status", None)
        self.last_rows = None
        self.models_expanded = False
        self.lines = []
        self.models_toggle = None
        self.models_panel = None
        if self.models:
            self.models_toggle = self._button(root, "Модели и лимиты", self.toggle_models)
            self.models_toggle.pack(anchor="w", padx=PAD, pady=(0, 4))
            self.models_panel = tk.Frame(root, bg=PANEL, padx=8, pady=6)
            header = tk.Label(
                self.models_panel, text="Остатки на указанное время",
                bg=PANEL, fg=FG, font=FONT_HEAD, anchor="w",
            )
            header.pack(fill="x")
            for _ in range(5):
                line = tk.Label(
                    self.models_panel, anchor="w", justify="left", bg=PANEL, fg=FG,
                    font=FONT_SMALL, pady=1,
                )
                line.pack(fill="x")
                self.lines.append(line)
            self.models_panel.bind("<Configure>", self._wrap_status)
            self._refresh_status()

        self.question_var = tk.StringVar(value="")
        self.answer_var = tk.StringVar(value="")
        self.history = ScrolledText(
            root, wrap="word", state="disabled", undo=False,
            font=FONT_HINT, padx=8, pady=6, relief="flat",
            bg="#23272c", fg=FG, insertbackground=FG, highlightthickness=0,
        )
        self.history.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))
        self.history.tag_configure("heading", font=FONT_HEAD, spacing1=5, spacing3=2, foreground=FG)
        self.history.tag_configure("model", font=FONT_SMALL, foreground=MUTED)
        self.history.tag_configure("divider", foreground=LINE, spacing1=4)
        self._completed = 0
        self._preview = None
        self.history.mark_set("preview", "1.0")
        self.history.mark_gravity("preview", "left")
        self.clear_button.configure(state="disabled")
        root.bind("<Configure>", self._on_resize)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _button(self, parent, text, command):
        return tk.Button(
            parent, text=text, command=command, font=FONT,
            bg=BTN, fg=FG, activebackground=BTN_ACTIVE, activeforeground=FG,
            relief="flat", bd=0, padx=8, pady=3, highlightthickness=0,
        )

    def _on_resize(self, event) -> None:
        if event.widget is not self.root:
            return
        if event.width < 200 or event.height < 150:
            return
        self.status_label.configure(wraplength=max(200, event.width - 2 * PAD))
        if not self.models_expanded:
            self._compact_size = f"{event.width}x{event.height}"

    def _wrap_status(self, event):
        for line in self.lines:
            line.configure(wraplength=max(200, event.width - 18))

    def _refresh_status(self):
        if not self.models:
            return
        rows = self.models.rows()
        if rows != self.last_rows:
            for line, (text, low) in zip(self.lines, rows):
                line.configure(text=("⚠ Мало · " if low else "") + text,
                               fg="#f0b429" if low else FG)
            self.last_rows = rows

    def toggle_models(self) -> None:
        if not self.models_panel:
            return
        if self.models_expanded:
            self.models_panel.pack_forget()
            self.models_expanded = False
            self.root.geometry(self._compact_size if self._compact_size else COMPACT)
            return
        current = self.root.geometry().split("+")[0]
        width, height = (int(part) for part in current.split("x"))
        if width >= 200 and height >= 150:
            self._compact_size = current
        elif "x" not in self._compact_size:
            self._compact_size = COMPACT
        self.models_panel.pack(fill="x", padx=PAD, pady=(0, 4), before=self.history)
        self.models_expanded = True
        self.root.update_idletasks()
        width = int(self._compact_size.split("x")[0])
        height = int(self._compact_size.split("x")[1])
        extra = max(self.models_panel.winfo_reqheight(), 120)
        self.root.geometry(f"{width}x{height + extra}")

    def open_settings(self) -> None:
        from settings import SettingsDialog
        dialog = self.settings_dialog
        if dialog is not None and dialog.win.winfo_exists():
            dialog.win.lift()
            return
        self.settings_dialog = SettingsDialog(self.root)

    def _indicator_state(self):
        status = str(self.session.status or "")
        lowered = status.lower()
        failed = (
            lowered.startswith("ошибка")
            or "квота" in lowered
            or lowered in {"ошибка", "ошибка stt"}
        )
        if failed:
            return "red", status or "ошибка"
        if not self.session._running:
            return "red", "остановлен"
        capturing = bool(getattr(self.session.capture, "is_capturing", lambda: False)())
        if not capturing:
            return "red", "не слушает системный звук"
        answering = status == "отвечает" or self.session._active_request is not None
        if answering:
            return "green", "подсказка"
        return "yellow", "слушает"

    def _refresh_indicator(self) -> None:
        color, caption = self._indicator_state()
        fills = {"red": "#c0392b", "yellow": "#d4a017", "green": "#1e8449"}
        self.indicator_color = color
        self.indicator_var.set(caption)
        self.indicator.itemconfigure(self._lamp, fill=fills[color])

    def on_start(self) -> None:
        self.session.start()
        self.refresh()

    def on_stop(self) -> None:
        self.session.stop()
        self.refresh()

    def clear_history(self):
        self.session.clear_history()
        self.history.configure(state="normal")
        self.history.delete("1.0", "end")
        self.history.configure(state="disabled")
        self._completed = 0
        self._preview = None
        self.clear_button.configure(state="disabled")
        self.refresh()

    def _append_pair(self, question, answer, model=None):
        if self.history.compare("end-1c", ">", "1.0"):
            self.history.insert("end", "─" * 24 + "\n", "divider")
        self.history.insert("end", "Вопрос\n", "heading")
        self.history.insert("end", question.strip() + "\n", ())
        self.history.insert("end", "Ответ", "heading")
        if model:
            self.history.insert("end", " · " + model, "model")
        self.history.insert("end", "\n" + answer.strip() + "\n", ())

    def _update_history(self, pairs, preview):
        if not pairs and preview == self._preview:
            return
        self.history.configure(state="normal")
        # Replace only the streaming tail, never rebuild earlier answers on each tick.
        # Deleting through Tk's mandatory final newline can consume the previous line break.
        self.history.delete("preview", "end-1c")
        for pair in pairs:
            self._append_pair(*pair)
        self._completed += len(pairs)
        self.history.mark_set("preview", "end-1c")
        if preview:
            self._append_pair(*preview)
        self._preview = preview
        self.history.configure(state="disabled")
        self.history.see("end")
        self.clear_button.configure(state="normal" if self._completed else "disabled")

    def refresh(self) -> None:
        self._refresh_status()
        self._refresh_indicator()
        running = self.session._running
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")
        self.status_var.set(f"Статус: {self.session.status}")
        pairs, question, answer, qid, finished, ended, pending = self.session.display_snapshot(self._completed)
        self.question_var.set(question)
        self.answer_var.set(answer)
        # The standalone measurement helper also supplies text directly, without a request ID.
        preview = pending or (not self._completed and not pairs and bool(question or answer))
        self._update_history(pairs, (question, answer) if preview else None)
        if qid is None:
            self._shown_first = self._shown_full = None
        elif answer.strip():
            delay = (time.perf_counter()-ended)*1000 if ended is not None else None
            if self._shown_first != qid:
                self._shown_first = qid
                event("ui_first", qid, from_end_ms=delay)
            if finished is not None and self._shown_full != qid:
                self._shown_full = qid
                event("ui_full", qid, from_end_ms=delay)
                self.session.ui_delivered.set()
        timing = getattr(self.session, "last_timing", {}) or {}
        if running and timing.get("question_id"):
            stt = timing.get("stt_ms")
            model = timing.get("model_full_ms")
            total = timing.get("total_from_speech_end_ms")
            self.timing_var.set(
                "Задержка {qid}: STT {stt} мс, ответ {model} мс, всего {total} мс".format(
                    qid=timing.get("question_id"),
                    stt="—" if stt is None else int(round(float(stt))),
                    model="—" if model is None else int(round(float(model))),
                    total="—" if total is None else int(round(float(total))),
                )
            )
        else:
            self.timing_var.set("")

    def on_close(self) -> None:
        if getattr(self.session.capture, "is_capturing", lambda: False)():
            self.session.stop()
        self.root.destroy()
