from datetime import datetime, timedelta, timezone

from storage import Storage
from models import MatchRecord


def test_history_and_persistent_baseline(tmp_path):
    path = tmp_path / "history.sqlite3"
    storage = Storage(path)
    storage.set_last_mmr(1907)
    change = storage.add_change(1907, 1932)

    assert change.delta == 25
    assert storage.count() == 1
    assert storage.latest_change().new_mmr == 1932
    storage.close()

    reopened = Storage(path)
    assert reopened.get_last_mmr() == 1907
    assert reopened.list_changes()[0].delta == 25
    reopened.close()


def test_sum_between(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    moment = datetime(2026, 10, 21, 8, tzinfo=timezone.utc)
    storage.add_change(1000, 1025, moment)
    storage.add_change(1025, 1000, moment + timedelta(hours=1))
    storage.add_change(1000, 1050, moment + timedelta(days=2))

    assert storage.sum_between(moment - timedelta(seconds=1), moment + timedelta(days=1)) == 0
    storage.close()


def test_commit_change_updates_history_and_baseline_together(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    storage.set_last_mmr(1907)
    change = storage.commit_change(1907, 1932)
    assert change.delta == 25
    assert storage.get_last_mmr() == 1932
    assert storage.count() == 1
    storage.close()


def _match(account_id=123, match_id=999):
    return MatchRecord(
        account_id, match_id, 1, 100, 1200, 0, True, True,
        1, 2, 3, 400, 500, 7, 22, "{}",
    )


def test_matches_are_deduplicated_per_account(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    storage.upsert_matches([_match(), _match()])
    storage.upsert_matches([_match()])
    assert storage.match_count(123) == 1
    assert storage.match_count(456) == 0
    storage.upsert_matches([_match(456, 999)])
    assert storage.match_count(456) == 1
    storage.close()


def test_existing_database_is_migrated_without_history_loss(tmp_path):
    import sqlite3

    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE mmr_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
            old_mmr INTEGER NOT NULL, new_mmr INTEGER NOT NULL, delta INTEGER NOT NULL
        );
        CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO mmr_history(timestamp, old_mmr, new_mmr, delta)
        VALUES('2026-10-20T10:00:00+00:00', 1000, 1025, 25);
        INSERT INTO app_state(key, value) VALUES('last_mmr', '1025');
        """
    )
    connection.commit()
    connection.close()
    storage = Storage(path)
    assert storage.schema_version() == 2
    assert storage.count() == 1
    assert storage.bind_legacy_mmr_history(123) == 1
    assert storage.get_last_mmr(123) == 1025
    assert storage.get_last_mmr(456) is None
    assert storage.list_changes(account_id=123)[0].delta == 25
    storage.close()
