from steam_accounts import parse_loginusers_vdf, steam_id64_to_account_id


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
