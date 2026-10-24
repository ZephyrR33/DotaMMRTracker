from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Protocol

from reader import DotaMemoryReader, MemoryReadError, ReaderError, WinProcessMemory
from steam_accounts import steam_id64_to_account_id


LOGGER = logging.getLogger(__name__)

PLAYER_RESOURCE_GLOBAL_OFFSET = 0x6235088
PLAYER_DATA_OFFSET = 0x670
PLAYER_DATA_POINTER_OFFSET = 0x678
PLAYER_DATA_CAPACITY_OFFSET = 0x680
PLAYER_DATA_SIZE = 0xF0
PLAYER_TEAM_DATA_OFFSET = 0x608
PLAYER_TEAM_DATA_POINTER_OFFSET = 0x610
PLAYER_TEAM_DATA_CAPACITY_OFFSET = 0x618
PLAYER_TEAM_DATA_SIZE = 0x238
PLAYER_SELECTED_HERO_ID_OFFSET = 0x98
PLAYER_TEAM_OFFSET = 0x40
PLAYER_STEAM_ID_OFFSET = 0x58
PLAYER_RANK_TIER_OFFSET = 0xB8
PLAYER_SLOT_OFFSET = 0xD0

TEAM_RADIANT = 2
TEAM_DIRE = 3
MAX_PLAYER_RECORDS = 256
MAX_PLAYER_SLOT = 255
MAX_HERO_ID = 0xFFFF
# Rank tier is replicated as an integer. Keep the accepted range conservative;
# values outside one byte are treated as unavailable rather than displayed.
MAX_RANK_TIER = 255
MIN_USER_POINTER = 0x10000
MAX_USER_POINTER = 0x7FFFFFFFFFFF


class PlayerMemoryBackend(Protocol):
    def read_uint64(self, address: int) -> int: ...

    def read_int32(self, address: int) -> int: ...


class PlayerReaderError(ReaderError):
    """Base class for expected PlayerResource diagnostics."""


class PlayerResourceUnavailableError(PlayerReaderError):
    pass


class InvalidPlayerContainerError(PlayerReaderError):
    pass


@dataclass(frozen=True, slots=True)
class MatchPlayer:
    steam_id64: int
    account_id: int
    team: int
    player_slot: int
    rank_tier: int | None
    record_index: int = 0
    hero_id: int | None = None
    hero_state: str = "unavailable"

    @property
    def team_name(self) -> str:
        return "Radiant" if self.team == TEAM_RADIANT else "Dire"


@dataclass(frozen=True, slots=True)
class PlayerSnapshot:
    pid: int | None
    raw_count: int
    capacity: int
    players: tuple[MatchPlayer, ...]
    discarded_count: int
    duplicate_count: int
    read_error_count: int
    hero_read_error_count: int = 0

    @property
    def radiant(self) -> tuple[MatchPlayer, ...]:
        return tuple(player for player in self.players if player.team == TEAM_RADIANT)

    @property
    def dire(self) -> tuple[MatchPlayer, ...]:
        return tuple(player for player in self.players if player.team == TEAM_DIRE)


def _checked_address(base: int, offset: int, label: str) -> int:
    if not MIN_USER_POINTER <= base <= MAX_USER_POINTER:
        raise InvalidPlayerContainerError(f"Некорректный указатель {label}.")
    if offset < 0 or offset > MAX_USER_POINTER - base:
        raise InvalidPlayerContainerError(f"Переполнение адреса {label}.")
    return base + offset


def _validate_pointer(value: int, label: str) -> int:
    return _checked_address(value, 0, label)


def _element_address(
    data: int,
    index: int,
    count: int,
    element_size: int = PLAYER_DATA_SIZE,
    label: str = "массива игроков",
) -> int:
    if not 0 <= index < count:
        raise InvalidPlayerContainerError("Индекс игрока выходит за границы контейнера.")
    offset = index * element_size
    address = _checked_address(data, offset, label)
    _checked_address(address, element_size - 1, "элемента игрока")
    return address


def _read_team_data_container(
    memory: PlayerMemoryBackend,
    player_resource: int,
) -> tuple[int, int]:
    """Return (data, count) for the PlayerID_t-keyed team-data vector.

    Hero information is optional: a stale or temporarily unavailable team-data
    vector must not hide otherwise valid Steam IDs from m_vecPlayerData.
    """
    count = memory.read_int32(
        _checked_address(player_resource, PLAYER_TEAM_DATA_OFFSET, "count team data")
    )
    capacity = memory.read_int32(
        _checked_address(
            player_resource,
            PLAYER_TEAM_DATA_CAPACITY_OFFSET,
            "capacity team data",
        )
    )
    if not 0 <= count <= MAX_PLAYER_RECORDS:
        raise InvalidPlayerContainerError(f"Некорректный count PlayerTeamData: {count}.")
    if not 0 <= capacity <= MAX_PLAYER_RECORDS:
        raise InvalidPlayerContainerError(
            f"Некорректный capacity PlayerTeamData: {capacity}."
        )
    if count > capacity:
        raise InvalidPlayerContainerError(
            f"Count PlayerTeamData {count} превышает capacity {capacity}."
        )
    if count == 0:
        return 0, 0

    data = memory.read_uint64(
        _checked_address(
            player_resource,
            PLAYER_TEAM_DATA_POINTER_OFFSET,
            "data team data",
        )
    )
    data = _validate_pointer(data, "массива PlayerTeamData")
    _element_address(
        data,
        count - 1,
        count,
        PLAYER_TEAM_DATA_SIZE,
        "массива PlayerTeamData",
    )
    return data, count


def _read_selected_hero(
    memory: PlayerMemoryBackend,
    team_data: int,
    team_count: int,
    player_id: int,
) -> int | None:
    if not team_data or player_id >= team_count:
        return None
    element = _element_address(
        team_data,
        player_id,
        team_count,
        PLAYER_TEAM_DATA_SIZE,
        "массива PlayerTeamData",
    )
    hero_id = memory.read_int32(
        _checked_address(element, PLAYER_SELECTED_HERO_ID_OFFSET, "selected hero id")
    )
    return hero_id if 0 < hero_id <= MAX_HERO_ID else None


def _read_player(
    memory: PlayerMemoryBackend,
    element: int,
    record_index: int = 0,
) -> MatchPlayer | None:
    steam_id64 = memory.read_uint64(
        _checked_address(element, PLAYER_STEAM_ID_OFFSET, "SteamID64")
    )
    try:
        account_id = steam_id64_to_account_id(steam_id64)
    except ValueError:
        return None

    team = memory.read_int32(_checked_address(element, PLAYER_TEAM_OFFSET, "team"))
    if team not in {TEAM_RADIANT, TEAM_DIRE}:
        return None

    player_slot = memory.read_int32(
        _checked_address(element, PLAYER_SLOT_OFFSET, "player slot")
    )
    if not 0 <= player_slot <= MAX_PLAYER_SLOT:
        return None

    try:
        rank_tier = memory.read_int32(
            _checked_address(element, PLAYER_RANK_TIER_OFFSET, "rank tier")
        )
    except (MemoryReadError, OSError):
        rank_tier = None
    else:
        if not 0 <= rank_tier <= MAX_RANK_TIER:
            rank_tier = None

    return MatchPlayer(
        steam_id64=steam_id64,
        account_id=account_id,
        team=team,
        player_slot=player_slot,
        rank_tier=rank_tier,
        record_index=record_index,
    )


def read_player_snapshot(
    memory: PlayerMemoryBackend,
    module_base: int,
) -> PlayerSnapshot:
    global_address = _checked_address(
        module_base, PLAYER_RESOURCE_GLOBAL_OFFSET, "глобального PlayerResource"
    )
    player_resource = memory.read_uint64(global_address)
    if player_resource == 0:
        raise PlayerResourceUnavailableError("Матч не найден / игрок не в матче.")
    player_resource = _validate_pointer(player_resource, "PlayerResource")

    count = memory.read_int32(
        _checked_address(player_resource, PLAYER_DATA_OFFSET, "count игроков")
    )
    capacity = memory.read_int32(
        _checked_address(player_resource, PLAYER_DATA_CAPACITY_OFFSET, "capacity игроков")
    )
    if not 0 <= count <= MAX_PLAYER_RECORDS:
        raise InvalidPlayerContainerError(
            f"Некорректный count PlayerResource: {count}."
        )
    if not 0 <= capacity <= MAX_PLAYER_RECORDS:
        raise InvalidPlayerContainerError(
            f"Некорректный capacity PlayerResource: {capacity}."
        )
    if count > capacity:
        raise InvalidPlayerContainerError(
            f"Count PlayerResource {count} превышает capacity {capacity}."
        )

    if count == 0:
        return PlayerSnapshot(None, 0, capacity, (), 0, 0, 0)

    data = memory.read_uint64(
        _checked_address(player_resource, PLAYER_DATA_POINTER_OFFSET, "data игроков")
    )
    data = _validate_pointer(data, "массива игроков")
    _element_address(data, count - 1, count)

    try:
        team_data, team_count = _read_team_data_container(memory, player_resource)
    except (MemoryReadError, OSError, InvalidPlayerContainerError):
        LOGGER.debug("PlayerTeamData container could not be read", exc_info=True)
        team_data, team_count = 0, 0

    players: list[MatchPlayer] = []
    seen_steam_ids: set[int] = set()
    discarded = 0
    duplicates = 0
    read_errors = 0
    hero_read_errors = 0
    for index in range(count):
        element = _element_address(data, index, count)
        try:
            player = _read_player(memory, element, index)
        except (MemoryReadError, OSError):
            LOGGER.debug("PlayerResource entry %d could not be read", index, exc_info=True)
            discarded += 1
            read_errors += 1
            continue
        if player is None:
            discarded += 1
            continue
        try:
            hero_id = _read_selected_hero(
                memory,
                team_data,
                team_count,
                player.record_index,
            )
        except (MemoryReadError, OSError, InvalidPlayerContainerError):
            LOGGER.debug(
                "PlayerTeamData entry %d could not be read", index, exc_info=True
            )
            hero_read_errors += 1
        else:
            if hero_id is not None:
                player = replace(player, hero_id=hero_id, hero_state="confirmed")
        if player.steam_id64 in seen_steam_ids:
            discarded += 1
            duplicates += 1
            continue
        seen_steam_ids.add(player.steam_id64)
        players.append(player)

    # Preserve the replicated container order. m_nPlayerSlot is a technical
    # identifier and is not the visual scoreboard/post-match position.
    return PlayerSnapshot(
        pid=None,
        raw_count=count,
        capacity=capacity,
        players=tuple(players),
        discarded_count=discarded,
        duplicate_count=duplicates,
        read_error_count=read_errors,
        hero_read_error_count=hero_read_errors,
    )


class DotaPlayerReader:
    """Read the current replicated PlayerResource without modifying game memory."""

    def read(self) -> PlayerSnapshot:
        pid = DotaMemoryReader.find_dota_pid()
        module_base = DotaMemoryReader.find_module_base(pid)
        with WinProcessMemory(pid) as memory:
            snapshot = read_player_snapshot(memory, module_base)
        LOGGER.debug(
            "PlayerResource read: pid=%d raw=%d valid=%d discarded=%d capacity=%d",
            pid,
            snapshot.raw_count,
            len(snapshot.players),
            snapshot.discarded_count,
            snapshot.capacity,
        )
        return PlayerSnapshot(
            pid=pid,
            raw_count=snapshot.raw_count,
            capacity=snapshot.capacity,
            players=snapshot.players,
            discarded_count=snapshot.discarded_count,
            duplicate_count=snapshot.duplicate_count,
            read_error_count=snapshot.read_error_count,
            hero_read_error_count=snapshot.hero_read_error_count,
        )
