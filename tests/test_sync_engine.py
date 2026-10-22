from datetime import datetime, timedelta, timezone

from models import MatchRecord
from storage import Storage
from sync_engine import reconcile_mmr_changes


def match(account_id: int, match_id: int, start: datetime, duration: int = 1800) -> MatchRecord:
    return MatchRecord(
        account_id, match_id, 1, int(start.timestamp()), duration, 0, True, True,
        1, 2, 3, 400, 500, 7, 22, "{}",
    )


def test_delayed_match_stays_pending_then_links(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    account = 123
    observed = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
    storage.upsert_matches([match(account, 10, observed - timedelta(days=1))])
    storage.commit_change(1907, 1881, observed, account)

    first = reconcile_mmr_changes(storage, account)
    assert first[0].status == "pending"

    storage.upsert_matches([match(account, 11, observed - timedelta(minutes=40), 1800)])
    second = reconcile_mmr_changes(storage, account)
    assert second[0].status == "linked"
    assert second[0].match_id == 11
    assert storage.linked_mmr_for_match(account, 11).delta == -26
    storage.close()


def test_multiple_matches_between_readings_remain_ambiguous(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    account = 123
    observed = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
    storage.upsert_matches([match(account, 10, observed - timedelta(days=1))])
    storage.commit_change(1907, 1855, observed, account)
    storage.upsert_matches([
        match(account, 11, observed - timedelta(minutes=100), 1800),
        match(account, 12, observed - timedelta(minutes=50), 1800),
    ])

    outcome = reconcile_mmr_changes(storage, account)[0]
    assert outcome.status == "ambiguous"
    assert outcome.match_id is None
    assert storage.linked_mmr_for_match(account, 11) is None
    assert storage.linked_mmr_for_match(account, 12) is None
    storage.close()


def test_duplicate_match_id_cannot_be_linked_twice(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    account = 123
    observed = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
    storage.commit_change(1907, 1881, observed, account)
    storage.upsert_matches([match(account, 11, observed - timedelta(minutes=40))])
    assert reconcile_mmr_changes(storage, account)[0].status == "linked"
    storage.commit_change(1881, 1906, observed + timedelta(hours=1), account)
    outcome = reconcile_mmr_changes(storage, account)[0]
    assert outcome.status == "pending"
    storage.close()
