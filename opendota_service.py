from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

from models import HeroInfo, MatchRecord


LOGGER = logging.getLogger(__name__)


class OpenDotaError(RuntimeError):
    """User-facing OpenDota synchronization failure."""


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


def parse_matches(account_id: int, payload: list[dict[str, Any]]) -> list[MatchRecord]:
    if not isinstance(payload, list):
        raise OpenDotaError("OpenDota вернула некорректную историю матчей.")
    parsed: list[MatchRecord] = []
    seen: set[int] = set()
    for raw in payload:
        if not isinstance(raw, dict):
            raise OpenDotaError("OpenDota вернула некорректную запись матча.")
        try:
            row = MatchRecord.from_api(account_id, raw)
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
            raw_matches = self.client.get_matches(account_id, limit=limit)
            raw_heroes = self.client._request("/constants/heroes")
        except Exception as exc:
            # dota2parser deliberately removes URLs/API keys from its exceptions.
            raise OpenDotaError(str(exc) or "Не удалось получить данные OpenDota.") from exc
        return SyncResult(
            account_id=account_id,
            matches=parse_matches(account_id, raw_matches),
            heroes=parse_heroes(raw_heroes),
        )

    def match_details(self, match_id: int) -> dict[str, Any]:
        try:
            return self.client.get_match(match_id)
        except Exception as exc:
            raise OpenDotaError(str(exc) or "Не удалось загрузить детали матча.") from exc
