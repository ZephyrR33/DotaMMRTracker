import json
from pathlib import Path

import pytest

from analytics import summarize_heroes, summarize_winrate
from models import MatchRecord
from opendota_service import OpenDotaError, OpenDotaService, parse_heroes, parse_matches


FIXTURE = Path(__file__).parent / "fixtures" / "matches.json"


def fixture_matches():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_parse_matches_orders_newest_and_determines_outcome():
    rows = parse_matches(123456, list(reversed(fixture_matches())))
    assert [row.match_id for row in rows] == [9003, 9002, 9001]
    assert [row.won for row in rows] == [True, False, True]
    assert rows[0].kda == 10.0
    assert rows[0].is_ranked is True
    assert rows[1].is_ranked is False


def test_winrate_uses_actual_available_matches_and_streak():
    rows = parse_matches(123456, fixture_matches())
    summary = summarize_winrate(rows)
    assert summary.played == 3
    assert summary.wins == 2
    assert summary.losses == 1
    assert summary.winrate == 66.7
    assert summary.streak == 1


def test_hero_aggregation():
    summary = summarize_heroes(parse_matches(123456, fixture_matches()))
    anti_mage = next(row for row in summary if row.hero_id == 1)
    assert anti_mage.matches == 2
    assert anti_mage.winrate == 100.0
    assert anti_mage.average_gpm == 576.0


def test_hero_mapping_uses_provider_image_path():
    heroes = parse_heroes({"1": {"id": 1, "name": "npc_dota_hero_antimage", "localized_name": "Anti-Mage", "img": "/apps/dota2/images/dota_react/heroes/antimage.png"}})
    assert heroes[1].name == "antimage"
    assert heroes[1].image_url.endswith("/antimage.png")


def test_unavailable_api_is_wrapped():
    class BrokenClient:
        def get_matches(self, *_args, **_kwargs):
            raise TimeoutError("network timeout")

    with pytest.raises(OpenDotaError, match="network timeout"):
        OpenDotaService(BrokenClient()).sync(123456)


def test_malformed_match_is_skipped_without_inventing_values():
    rows = parse_matches(123456, [{"match_id": 1}, fixture_matches()[0]])
    assert len(rows) == 1
    assert rows[0].match_id == 9003
