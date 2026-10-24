from match_sources import CachedMatchSource, MatchSourceCoordinator
from models import MatchRecord
from opendota_service import SyncResult


def match(match_id, start=100):
    return MatchRecord(
        123, match_id, 1, start, 1200, 0, True, True,
        1, 2, 3, 400, 500, 7, 22, "{}",
    )


class Source:
    is_cache = False

    def __init__(self, name, result=None, error=None):
        self.name = name
        self.result = result
        self.error = error
        self.calls = 0

    def fetch(self, account_id, limit):
        self.calls += 1
        if self.error:
            raise self.error
        return SyncResult(account_id, self.result, {}, source_name=self.name)


def test_primary_success_does_not_call_fallback():
    primary = Source("OpenDota", [match(1)])
    fallback = Source("Локальный кеш", [match(2)])
    result = MatchSourceCoordinator([primary, fallback]).sync(123)
    assert result.source_name == "OpenDota"
    assert primary.calls == 1
    assert fallback.calls == 0


def test_failure_switches_source_and_reports_attempts():
    primary = Source("OpenDota", error=RuntimeError("OpenDota: HTTP 500"))
    fallback = Source("Локальный кеш", [match(2)])
    result = MatchSourceCoordinator([primary, fallback]).sync(123)
    assert result.source_name == "Локальный кеш"
    assert result.attempted_sources == ("OpenDota", "Локальный кеш")
    assert result.source_errors and result.source_errors[0].startswith("OpenDota:")


def test_selected_source_is_deduplicated_and_capped_at_20():
    rows = [match(index, start=index) for index in range(25)] + [match(24, start=24)]
    result = MatchSourceCoordinator([Source("OpenDota", rows)]).sync(123)
    assert len(result.matches) == 20
    assert len({row.match_id for row in result.matches}) == 20
    assert result.matches[0].match_id == 24


def test_http_500_uses_real_local_cache_without_writing_duplicates(tmp_path):
    from storage import Storage

    storage = Storage(tmp_path / "history.sqlite3")
    try:
        storage.upsert_matches([match(7, 700), match(8, 800), match(8, 800)])
        result = MatchSourceCoordinator(
            [
                Source("OpenDota", error=RuntimeError("OpenDota: HTTP 500")),
                CachedMatchSource(storage),
            ]
        ).sync(123)
        assert result.cached is True
        assert result.source_name == "Локальный кеш"
        assert [row.match_id for row in result.matches] == [8, 7]
        assert result.attempted_sources == ("OpenDota", "Локальный кеш")
        assert len(storage.list_matches(123, 20)) == 2
    finally:
        storage.close()
