from __future__ import annotations

import logging
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QSystemTrayIcon

from config import AppConfig, ConfigManager, app_data_dir
from gsi import GSIServer, CurrentHero, install_gsi_config
from hero_assets import AvatarImageCache, HeroCatalog, HeroImageCache
from opendota_service import OpenDotaService, SyncResult
from player_reader import DotaPlayerReader, PlayerSnapshot
from player_profiles import PlayerDataRepository
from qt_ui import APP_STYLE, MainWindow, app_icon
from reader import DotaMemoryReader, ReaderError, platform_is_supported
from steam_accounts import SteamAccount, discover_steam_accounts
from storage import MMRChange, Storage
from sync_engine import reconcile_mmr_changes
from tracker import MMRTracker, TrackerState


LOGGER = logging.getLogger(__name__)


def configure_logging() -> None:
    directory = app_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / "tracker.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def set_windows_startup(enabled: bool) -> None:
    if os.name != "nt":
        return
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                command = f'"{sys.executable}"'
            else:
                pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                command = f'"{pythonw}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, "DotaMMRTracker", 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, "DotaMMRTracker")
            except FileNotFoundError:
                pass


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    finished = Signal()


class SyncWorker(QRunnable):
    def __init__(self, account_id: int) -> None:
        super().__init__()
        self.account_id = account_id
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            result = OpenDotaService().sync(self.account_id, 20)
            self.signals.result.emit(result)
        except Exception as exc:
            LOGGER.exception("OpenDota synchronization failed")
            self.signals.error.emit(str(exc) or "Неизвестная ошибка OpenDota")
        finally:
            self.signals.finished.emit()


class PlayerReadWorker(QRunnable):
    def __init__(self, reader: DotaPlayerReader) -> None:
        super().__init__()
        self.reader = reader
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            self.signals.result.emit(self.reader.read())
        except ReaderError as exc:
            LOGGER.debug("PlayerResource read unavailable: %s", exc)
            self.signals.error.emit(str(exc))
        except Exception:
            LOGGER.exception("Unexpected PlayerResource read failure")
            self.signals.error.emit("Не удалось прочитать PlayerResource.")
        finally:
            self.signals.finished.emit()


class PlayerDataWorker(QRunnable):
    def __init__(self, storage: Storage, account_ids: tuple[int, ...]) -> None:
        super().__init__()
        self.storage = storage
        self.account_ids = account_ids
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            self.signals.result.emit(PlayerDataRepository(self.storage).get_many(self.account_ids))
        except Exception as exc:
            LOGGER.exception("OpenDota player profile synchronization failed")
            self.signals.error.emit(str(exc) or "Не удалось загрузить профили игроков")
        finally:
            self.signals.finished.emit()


class RefreshWorker(QRunnable):
    def __init__(self, account_id: int) -> None:
        super().__init__()
        self.account_id = account_id
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            OpenDotaService().refresh_player(self.account_id)
            self.signals.result.emit(self.account_id)
        except Exception as exc:
            LOGGER.exception("OpenDota manual refresh failed")
            self.signals.error.emit(str(exc) or "Не удалось запросить refresh OpenDota")
        finally:
            self.signals.finished.emit()


class ApplicationController(QObject):
    tracker_state = Signal(object)
    tracker_change = Signal(object)
    gsi_update = Signal(object)

    def __init__(
        self,
        app: QApplication,
        manager: ConfigManager,
        config: AppConfig,
        storage: Storage,
        tracker: MMRTracker,
        player_reader: DotaPlayerReader,
        accounts: list[SteamAccount],
    ) -> None:
        super().__init__()
        self.app = app
        self.manager = manager
        self.config = config
        self.storage = storage
        self.tracker = tracker
        self.player_reader = player_reader
        self.accounts = accounts
        self.thread_pool = QThreadPool.globalInstance()
        self.sync_running = False
        self.player_read_running = False
        self.profile_running = False
        self.refresh_running = False
        self.shutting_down = False
        self._profile_signature: tuple[int, ...] = ()
        self._mmr_retry_delays = (10, 30, 90, 240, 600)
        self._mmr_retry_index = 0
        self._mmr_retry_generation = 0
        self._last_tracker_view: tuple[int | None, int, int | None] | None = None
        self.catalog = HeroCatalog(app_data_dir() / "cache")
        self.images = HeroImageCache(app_data_dir() / "cache", self.catalog, self)
        self.avatars = AvatarImageCache(app_data_dir() / "cache", self)
        self.window = MainWindow(
            storage, config, accounts, self.catalog, self.images, self.avatars
        )
        self.window.refresh_requested.connect(self.sync_now)
        self.window.force_refresh_requested.connect(self.force_refresh_history)
        self.window.config_saved.connect(self.save_config)
        self.window.exit_requested.connect(self.shutdown)
        self.tracker_state.connect(self._on_tracker_state)
        self.tracker_change.connect(self._on_tracker_change)
        self.gsi_update.connect(self._on_gsi_update)
        tracker.add_state_callback(self.tracker_state.emit)
        tracker.add_change_callback(self.tracker_change.emit)
        self.tray = self._create_tray()
        token = self.storage.get_state("gsi_token")
        self.gsi = GSIServer(self.gsi_update.emit, token)
        if token is None:
            self.storage.set_state("gsi_token", self.gsi.token)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync_now)
        self._reset_timer()
        self.player_timer = QTimer(self)
        self.player_timer.timeout.connect(self.poll_players)
        self._reset_player_timer()

    def _create_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("DotaMMRTracker 2.0")
        menu = QMenu()
        self.tray_status = QAction("MMR: —", menu)
        self.tray_status.setEnabled(False)
        menu.addAction(self.tray_status)
        open_action = menu.addAction("Открыть DotaMMRTracker")
        open_action.triggered.connect(self.show_window)
        refresh_action = menu.addAction("Обновить матчи")
        refresh_action.triggered.connect(self.sync_now)
        menu.addSeparator()
        exit_action = menu.addAction("Выход")
        exit_action.triggered.connect(self.shutdown)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.show_window()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None
        )
        return tray

    def start(self) -> None:
        self.tray.show()
        self.window.show()
        try:
            config_path = install_gsi_config(self.gsi.token)
            self.gsi.start()
            self.window.players.pick_status.setText(
                "GSI настроен · добавьте -gamestateintegration в параметры запуска Dota 2 "
                "и перезапустите игру; до подтверждения показывается «Пик неизвестен»"
            )
            self.storage.add_sync_log(
                self.config.account_id, "gsi_ready", f"GSI config: {config_path}"
            )
        except OSError as exc:
            LOGGER.warning("GSI setup unavailable: %s", exc)
            self.window.players.pick_status.setText(f"GSI недоступен: {exc}")
        self.tracker.start()
        QTimer.singleShot(250, self.sync_now)
        QTimer.singleShot(500, self.poll_players)

    def show_window(self) -> None:
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def _reset_timer(self) -> None:
        self.timer.start(self.config.match_sync_interval_minutes * 60_000)

    def _reset_player_timer(self) -> None:
        self.player_timer.start(max(2_000, round(self.config.poll_interval_seconds * 1_000)))

    @Slot()
    def poll_players(self) -> None:
        if self.player_read_running or self.shutting_down:
            return
        self.player_read_running = True
        worker = PlayerReadWorker(self.player_reader)
        worker.signals.result.connect(self._players_succeeded)
        worker.signals.error.connect(self._players_failed)
        worker.signals.finished.connect(self._players_finished)
        self.thread_pool.start(worker)

    @Slot(object)
    def _players_succeeded(self, snapshot: PlayerSnapshot) -> None:
        self.window.set_player_snapshot(snapshot)
        signature = tuple(sorted(player.account_id for player in snapshot.players))
        cached = PlayerDataRepository(self.storage).cached_many(signature)
        if cached:
            self.window.set_player_public_data(cached)
        if signature and signature != self._profile_signature and not self.profile_running:
            self._profile_signature = signature
            self.profile_running = True
            worker = PlayerDataWorker(self.storage, signature)
            worker.signals.result.connect(self._profiles_succeeded)
            worker.signals.error.connect(self._profiles_failed)
            worker.signals.finished.connect(self._profiles_finished)
            self.thread_pool.start(worker)

    @Slot(str)
    def _players_failed(self, message: str) -> None:
        self.window.set_players_unavailable(message)

    @Slot()
    def _players_finished(self) -> None:
        self.player_read_running = False

    @Slot(object)
    def _profiles_succeeded(self, data: dict) -> None:
        self.window.set_player_public_data(data)

    @Slot(str)
    def _profiles_failed(self, message: str) -> None:
        self.storage.add_sync_log(self.config.account_id, "profiles_error", message, "WARNING")

    @Slot()
    def _profiles_finished(self) -> None:
        self.profile_running = False

    @Slot()
    def sync_now(self) -> None:
        if self.sync_running:
            return
        if self.config.account_id is None:
            self.window.set_sync_status("Account ID не выбран")
            return
        self.sync_running = True
        self.window.dashboard.refresh_button.setEnabled(False)
        self.window.set_sync_status("Синхронизация…")
        worker = SyncWorker(self.config.account_id)
        worker.signals.result.connect(self._sync_succeeded)
        worker.signals.error.connect(self._sync_failed)
        worker.signals.finished.connect(self._sync_finished)
        self.thread_pool.start(worker)

    @Slot()
    def force_refresh_history(self) -> None:
        account_id = self.config.account_id
        if account_id is None or self.refresh_running:
            return
        last = self.storage.get_state(f"last_manual_refresh:{account_id}")
        if last:
            try:
                elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(last).astimezone(timezone.utc)
            except ValueError:
                elapsed = timedelta.max
            if elapsed < timedelta(minutes=15):
                remaining = max(1, round((timedelta(minutes=15) - elapsed).total_seconds() / 60))
                self.window.set_sync_status(
                    f"Refresh OpenDota уже запрашивался; повтор возможен через {remaining} мин"
                )
                return
        self.refresh_running = True
        self.window.matches.force_refresh.setEnabled(False)
        self.window.set_sync_status("Запрашиваем обновление истории OpenDota…")
        worker = RefreshWorker(account_id)
        worker.signals.result.connect(self._refresh_requested_ok)
        worker.signals.error.connect(self._sync_failed)
        worker.signals.finished.connect(self._refresh_finished)
        self.thread_pool.start(worker)

    @Slot(object)
    def _refresh_requested_ok(self, account_id: int) -> None:
        if account_id != self.config.account_id:
            return
        stamp = datetime.now(timezone.utc).isoformat()
        self.storage.set_state(f"last_manual_refresh:{account_id}", stamp)
        self.storage.add_sync_log(account_id, "manual_refresh", "POST /players/{id}/refresh принят")
        self.window.set_sync_status("OpenDota приняла refresh; повторная проверка через 15 секунд")
        QTimer.singleShot(15_000, self.sync_now)

    @Slot()
    def _refresh_finished(self) -> None:
        self.refresh_running = False
        self.window.matches.force_refresh.setEnabled(True)

    @Slot(object)
    def _sync_succeeded(self, result: SyncResult) -> None:
        if result.account_id != self.config.account_id:
            return
        existing = {row.match_id for row in self.storage.list_matches(result.account_id, 100)}
        had_history = bool(existing)
        self.storage.upsert_matches(result.matches)
        self.catalog.update(result.heroes)
        stamp = datetime.now().astimezone().strftime("%d.%m.%Y %H:%M")
        self.storage.set_state(f"last_sync:{result.account_id}", datetime.now().astimezone().isoformat())
        self.storage.set_state(f"last_check:{result.account_id}", datetime.now().astimezone().isoformat())
        source_note = " · endpoint-ы различались" if result.sources_differed else ""
        outcomes = reconcile_mmr_changes(self.storage, result.account_id)
        linked = sum(row.status == "linked" for row in outcomes)
        pending = sum(row.status == "pending" for row in outcomes)
        status = f"Матчей: {len(result.matches)}{source_note}"
        if linked:
            status += f" · привязано MMR: {linked}"
        elif pending:
            status += " · ожидается новый матч"
        self.window.set_sync_status(status, stamp)
        self.storage.add_sync_log(
            result.account_id,
            "sync_ok",
            f"recentMatches={result.recent_count}, matches={result.history_count}, linked={linked}, pending={pending}",
        )
        state = self.tracker.snapshot()
        self.window.refresh(state.current_mmr, state.session_change)
        if had_history and self.config.notifications_enabled:
            new_matches = [row for row in result.matches if row.match_id not in existing]
            if new_matches:
                latest = new_matches[0]
                hero = self.catalog.get(latest.hero_id).localized_name
                result_text = "Победа" if latest.won else "Поражение" if latest.won is False else "Новый матч"
                stats = f"{latest.kills or 0}/{latest.deaths or 0}/{latest.assists or 0}"
                self.tray.showMessage(
                    f"{result_text} · {hero}", f"K/D/A {stats} · Match ID {latest.match_id}",
                    QSystemTrayIcon.MessageIcon.Information, 7000,
                )
        if pending:
            self._schedule_mmr_retry()
        else:
            self._mmr_retry_generation += 1

    @Slot(str)
    def _sync_failed(self, message: str) -> None:
        friendly = message
        lowered = message.casefold()
        if "http 429" in lowered:
            friendly = "Лимит OpenDota исчерпан — повторим позже"
        elif "connect" in lowered or "соедин" in lowered:
            friendly = "Нет связи с OpenDota — показан кеш"
        elif "http 404" in lowered:
            friendly = "Профиль недоступен или закрыт"
        stamp = datetime.now().astimezone().strftime("%d.%m.%Y %H:%M")
        if self.config.account_id is not None:
            self.storage.set_state(
                f"last_check:{self.config.account_id}", datetime.now().astimezone().isoformat()
            )
        self.window.set_sync_status(friendly, stamp)
        self.storage.add_sync_log(self.config.account_id, "sync_error", friendly, "ERROR")
        if self.config.account_id is not None and self.storage.pending_mmr_links(self.config.account_id):
            self._schedule_mmr_retry()

    @Slot()
    def _sync_finished(self) -> None:
        self.sync_running = False
        self.window.dashboard.refresh_button.setEnabled(True)

    @Slot(object)
    def _on_tracker_state(self, state: TrackerState) -> None:
        value = "—" if state.current_mmr is None else str(state.current_mmr)
        self.tray_status.setText(f"MMR: {value} · {state.message}")
        self.tray.setToolTip(f"DotaMMRTracker · MMR {value}")
        self.window.set_tracker_status(state.message)
        view = (
            state.current_mmr,
            state.session_change,
            state.last_change.id if state.last_change else None,
        )
        if view != self._last_tracker_view:
            self._last_tracker_view = view
            self.window.refresh(state.current_mmr, state.session_change)

    @Slot(object)
    def _on_tracker_change(self, change: MMRChange) -> None:
        self.storage.add_sync_log(
            change.account_id, "mmr_change", f"MMR {change.old_mmr} → {change.new_mmr} ({change.delta:+d})"
        )
        self._mmr_retry_generation += 1
        self._mmr_retry_index = 0
        self.window.refresh(change.new_mmr, self.tracker.snapshot().session_change)
        self._schedule_mmr_retry()
        if self.config.notifications_enabled:
            self.tray.showMessage(
                f"MMR {change.delta:+d}", f"{change.old_mmr} → {change.new_mmr}",
                QSystemTrayIcon.MessageIcon.Information, 6000,
            )

    def _schedule_mmr_retry(self) -> None:
        account_id = self.config.account_id
        if account_id is None or not self.storage.pending_mmr_links(account_id):
            return
        if self._mmr_retry_index >= len(self._mmr_retry_delays):
            self.window.set_sync_status(
                "OpenDota ещё не знает о матче; автоматические попытки завершены, доступно ручное обновление"
            )
            return
        delay = self._mmr_retry_delays[self._mmr_retry_index]
        self._mmr_retry_index += 1
        generation = self._mmr_retry_generation
        self.window.set_sync_status(f"Ожидается новый матч · следующая проверка через {delay} сек")
        QTimer.singleShot(delay * 1000, lambda: self._run_mmr_retry(generation))

    def _run_mmr_retry(self, generation: int) -> None:
        if generation != self._mmr_retry_generation or self.shutting_down:
            return
        if self.sync_running:
            self._schedule_mmr_retry()
            return
        self.sync_now()

    @Slot(object)
    def _on_gsi_update(self, heroes: dict[int, CurrentHero]) -> None:
        confirmed = sum(row.state == "confirmed" for row in heroes.values())
        status = (
            f"GSI: подтверждено пиков с точной связью player → hero: {confirmed}; "
            "непереданные и скрытые пики не угадываются"
        )
        self.window.set_current_heroes(heroes, status)

    @Slot(object)
    def save_config(self, updated: AppConfig) -> None:
        account_changed = updated.account_id != self.config.account_id
        try:
            set_windows_startup(updated.launch_with_windows)
            self.manager.save(updated)
        except OSError as exc:
            self.window.set_sync_status(f"Не удалось сохранить настройки: {exc}")
            return
        self.config = updated
        if updated.account_id is not None:
            self.storage.bind_legacy_mmr_history(updated.account_id)
        self.tracker.update_config(updated)
        self.window.apply_config(updated)
        self._reset_timer()
        self._reset_player_timer()
        self.window.set_sync_status("Настройки сохранены")
        if account_changed:
            self.sync_now()

    @Slot()
    def shutdown(self) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True
        self.timer.stop()
        self.player_timer.stop()
        self.tracker.stop()
        self.gsi.stop()
        self.thread_pool.waitForDone(10_000)
        self.tray.hide()
        self.storage.close()
        self.app.quit()


def _select_initial_account(config: AppConfig, accounts: list[SteamAccount]) -> AppConfig:
    if config.account_id is not None or not config.auto_detect_steam or not accounts:
        return config
    # Never guess when several people have logged into Steam on this PC.  The
    # GUI asks once and persists the explicit choice below.
    if len(accounts) != 1:
        return config
    selected = accounts[0]
    return _config_with_account(config, selected)


def _config_with_account(config: AppConfig, selected: SteamAccount) -> AppConfig:
    return replace(
        config,
        account_id=selected.account_id,
        steam_id64=selected.steam_id64,
        account_name=selected.display_name,
    )


def run() -> int:
    configure_logging()
    if not platform_is_supported():
        LOGGER.error("Unsupported platform: Windows x64 is required")
        return 1
    app = QApplication(sys.argv)
    app.setApplicationName("DotaMMRTracker")
    app.setApplicationDisplayName("DotaMMRTracker 2.0")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_STYLE)
    manager = ConfigManager()
    config = manager.load()
    try:
        accounts = discover_steam_accounts()
    except Exception:
        LOGGER.exception("Steam account discovery failed")
        accounts = []
    selected = _select_initial_account(config, accounts)
    if (
        selected.account_id is None
        and selected.auto_detect_steam
        and len(accounts) > 1
    ):
        labels = [
            f"{account.display_name} · Account ID {account.account_id}"
            for account in accounts
        ]
        label, accepted = QInputDialog.getItem(
            None,
            "Выбор Steam-аккаунта",
            "Найдено несколько локальных Steam-аккаунтов:",
            labels,
            0,
            False,
        )
        if accepted:
            selected = _config_with_account(config, accounts[labels.index(label)])
    if selected != config:
        manager.save(selected)
    config = selected
    storage = Storage(app_data_dir() / "history.sqlite3")
    if config.account_id is not None:
        storage.bind_legacy_mmr_history(config.account_id)
    reader = DotaMemoryReader(config.root_offset, config.lookup_mode)
    tracker = MMRTracker(reader, storage, config)
    player_reader = DotaPlayerReader()
    controller = ApplicationController(
        app, manager, config, storage, tracker, player_reader, accounts
    )
    app.aboutToQuit.connect(lambda: controller.shutdown() if not controller.shutting_down else None)
    controller.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
