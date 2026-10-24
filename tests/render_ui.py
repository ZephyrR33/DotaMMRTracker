"""Render deterministic UI screenshots for manual/CI visual verification."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import AppConfig
from hero_assets import AvatarImageCache, HeroCatalog, HeroImageCache
from models import PlayerProfile, PlayerPublicData, PopularHero
from opendota_service import parse_matches
from player_reader import MatchPlayer, PlayerSnapshot, TEAM_DIRE, TEAM_RADIANT
from qt_ui import APP_STYLE, MainWindow, MatchDetailsDialog
from storage import Storage


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    output = root / "screenshots"
    output.mkdir(exist_ok=True)
    database = output / "visual-test.sqlite3"
    if database.exists():
        database.unlink()
    storage = Storage(database)
    account_id = 123456
    raw = json.loads((root / "tests" / "fixtures" / "matches.json").read_text(encoding="utf-8"))
    # Fill a full 20-row history while keeping all values explicitly synthetic.
    expanded = []
    for index in range(20):
        item = dict(raw[index % len(raw)])
        item["match_id"] = 9100 - index
        item["start_time"] = raw[0]["start_time"] - index * 5400
        item["hero_id"] = 1 + index % 3
        item["radiant_win"] = index % 3 != 1
        item["player_slot"] = 0
        expanded.append(item)
    storage.upsert_matches(parse_matches(account_id, expanded))
    base = datetime.now(timezone.utc) - timedelta(days=14)
    mmr = 3810
    for index, delta in enumerate((25, -25, 25, 25, -25, 25, 25, -25, 25)):
        storage.add_change(mmr, mmr + delta, base + timedelta(days=index * 1.5), account_id)
        mmr += delta
    storage.set_last_mmr(mmr, account_id)
    app = QApplication([])
    app.setStyleSheet(APP_STYLE)
    catalog = HeroCatalog(output / "cache")
    catalog.update({
        1: __import__("models").HeroInfo(1, "antimage", "Anti-Mage", ""),
        2: __import__("models").HeroInfo(2, "axe", "Axe", ""),
        3: __import__("models").HeroInfo(3, "bane", "Bane", ""),
    })
    images = HeroImageCache(output / "cache", catalog)
    avatars = AvatarImageCache(output / "cache")
    window = MainWindow(storage, AppConfig(account_id=account_id), [], catalog, images, avatars)
    window.set_player_snapshot(
        PlayerSnapshot(
            pid=4242,
            raw_count=6,
            capacity=8,
            players=(
                MatchPlayer(76561197960389184, account_id, TEAM_RADIANT, 0, 54, 0, 1, "confirmed"),
                MatchPlayer(76561197960465728, 200000, TEAM_RADIANT, 3, 42),
                MatchPlayer(76561197960565728, 300000, TEAM_DIRE, 128, 61),
                MatchPlayer(76561197960665728, 400000, TEAM_DIRE, 130, None),
            ),
            discarded_count=2,
            duplicate_count=1,
            read_error_count=0,
        )
    )
    window.set_player_public_data({
        account_id: PlayerPublicData(
            PlayerProfile(account_id, "zephyrツ", "", 33),
            (PopularHero(1, 85, 39), PopularHero(2, 63, 35)),
        ),
        200000: PlayerPublicData(PlayerProfile(200000, "Radiant Support", "", 42), (PopularHero(3, 44, 24),)),
        300000: PlayerPublicData(PlayerProfile(300000, "Dire Mid", "", 61), ()),
        400000: PlayerPublicData(PlayerProfile(400000, "", "", None, None, False), ()),
    })
    window.resize(1260, 820)
    window.refresh(mmr, 50)
    window.show()
    app.processEvents()
    names = ("dashboard", "matches", "players", "heroes", "analytics", "settings")
    for index, name in enumerate(names):
        window.stack.setCurrentIndex(index)
        app.processEvents()
        if not window.grab().save(str(output / f"{name}.png")):
            raise RuntimeError(f"Could not render {name}")
    sample = storage.list_matches(account_id, 1)[0]
    dialog = MatchDetailsDialog(
        sample,
        catalog.get(sample.hero_id).localized_name,
        catalog=catalog,
        images=images,
        load_remote_details=False,
    )
    dialog.show()
    app.processEvents()
    if not dialog.grab().save(str(output / "match_details.png")):
        raise RuntimeError("Could not render match details")
    dialog.close()
    window.close()
    storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
