from datetime import timedelta

from models import PlayerProfile, PlayerPublicData, PopularHero
from opendota_service import OpenDotaError, OpenDotaErrorKind
from player_profiles import PlayerDataRepository
from storage import Storage


class FakeService:
    def __init__(self):
        self.calls = 0

    def player_public_data(self, account_id):
        self.calls += 1
        return PlayerPublicData(
            PlayerProfile(account_id, "zephyr", "https://example/avatar.png", 42),
            (PopularHero(1, 85, 39), PopularHero(2, 63, 35)),
        )


def test_profiles_are_cached_and_not_requested_on_every_redraw(tmp_path):
    storage = Storage(tmp_path / "history.sqlite3")
    service = FakeService()
    repo = PlayerDataRepository(storage, service, timedelta(hours=1))
    assert repo.get_many([123, 123])[123].profile.personaname == "zephyr"
    assert repo.get_many([123])[123].popular_heroes[0].games == 85
    assert service.calls == 1
    storage.close()


def test_rate_limit_stops_batch_instead_of_hammering_api(tmp_path):
    class LimitedService:
        def __init__(self):
            self.calls = 0

        def player_public_data(self, _account_id):
            self.calls += 1
            raise OpenDotaError("HTTP 429", OpenDotaErrorKind.RATE_LIMIT)

    storage = Storage(tmp_path / "history.sqlite3")
    service = LimitedService()
    data = PlayerDataRepository(storage, service).get_many([1, 2, 3])
    assert service.calls == 1
    assert set(data) == {1, 2, 3}
    assert all(not row.profile.profile_available for row in data.values())
    storage.close()
