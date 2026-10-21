from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from datetime import date, datetime
from tkinter import messagebox, ttk
from typing import Callable

from config import AppConfig
from storage import Storage
from tracker import MMRTracker


def format_delta(value: int) -> str:
    return f"{value:+d}"


class DesktopUI:
    def __init__(
        self,
        root: tk.Tk,
        storage: Storage,
        tracker: MMRTracker,
        config: AppConfig,
        save_config: Callable[[AppConfig], None],
    ) -> None:
        self.root = root
        self.storage = storage
        self.tracker = tracker
        self.config = config
        self.save_config = save_config
        self.history_window: tk.Toplevel | None = None
        self.settings_window: tk.Toplevel | None = None
        self.history_tree: ttk.Treeview | None = None
        self.summary_var = tk.StringVar(value="")

    def post(self, callback: Callable[[], None]) -> None:
        self.root.after(0, callback)

    def open_history(self) -> None:
        if self.history_window and self.history_window.winfo_exists():
            self.history_window.deiconify()
            self.history_window.lift()
            self.refresh_history()
            return

        window = tk.Toplevel(self.root)
        self.history_window = window
        window.title("Dota 2 MMR Tracker — История")
        window.geometry("690x430")
        window.minsize(560, 300)
        window.protocol("WM_DELETE_WINDOW", window.withdraw)

        summary = ttk.Label(window, textvariable=self.summary_var, padding=(10, 8))
        summary.pack(fill=tk.X)
        columns = ("time", "old", "new", "delta")
        tree = ttk.Treeview(window, columns=columns, show="headings")
        self.history_tree = tree
        tree.heading("time", text="Дата и время")
        tree.heading("old", text="Было")
        tree.heading("new", text="Стало")
        tree.heading("delta", text="Изменение")
        tree.column("time", width=210, anchor=tk.W)
        tree.column("old", width=110, anchor=tk.CENTER)
        tree.column("new", width=110, anchor=tk.CENTER)
        tree.column("delta", width=110, anchor=tk.CENTER)
        tree.tag_configure("positive", foreground="#16823b")
        tree.tag_configure("negative", foreground="#c62828")
        tree.tag_configure("neutral", foreground="#555555")
        scrollbar = ttk.Scrollbar(window, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(fill=tk.BOTH, expand=True, padx=(10, 0), pady=(0, 10))
        ttk.Button(window, text="Обновить", command=self.refresh_history).pack(
            side=tk.BOTTOM, pady=(0, 8)
        )
        self.refresh_history()

    def refresh_history(self) -> None:
        if not self.history_tree or not self.history_tree.winfo_exists():
            return
        tree = self.history_tree
        for item in tree.get_children():
            tree.delete(item)
        for change in self.storage.list_changes():
            try:
                shown = datetime.fromisoformat(change.timestamp).astimezone().strftime("%d.%m.%Y %H:%M:%S")
            except ValueError:
                shown = change.timestamp
            tag = "positive" if change.delta > 0 else "negative" if change.delta < 0 else "neutral"
            tree.insert(
                "",
                tk.END,
                values=(shown, change.old_mmr, change.new_mmr, format_delta(change.delta)),
                tags=(tag,),
            )
        session = self.tracker.snapshot().session_change
        daily = self.storage.daily_total(date.today())
        self.summary_var.set(
            f"За сессию: {format_delta(session)}     За сегодня: {format_delta(daily)}"
        )

    def open_settings(self) -> None:
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.deiconify()
            self.settings_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.settings_window = window
        window.title("Dota 2 MMR Tracker — Настройки")
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", window.withdraw)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)

        interval = tk.StringVar(value=str(self.config.poll_interval_seconds))
        offset = tk.StringVar(value=f"0x{self.config.root_offset:X}")
        minimum = tk.StringVar(value=str(self.config.min_mmr))
        maximum = tk.StringVar(value=str(self.config.max_mmr))
        confirmations = tk.StringVar(value=str(self.config.confirmation_reads))
        max_delta = tk.StringVar(value=str(self.config.max_delta_per_event))
        notifications = tk.BooleanVar(value=self.config.notifications_enabled)
        fields = [
            ("Интервал опроса, сек.", interval),
            ("Смещение root от client.dll", offset),
            ("Минимальный MMR", minimum),
            ("Максимальный MMR", maximum),
            ("Максимальный скачок MMR", max_delta),
            ("Чтений для подтверждения", confirmations),
        ]
        for row, (label, variable) in enumerate(fields):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
            ttk.Entry(frame, textvariable=variable, width=24).grid(row=row, column=1, padx=(12, 0), pady=4)
        ttk.Checkbutton(frame, text="Показывать уведомления", variable=notifications).grid(
            row=len(fields), column=0, columnspan=2, sticky=tk.W, pady=8
        )

        def save() -> None:
            try:
                updated = replace(
                    self.config,
                    poll_interval_seconds=float(interval.get().replace(",", ".")),
                    root_offset=int(offset.get(), 0),
                    min_mmr=int(minimum.get()),
                    max_mmr=int(maximum.get()),
                    max_delta_per_event=int(max_delta.get()),
                    confirmation_reads=int(confirmations.get()),
                    notifications_enabled=notifications.get(),
                )
                updated.validate()
                self.save_config(updated)
                self.config = updated
                window.withdraw()
            except (ValueError, OSError) as exc:
                messagebox.showerror("Некорректные настройки", str(exc), parent=window)

        ttk.Button(frame, text="Сохранить", command=save).grid(
            row=len(fields) + 1, column=0, columnspan=2, pady=(8, 0)
        )
