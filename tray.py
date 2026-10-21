from __future__ import annotations

import logging
from typing import Callable

import pystray
from PIL import Image, ImageDraw

from config import AppConfig
from storage import MMRChange
from tracker import MMRTracker, TrackerState, TrackingStatus


LOGGER = logging.getLogger(__name__)


def create_icon(size: int = 64) -> Image.Image:
    image = Image.new("RGBA", (size, size), (26, 28, 32, 255))
    draw = ImageDraw.Draw(image)
    margin = size // 7
    draw.rounded_rectangle(
        (margin, margin, size - margin, size - margin),
        radius=size // 9,
        fill=(190, 42, 46, 255),
    )
    draw.polygon(
        [
            (size * 0.30, size * 0.25),
            (size * 0.70, size * 0.32),
            (size * 0.62, size * 0.72),
            (size * 0.27, size * 0.61),
        ],
        fill=(245, 235, 220, 255),
    )
    draw.line((size * 0.29, size * 0.27, size * 0.62, size * 0.70), fill=(190, 42, 46), width=max(2, size // 12))
    return image


class TrayController:
    def __init__(
        self,
        tracker: MMRTracker,
        get_config: Callable[[], AppConfig],
        open_history: Callable[[], None],
        open_settings: Callable[[], None],
        request_exit: Callable[[], None],
    ) -> None:
        self.tracker = tracker
        self.get_config = get_config
        self._open_history = open_history
        self._open_settings = open_settings
        self._request_exit = request_exit
        self.icon = pystray.Icon(
            "DotaMMRTracker",
            create_icon(),
            "Dota 2 MMR Tracker",
            menu=pystray.Menu(
                pystray.MenuItem(self._current_label, None, enabled=False),
                pystray.MenuItem(self._last_change_label, None, enabled=False),
                pystray.MenuItem(self._session_label, None, enabled=False),
                pystray.MenuItem(self._status_label, None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Открыть историю", self._on_history, default=True),
                pystray.MenuItem(self._pause_label, self._on_pause),
                pystray.MenuItem("Обновить сейчас", self._on_refresh),
                pystray.MenuItem("Настройки", self._on_settings),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Выход", self._on_exit),
            ),
        )
        tracker.add_state_callback(self.on_state)
        tracker.add_change_callback(self.on_change)
        self._last_error_message: str | None = None

    def _current_label(self, _item=None) -> str:
        state = self.tracker.snapshot()
        value = "—" if state.current_mmr is None else str(state.current_mmr)
        return f"Текущий MMR: {value}"

    def _last_change_label(self, _item=None) -> str:
        change = self.tracker.snapshot().last_change
        value = "—" if change is None else f"{change.delta:+d}"
        return f"Последнее изменение: {value}"

    def _session_label(self, _item=None) -> str:
        return f"За сессию: {self.tracker.snapshot().session_change:+d}"

    def _status_label(self, _item=None) -> str:
        state = self.tracker.snapshot()
        message = state.message.replace("\n", " ")
        if len(message) > 100:
            message = message[:97] + "..."
        return f"Статус: {message}"

    def _pause_label(self, _item=None) -> str:
        return "Возобновить отслеживание" if self.tracker.snapshot().paused else "Приостановить отслеживание"

    def _on_history(self, *_: object) -> None:
        self._open_history()

    def _on_settings(self, *_: object) -> None:
        self._open_settings()

    def _on_pause(self, *_: object) -> None:
        self.tracker.toggle_pause()

    def _on_refresh(self, *_: object) -> None:
        self.tracker.refresh()

    def _on_exit(self, *_: object) -> None:
        self._request_exit()

    def on_state(self, state: TrackerState) -> None:
        mmr = "—" if state.current_mmr is None else str(state.current_mmr)
        self.icon.title = f"Dota 2 MMR Tracker — {mmr} — {state.status.value}"
        try:
            self.icon.update_menu()
        except Exception:
            LOGGER.debug("Tray menu update deferred", exc_info=True)
        if state.status == TrackingStatus.ERROR:
            if state.message != self._last_error_message:
                self._last_error_message = state.message
                try:
                    self.icon.notify(state.message, "Ошибка Dota 2 MMR Tracker")
                except Exception:
                    LOGGER.warning("Unable to show error notification", exc_info=True)
        else:
            self._last_error_message = None

    def on_change(self, change: MMRChange) -> None:
        if not self.get_config().notifications_enabled:
            return
        try:
            self.icon.notify(
                f"MMR: {change.old_mmr} → {change.new_mmr} ({change.delta:+d})",
                "Dota 2 MMR Tracker",
            )
        except Exception:
            LOGGER.warning("Unable to show tray notification", exc_info=True)

    def start(self) -> None:
        self.icon.run_detached()

    def stop(self) -> None:
        self.icon.stop()
