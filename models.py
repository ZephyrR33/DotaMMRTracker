from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


RANKED_LOBBY_TYPES = {7}


def _optional_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass(frozen=True, slots=True)
class MatchRecord:
    account_id: int
    match_id: int
    hero_id: int
    start_time: int
    duration: int
    player_slot: int | None
    radiant_win: bool | None
    won: bool | None
    kills: int | None
    deaths: int | None
    assists: int | None
    gpm: int | None
    xpm: int | None
    lobby_type: int | None
    game_mode: int | None
    raw_json: str
    source: str = "OpenDota"

    @property
    def is_ranked(self) -> bool:
        return self.lobby_type in RANKED_LOBBY_TYPES

    @property
    def kda(self) -> float | None:
        if self.kills is None or self.deaths is None or self.assists is None:
            return None
        return (self.kills + self.assists) / max(1, self.deaths)

    @property
    def started_at(self) -> datetime:
        return datetime.fromtimestamp(self.start_time, timezone.utc)

    @classmethod
    def from_api(
        cls, account_id: int, raw: dict[str, Any], source: str = "OpenDota"
    ) -> "MatchRecord":
        match_id = _optional_int(raw.get("match_id"))
        hero_id = _optional_int(raw.get("hero_id"))
        start_time = _optional_int(raw.get("start_time"))
        duration = _optional_int(raw.get("duration"))
        if not match_id or not hero_id or start_time is None or duration is None:
            raise ValueError("Ответ матча не содержит обязательные поля.")
        slot = _optional_int(raw.get("player_slot"))
        radiant_win = raw.get("radiant_win") if isinstance(raw.get("radiant_win"), bool) else None
        won = raw.get("won") if isinstance(raw.get("won"), bool) else None
        if won is None and slot is not None and radiant_win is not None:
            won = (slot < 128) == radiant_win
        return cls(
            account_id=account_id,
            match_id=match_id,
            hero_id=hero_id,
            start_time=start_time,
            duration=max(0, duration),
            player_slot=slot,
            radiant_win=radiant_win,
            won=won,
            kills=_optional_int(raw.get("kills")),
            deaths=_optional_int(raw.get("deaths")),
            assists=_optional_int(raw.get("assists")),
            gpm=_optional_int(raw.get("gold_per_min")),
            xpm=_optional_int(raw.get("xp_per_min")),
            lobby_type=_optional_int(raw.get("lobby_type")),
            game_mode=_optional_int(raw.get("game_mode")),
            raw_json=json.dumps(raw, ensure_ascii=False, separators=(",", ":")),
            source=source,
        )


@dataclass(frozen=True, slots=True)
class HeroInfo:
    hero_id: int
    name: str
    localized_name: str
    image_path: str

    @property
    def image_url(self) -> str:
        return f"https://cdn.cloudflare.steamstatic.com{self.image_path}" if self.image_path else ""


@dataclass(frozen=True, slots=True)
class PopularHero:
    hero_id: int
    games: int
    wins: int

    @property
    def winrate(self) -> float | None:
        return round(self.wins / self.games * 100, 2) if self.games > 0 else None


@dataclass(frozen=True, slots=True)
class PlayerProfile:
    account_id: int
    personaname: str
    avatar_url: str
    rank_tier: int | None
    leaderboard_rank: int | None = None
    profile_available: bool = True


@dataclass(frozen=True, slots=True)
class PlayerPublicData:
    profile: PlayerProfile
    popular_heroes: tuple[PopularHero, ...] = ()
