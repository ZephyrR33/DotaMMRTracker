from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Callable, Protocol

from config import AppConfig
from reader import MMRReading, ReaderError
from storage import MMRChange, Storage


LOGGER = logging.getLogger(__name__)


class Reader(Protocol):
    root_offset: int
    lookup_mode: str

    def read(self) -> MMRReading: ...


class TrackingStatus(str, Enum):
    STARTING = "Запуск"
    TRACKING = "Отслеживание"
    WAITING = "Ожидание Dota 2"
    PAUSED = "Приостановлено"
    ERROR = "Ошибка"
    STOPPED = "Остановлено"


@dataclass(frozen=True, slots=True)
class TrackerState:
    status: TrackingStatus = TrackingStatus.STARTING
    current_mmr: int | None = None
    last_change: MMRChange | None = None
    session_change: int = 0
    pid: int | None = None
    message: str = "Инициализация"
    paused: bool = False


class MMRTracker:
    def __init__(self, reader: Reader, storage: Storage, config: AppConfig) -> None:
        self.reader = reader
        self.storage = storage
        self.config = config
        self.account_id = config.account_id
        self._state = TrackerState(
            current_mmr=storage.get_last_mmr(config.account_id),
            last_change=storage.latest_change(config.account_id),
        )
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._candidate_mmr: int | None = None
        self._candidate_count = 0
        self._last_seen_pid: int | None = None
        self._state_callbacks: list[Callable[[TrackerState], None]] = []
        self._change_callbacks: list[Callable[[MMRChange], None]] = []

    def add_state_callback(self, callback: Callable[[TrackerState], None]) -> None:
        self._state_callbacks.append(callback)

    def add_change_callback(self, callback: Callable[[MMRChange], None]) -> None:
        self._change_callbacks.append(callback)

    def snapshot(self) -> TrackerState:
        with self._lock:
            return replace(self._state)

    def _publish_state(self) -> None:
        state = self.snapshot()
        for callback in tuple(self._state_callbacks):
            try:
                callback(state)
            except Exception:
                LOGGER.exception("State callback failed")

    def _publish_change(self, change: MMRChange) -> None:
        for callback in tuple(self._change_callbacks):
            try:
                callback(change)
            except Exception:
                LOGGER.exception("Change callback failed")

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="mmr-tracker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            self._state = replace(
                self._state, status=TrackingStatus.STOPPED, message="Остановлено"
            )
        self._publish_state()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._state = replace(
                self._state,
                paused=paused,
                status=TrackingStatus.PAUSED if paused else TrackingStatus.STARTING,
                message="Отслеживание приостановлено" if paused else "Возобновление отслеживания",
            )
            if paused:
                self._reset_candidate()
        self._publish_state()
        self._wake.set()

    def toggle_pause(self) -> None:
        self.set_paused(not self.snapshot().paused)

    def refresh(self) -> None:
        self._wake.set()

    def update_config(self, config: AppConfig) -> None:
        config.validate()
        with self._lock:
            self.config = config
            account_changed = self.account_id != config.account_id
            self.account_id = config.account_id
            self.reader.root_offset = config.root_offset
            self.reader.lookup_mode = config.lookup_mode
            self._reset_candidate()
            if account_changed:
                self._state = replace(
                    self._state,
                    current_mmr=self.storage.get_last_mmr(config.account_id),
                    last_change=self.storage.latest_change(config.account_id),
                    session_change=0,
                    message="Steam-аккаунт изменён",
                )
        self.refresh()

    def _reset_candidate(self) -> None:
        self._candidate_mmr = None
        self._candidate_count = 0

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll_once()
            with self._lock:
                interval = self.config.poll_interval_seconds
            self._wake.wait(interval)
            self._wake.clear()

    def poll_once(self) -> None:
        with self._lock:
            if self._state.paused:
                return
        try:
            reading = self.reader.read()
            self._process_reading(reading)
        except ReaderError as exc:
            message = str(exc)
            waiting = "не запущен" in message or "не загружен" in message
            with self._lock:
                self._reset_candidate()
                self._last_seen_pid = None
                self._state = replace(
                    self._state,
                    status=TrackingStatus.WAITING if waiting else TrackingStatus.ERROR,
                    pid=None,
                    message=message,
                )
            LOGGER.info("Reader unavailable: %s", message)
            self._publish_state()
        except Exception:
            LOGGER.exception("Unexpected tracker error")
            with self._lock:
                self._reset_candidate()
                self._state = replace(
                    self._state,
                    status=TrackingStatus.ERROR,
                    pid=None,
                    message="Непредвиденная ошибка чтения; подробности записаны в журнал.",
                )
            self._publish_state()

    def _process_reading(self, reading: MMRReading) -> None:
        change: MMRChange | None = None
        with self._lock:
            if not self.config.min_mmr <= reading.mmr <= self.config.max_mmr:
                self._reset_candidate()
                self._state = replace(
                    self._state,
                    status=TrackingStatus.ERROR,
                    pid=reading.pid,
                    message=(
                        f"Подозрительное значение MMR {reading.mmr}; "
                        "история не изменена. Проверьте смещение."
                    ),
                )
                self._publish_state()
                return

            if self._last_seen_pid != reading.pid:
                self._reset_candidate()
                self._last_seen_pid = reading.pid

            current = self._state.current_mmr
            if current is None:
                self.storage.set_last_mmr(reading.mmr, self.account_id)
                self._state = replace(
                    self._state,
                    status=TrackingStatus.TRACKING,
                    current_mmr=reading.mmr,
                    pid=reading.pid,
                    message="Базовое значение MMR сохранено",
                )
            elif reading.mmr == current:
                self._reset_candidate()
                self._state = replace(
                    self._state,
                    status=TrackingStatus.TRACKING,
                    pid=reading.pid,
                    message="MMR отслеживается",
                )
            else:
                if abs(reading.mmr - current) > self.config.max_delta_per_event:
                    self._reset_candidate()
                    self._state = replace(
                        self._state,
                        status=TrackingStatus.ERROR,
                        pid=reading.pid,
                        message=(
                            f"Подозрительный скачок MMR {current} → {reading.mmr}; "
                            "история не изменена. Проверьте смещение."
                        ),
                    )
                    self._publish_state()
                    return
                if self._candidate_mmr == reading.mmr:
                    self._candidate_count += 1
                else:
                    self._candidate_mmr = reading.mmr
                    self._candidate_count = 1

                if self._candidate_count >= self.config.confirmation_reads:
                    change = self.storage.commit_change(
                        current, reading.mmr, account_id=self.account_id
                    )
                    self._state = replace(
                        self._state,
                        status=TrackingStatus.TRACKING,
                        current_mmr=reading.mmr,
                        last_change=change,
                        session_change=self._state.session_change + change.delta,
                        pid=reading.pid,
                        message="Изменение MMR подтверждено",
                    )
                    self._reset_candidate()
                else:
                    self._state = replace(
                        self._state,
                        status=TrackingStatus.TRACKING,
                        pid=reading.pid,
                        message=(
                            f"Проверка нового значения {reading.mmr} "
                            f"({self._candidate_count}/{self.config.confirmation_reads})"
                        ),
                    )
        self._publish_state()
        if change is not None:
            LOGGER.info("Confirmed MMR change: delta=%+d", change.delta)
            self._publish_change(change)
