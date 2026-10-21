from config import AppConfig
from main import _select_initial_account
from steam_accounts import SteamAccount, parse_loginusers_vdf, steam_id64_to_account_id


def test_parse_loginusers_selects_recent_account_first():
    text = r'''
    "users"
    {
        "76561197960389184"
        {
            "AccountName" "older"
            "PersonaName" "Older User"
            "MostRecent" "0"
            "Timestamp" "100"
        }
        "76561198071376839"
        {
            "AccountName" "newer"
            "PersonaName" "Newest User"
            "MostRecent" "1"
            "Timestamp" "200"
        }
    }
    '''
    accounts = parse_loginusers_vdf(text)
    assert [row.account_id for row in accounts] == [111111111, 123456]
    assert accounts[0].display_name == "Newest User"


def test_steam_id64_conversion():
    assert steam_id64_to_account_id("76561197960389184") == 123456


def test_vdf_does_not_expose_unrelated_secret_fields():
    text = r'''"users" { "76561197960389184" { "AccountName" "name" "Token" "secret" } }'''
    account = parse_loginusers_vdf(text)[0]
    assert not hasattr(account, "Token")
    assert "secret" not in repr(account)


def _account(account_id: int, *, recent: bool = False) -> SteamAccount:
    return SteamAccount(
        steam_id64=str(76561197960265728 + account_id),
        account_id=account_id,
        account_name=f"account-{account_id}",
        persona_name=f"Player {account_id}",
        most_recent=recent,
        timestamp=100,
    )


def test_single_discovered_account_is_selected_automatically():
    selected = _select_initial_account(AppConfig(), [_account(123456)])
    assert selected.account_id == 123456
    assert selected.steam_id64 == "76561197960389184"


def test_multiple_discovered_accounts_are_not_silently_guessed():
    config = AppConfig()
    assert _select_initial_account(config, [_account(111), _account(222)]) == config
