from collections import deque

from config import AppConfig
from reader import GameNotRunningError, MMRDiagnosticMismatchError, MMRReading
from storage import Storage
from tracker import MMRTracker, TrackingStatus


class FakeReader:
    def __init__(self, values):
        self.values = deque(values)
        self.root_offset = 0
        self.lookup_mode = "tree_key_6"

    def read(self):
        value = self.values.popleft()
        if isinstance(value, Exception):
            raise value
        pid, mmr = value
        return MMRReading(pid, mmr)


def config(confirmations=2):
    return AppConfig(confirmation_reads=confirmations)


def test_initial_read_is_baseline_and_duplicates_are_ignored(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    tracker = MMRTracker(FakeReader([(10, 1907), (10, 1907), (10, 1907)]), storage, config())

    tracker.poll_once()
    tracker.poll_once()
    tracker.poll_once()

    assert tracker.snapshot().current_mmr == 1907
    assert tracker.snapshot().session_change == 0
    assert storage.count() == 0
    storage.close()


def test_change_requires_confirmation_and_is_deduplicated(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    tracker = MMRTracker(
        FakeReader([(10, 1907), (10, 1932), (10, 1932), (10, 1932)]),
        storage,
        config(),
    )

    for _ in range(4):
        tracker.poll_once()

    assert storage.count() == 1
    assert tracker.snapshot().current_mmr == 1932
    assert tracker.snapshot().session_change == 25
    storage.close()


def test_process_restart_reconnects_without_false_event(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    tracker = MMRTracker(
        FakeReader(
            [
                (10, 1907),
                GameNotRunningError("dota2.exe не запущен."),
                (20, 1907),
                (20, 1907),
            ]
        ),
        storage,
        config(),
    )

    for _ in range(4):
        tracker.poll_once()

    assert tracker.snapshot().status == TrackingStatus.TRACKING
    assert tracker.snapshot().pid == 20
    assert storage.count() == 0
    storage.close()


def test_persisted_baseline_survives_application_restart(tmp_path):
    path = tmp_path / "history.sqlite3"
    first_storage = Storage(path)
    first = MMRTracker(FakeReader([(10, 1907)]), first_storage, config())
    first.poll_once()
    first_storage.close()

    second_storage = Storage(path)
    second = MMRTracker(FakeReader([(20, 1932), (20, 1932)]), second_storage, config())
    second.poll_once()
    assert second_storage.count() == 0
    second.poll_once()

    assert second_storage.count() == 1
    assert second_storage.latest_change().delta == 25
    second_storage.close()


def test_suspicious_value_never_creates_event(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    tracker = MMRTracker(FakeReader([(10, 1907), (10, -500), (10, -500)]), storage, config())
    for _ in range(3):
        tracker.poll_once()
    assert tracker.snapshot().status == TrackingStatus.ERROR
    assert storage.count() == 0
    storage.close()


def test_suspicious_jump_never_creates_event(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    tracker = MMRTracker(FakeReader([(10, 1907), (10, 8000), (10, 8000)]), storage, config())
    for _ in range(3):
        tracker.poll_once()
    assert tracker.snapshot().status == TrackingStatus.ERROR
    assert tracker.snapshot().current_mmr == 1907
    assert storage.count() == 0
    storage.close()


def test_diagnostic_mismatch_is_visible_and_never_changes_history(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    storage.set_last_mmr(1907)
    tracker = MMRTracker(
        FakeReader(
            [
                MMRDiagnosticMismatchError(
                    "Диагностика MMR: поиск по ключу 6 и first_slot расходятся; "
                    "история не изменена."
                )
            ]
        ),
        storage,
        config(),
    )

    tracker.poll_once()

    assert tracker.snapshot().status == TrackingStatus.ERROR
    assert "Диагностика MMR" in tracker.snapshot().message
    assert tracker.snapshot().current_mmr == 1907
    assert storage.count() == 0
    storage.close()
