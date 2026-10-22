from gsi import parse_gsi_heroes
from steam_accounts import STEAM_ID64_BASE


def test_current_heroes_are_mapped_by_explicit_player_identity_not_order():
    payload = {
        "player": {
            "team2": {
                "player0": {"accountid": 111},
                "player1": {"accountid": 222},
            }
        },
        "hero": {
            "team2": {
                "player1": {"id": 2, "name": "npc_dota_hero_axe"},
                "player0": {"id": 1, "name": "npc_dota_hero_antimage"},
            }
        },
    }
    result = parse_gsi_heroes(payload)
    assert result[111].hero_id == 1
    assert result[222].hero_id == 2


def test_explicit_zero_hero_is_not_picked_and_missing_hero_is_unknown():
    not_picked = parse_gsi_heroes({
        "player": {"steamid": str(STEAM_ID64_BASE + 111)},
        "hero": {"id": 0, "name": ""},
    })
    assert not_picked[111].state == "not_picked"
    unknown = parse_gsi_heroes({"player": {"accountid": 222}})
    assert unknown[222].state == "unknown"
