import json

from config import ConfigManager


def test_load_removes_retired_stratz_token_from_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"account_id": 123456, "stratz_api_token": "retired-secret"}),
        encoding="utf-8",
    )

    config = ConfigManager(path).load()

    assert config.account_id == 123456
    assert "stratz_api_token" not in json.loads(path.read_text(encoding="utf-8"))
