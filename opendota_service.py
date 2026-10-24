from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from models import HeroInfo, MatchRecord, PlayerProfile, PlayerPublicData, PopularHero


LOGGER = logging.getLogger(__name__)


class OpenDotaErrorKind(str, Enum):
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    PRIVATE = "private"
    INVALID = "invalid"
    UNKNOWN = "unknown"


class OpenDotaError(RuntimeError):
    """User-facing OpenDota synchronization failure."""

    def __init__(self, message: str, kind: OpenDotaErrorKind = OpenDotaErrorKind.UNKNOWN) -> None:
        super().__init__(message)
        self.kind = kind


class ClientProtocol(Protocol):
    def get_matches(self, player: int, *, limit: int = 100, offset: int = 0,
                    hero_id: int | None = None, win: bool | None = None) -> list[dict]: ...
    def get_match(self, match: int) -> dict: ...
    def _request(self, path: str, params: dict | None = None, *, steam: bool = False): ...


@dataclass(frozen=True, slots=True)
class SyncResult:
    account_id: int
    matches: list[MatchRecord]
    heroes: dict[int, HeroInfo]
    recent_count: int = 0
    history_count: int = 0
    sources_differed: bool = False
    source_name: str = "OpenDota"
    cached: bool = False
    attempted_sources: tuple[str, ...] = ("OpenDota",)
    source_errors: tuple[str, ...] = ()


def classify_error(exc: Exception) -> OpenDotaErrorKind:
    text = str(exc).casefold()
    if "429" in text or "rate" in text or "limit" in text:
        return OpenDotaErrorKind.RATE_LIMIT
    if "connect" in text or "network" in text or "timeout" in text or "соедин" in text:
        return OpenDotaErrorKind.NETWORK
    if "403" in text or "404" in text or "private" in text or "закрыт" in text:
        return OpenDotaErrorKind.PRIVATE
    if "unexpected" in text or "invalid" in text or "некоррект" in text:
        return OpenDotaErrorKind.INVALID
    return OpenDotaErrorKind.UNKNOWN


def parse_matches(account_id: int, payload: list[dict[str, Any]]) -> list[MatchRecord]:
    if not isinstance(payload, list):
        raise OpenDotaError("OpenDota вернула некорректную историю матчей.")
    parsed: list[MatchRecord] = []
    seen: set[int] = set()
    for raw in payload:
        if not isinstance(raw, dict):
            raise OpenDotaError("OpenDota вернула некорректную запись матча.")
        try:
            row = MatchRecord.from_api(account_id, raw, "OpenDota")
        except (TypeError, ValueError) as exc:
            LOGGER.warning("Skipping malformed OpenDota match: %s", exc)
            continue
        if row.match_id in seen:
            continue
        seen.add(row.match_id)
        parsed.append(row)
    # OpenDota normally returns newest first, but the UI never relies on that promise.
    parsed.sort(key=lambda item: (item.start_time, item.match_id), reverse=True)
    return parsed


def parse_heroes(payload: object) -> dict[int, HeroInfo]:
    if not isinstance(payload, dict):
        raise OpenDotaError("OpenDota вернула некорректный справочник героев.")
    heroes: dict[int, HeroInfo] = {}
    for key, raw in payload.items():
        if not isinstance(raw, dict):
            continue
        hero_id = raw.get("id")
        if not isinstance(hero_id, int):
            try:
                hero_id = int(key)
            except (TypeError, ValueError):
                continue
        internal = raw.get("name")
        localized = raw.get("localized_name")
        image_path = raw.get("img")
        if hero_id <= 0 or not isinstance(internal, str) or not isinstance(localized, str):
            continue
        heroes[hero_id] = HeroInfo(
            hero_id=hero_id,
            name=internal.removeprefix("npc_dota_hero_"),
            localized_name=localized,
            image_path=image_path if isinstance(image_path, str) else "",
        )
    if not heroes:
        raise OpenDotaError("Справочник героев OpenDota пуст.")
    return heroes


def parse_profile(account_id: int, payload: object) -> PlayerProfile:
    if not isinstance(payload, dict):
        raise OpenDotaError(
            "OpenDota вернула некорректный профиль.", OpenDotaErrorKind.INVALID
        )
    raw_profile = payload.get("profile")
    if not isinstance(raw_profile, dict):
        return PlayerProfile(account_id, "", "", None, None, False)
    personaname = raw_profile.get("personaname")
    avatar = raw_profile.get("avatarfull") or raw_profile.get("avatarmedium") or raw_profile.get("avatar")
    rank_tier = payload.get("rank_tier")
    leaderboard_rank = payload.get("leaderboard_rank")
    return PlayerProfile(
        account_id=account_id,
        personaname=personaname.strip() if isinstance(personaname, str) else "",
        avatar_url=avatar if isinstance(avatar, str) else "",
        rank_tier=rank_tier if isinstance(rank_tier, int) and not isinstance(rank_tier, bool) else None,
        leaderboard_rank=(
            leaderboard_rank
            if isinstance(leaderboard_rank, int) and not isinstance(leaderboard_rank, bool)
            else None
        ),
        profile_available=True,
    )


def parse_popular_heroes(payload: object, limit: int = 2) -> tuple[PopularHero, ...]:
    if not isinstance(payload, list):
        raise OpenDotaError(
            "OpenDota вернула некорректную статистику героев.",
            OpenDotaErrorKind.INVALID,
        )
    parsed: list[PopularHero] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        hero_id, games, wins = raw.get("hero_id"), raw.get("games"), raw.get("win")
        if not all(isinstance(value, int) and not isinstance(value, bool) for value in (hero_id, games, wins)):
            continue
        if hero_id > 0 and games > 0:
            parsed.append(PopularHero(hero_id, games, max(0, min(wins, games))))
    parsed.sort(key=lambda item: (item.games, item.wins, -item.hero_id), reverse=True)
    return tuple(parsed[: max(0, limit)])


class OpenDotaService:
    def __init__(self, client: ClientProtocol | None = None) -> None:
        if client is None:
            try:
                from dota2parser import DotaClient
            except ImportError as exc:
                raise OpenDotaError("Зависимость dota2parser не установлена.") from exc
            client = DotaClient(timeout=20, retries=2, min_interval=1.1)
        self.client = client

    def sync(self, account_id: int, limit: int = 20) -> SyncResult:
        try:
            history_payload = self.client.get_matches(account_id, limit=limit)
            recent_payload = self.client._request(f"/players/{account_id}/recentMatches")
            raw_heroes = self.client._request("/constants/heroes")
        except Exception as exc:
            # dota2parser deliberately removes URLs/API keys from its exceptions.
            raise OpenDotaError(
                str(exc) or "Не удалось получить данные OpenDota.", classify_error(exc)
            ) from exc
        history = parse_matches(account_id, history_payload)
        recent = parse_matches(account_id, recent_payload)
        combined = parse_matches(
            account_id,
            [*(json.loads(row.raw_json) for row in recent),
             *(json.loads(row.raw_json) for row in history)],
        )[:limit]
        return SyncResult(
            account_id=account_id,
            matches=combined,
            heroes=parse_heroes(raw_heroes),
            recent_count=len(recent),
            history_count=len(history),
            sources_differed=[row.match_id for row in recent] != [row.match_id for row in history],
        )

    def player_public_data(self, account_id: int) -> PlayerPublicData:
        try:
            profile_payload = self.client._request(f"/players/{account_id}")
            heroes_payload = self.client._request(f"/players/{account_id}/heroes")
        except Exception as exc:
            raise OpenDotaError(
                str(exc) or "Не удалось получить публичный профиль OpenDota.",
                classify_error(exc),
            ) from exc
        return PlayerPublicData(
            parse_profile(account_id, profile_payload),
            parse_popular_heroes(heroes_payload, 2),
        )

    def refresh_player(self, account_id: int) -> None:
        """Request OpenDota full-history refresh. Call only from an explicit user action."""
        query: dict[str, str] = {}
        api_key = getattr(self.client, "api_key", None)
        if api_key:
            query["api_key"] = str(api_key)
        suffix = "?" + urlencode(query) if query else ""
        request = Request(
            f"https://api.opendota.com/api/players/{account_id}/refresh{suffix}",
            method="POST",
            headers={"User-Agent": "DotaMMRTracker/2.1", "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=20) as response:
                if response.status not in {200, 202}:
                    raise OpenDotaError(f"OpenDota refresh: HTTP {response.status}")
        except HTTPError as exc:
            kind = OpenDotaErrorKind.RATE_LIMIT if exc.code == 429 else classify_error(exc)
            raise OpenDotaError(f"OpenDota refresh: HTTP {exc.code}", kind) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise OpenDotaError("Нет связи с OpenDota при обновлении истории.", OpenDotaErrorKind.NETWORK) from exc

    def match_details(self, match_id: int) -> dict[str, Any]:
        try:
            return self.client.get_match(match_id)
        except Exception as exc:
            raise OpenDotaError(str(exc) or "Не удалось загрузить детали матча.") from exc
