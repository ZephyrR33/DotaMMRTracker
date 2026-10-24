import pytest

from player_reader import (
    MAX_USER_POINTER,
    PLAYER_DATA_CAPACITY_OFFSET,
    PLAYER_DATA_OFFSET,
    PLAYER_DATA_POINTER_OFFSET,
    PLAYER_DATA_SIZE,
    PLAYER_RANK_TIER_OFFSET,
    PLAYER_RESOURCE_GLOBAL_OFFSET,
    PLAYER_SLOT_OFFSET,
    PLAYER_STEAM_ID_OFFSET,
    PLAYER_TEAM_DATA_CAPACITY_OFFSET,
    PLAYER_TEAM_DATA_OFFSET,
    PLAYER_TEAM_DATA_POINTER_OFFSET,
    PLAYER_TEAM_DATA_SIZE,
    PLAYER_SELECTED_HERO_ID_OFFSET,
    PLAYER_TEAM_OFFSET,
    TEAM_DIRE,
    TEAM_RADIANT,
    InvalidPlayerContainerError,
    PlayerResourceUnavailableError,
    read_player_snapshot,
)
from reader import MemoryReadError
from steam_accounts import STEAM_ID64_BASE


class FakeMemory:
    def __init__(self) -> None:
        self.u64: dict[int, int] = {}
        self.i32: dict[int, int] = {}
        self.fail: set[int] = set()

    def read_uint64(self, address: int) -> int:
        if address in self.fail:
            raise MemoryReadError("synthetic read failure")
        return self.u64.get(address, 0)

    def read_int32(self, address: int) -> int:
        if address in self.fail:
            raise MemoryReadError("synthetic read failure")
        return self.i32.get(address, 0)


def _container(count: int, capacity: int | None = None):
    memory = FakeMemory()
    module = 0x180000000
    resource = 0x200000000
    data = 0x300000000
    memory.u64[module + PLAYER_RESOURCE_GLOBAL_OFFSET] = resource
    memory.i32[resource + PLAYER_DATA_OFFSET] = count
    memory.i32[resource + PLAYER_DATA_CAPACITY_OFFSET] = (
        count if capacity is None else capacity
    )
    memory.u64[resource + PLAYER_DATA_POINTER_OFFSET] = data
    return memory, module, data


def _player(
    memory: FakeMemory,
    data: int,
    index: int,
    account_id: int,
    team: int,
    slot: int,
    rank: int = 42,
) -> int:
    element = data + index * PLAYER_DATA_SIZE
    memory.u64[element + PLAYER_STEAM_ID_OFFSET] = STEAM_ID64_BASE + account_id
    memory.i32[element + PLAYER_TEAM_OFFSET] = team
    memory.i32[element + PLAYER_SLOT_OFFSET] = slot
    memory.i32[element + PLAYER_RANK_TIER_OFFSET] = rank
    return element


def _team_data(memory: FakeMemory, module: int, count: int) -> int:
    resource = memory.u64[module + PLAYER_RESOURCE_GLOBAL_OFFSET]
    data = 0x400000000
    memory.i32[resource + PLAYER_TEAM_DATA_OFFSET] = count
    memory.i32[resource + PLAYER_TEAM_DATA_CAPACITY_OFFSET] = count
    memory.u64[resource + PLAYER_TEAM_DATA_POINTER_OFFSET] = data
    return data


def _hero(memory: FakeMemory, data: int, player_id: int, hero_id: int) -> None:
    element = data + player_id * PLAYER_TEAM_DATA_SIZE
    memory.i32[element + PLAYER_SELECTED_HERO_ID_OFFSET] = hero_id


def test_reads_players_preserving_stable_container_order():
    memory, module, data = _container(3, 4)
    _player(memory, data, 0, 300, TEAM_DIRE, 8, 55)
    _player(memory, data, 1, 100, TEAM_RADIANT, 3, 44)
    _player(memory, data, 2, 200, TEAM_RADIANT, 1, 33)

    snapshot = read_player_snapshot(memory, module)

    assert snapshot.raw_count == 3
    assert snapshot.capacity == 4
    assert [row.account_id for row in snapshot.players] == [300, 100, 200]
    assert [row.account_id for row in snapshot.radiant] == [100, 200]
    assert [row.account_id for row in snapshot.dire] == [300]
    assert snapshot.players[0].steam_id64 == STEAM_ID64_BASE + 300
    assert [row.record_index for row in snapshot.players] == [0, 1, 2]
    assert all(row.hero_id is None and row.hero_state == "unavailable" for row in snapshot.players)
    assert snapshot.discarded_count == 0


def test_filters_invalid_empty_unknown_team_bad_slot_and_duplicates():
    memory, module, data = _container(6)
    _player(memory, data, 0, 111, TEAM_RADIANT, 0)
    _player(memory, data, 1, 111, TEAM_DIRE, 8)  # duplicate SteamID
    _player(memory, data, 2, 222, 99, 2)  # unknown team
    _player(memory, data, 3, 333, TEAM_DIRE, 999)  # invalid slot
    _player(memory, data, 4, 444, TEAM_DIRE, 9, -1)  # rank unavailable
    # Index 5 remains all-zero.

    snapshot = read_player_snapshot(memory, module)

    assert [row.account_id for row in snapshot.players] == [111, 444]
    assert snapshot.players[1].rank_tier is None
    assert snapshot.raw_count == 6
    assert snapshot.discarded_count == 4
    assert snapshot.duplicate_count == 1


def test_maps_selected_hero_to_steam_id_by_shared_player_id_key():
    memory, module, player_data = _container(3)
    _player(memory, player_data, 0, 300, TEAM_DIRE, 8)
    _player(memory, player_data, 1, 100, TEAM_RADIANT, 3)
    _player(memory, player_data, 2, 200, TEAM_RADIANT, 1)
    team_data = _team_data(memory, module, 3)
    _hero(memory, team_data, 0, 74)
    _hero(memory, team_data, 1, 1)
    _hero(memory, team_data, 2, 137)

    snapshot = read_player_snapshot(memory, module)

    assert [(row.account_id, row.hero_id) for row in snapshot.players] == [
        (300, 74),
        (100, 1),
        (200, 137),
    ]
    assert all(row.hero_state == "confirmed" for row in snapshot.players)


def test_hero_change_is_visible_on_next_snapshot_without_reassigning_player():
    memory, module, player_data = _container(1)
    _player(memory, player_data, 0, 111, TEAM_RADIANT, 0)
    team_data = _team_data(memory, module, 1)
    _hero(memory, team_data, 0, 1)
    first = read_player_snapshot(memory, module)

    _hero(memory, team_data, 0, 74)
    second = read_player_snapshot(memory, module)

    assert first.players[0].account_id == second.players[0].account_id == 111
    assert first.players[0].hero_id == 1
    assert second.players[0].hero_id == 74


def test_missing_or_unreadable_team_data_does_not_hide_valid_player():
    memory, module, player_data = _container(1)
    _player(memory, player_data, 0, 111, TEAM_RADIANT, 0)
    team_data = _team_data(memory, module, 1)
    memory.fail.add(team_data + PLAYER_SELECTED_HERO_ID_OFFSET)

    snapshot = read_player_snapshot(memory, module)

    assert [row.account_id for row in snapshot.players] == [111]
    assert snapshot.players[0].hero_id is None
    assert snapshot.players[0].hero_state == "unavailable"
    assert snapshot.hero_read_error_count == 1


def test_partial_memory_failure_discards_only_broken_entry():
    memory, module, data = _container(2)
    _player(memory, data, 0, 111, TEAM_RADIANT, 0)
    broken = _player(memory, data, 1, 222, TEAM_DIRE, 8)
    memory.fail.add(broken + PLAYER_TEAM_OFFSET)

    snapshot = read_player_snapshot(memory, module)

    assert [row.account_id for row in snapshot.players] == [111]
    assert snapshot.read_error_count == 1
    assert snapshot.discarded_count == 1


def test_unavailable_rank_keeps_other_confirmed_player_fields():
    memory, module, data = _container(1)
    element = _player(memory, data, 0, 111, TEAM_RADIANT, 0)
    memory.fail.add(element + PLAYER_RANK_TIER_OFFSET)

    snapshot = read_player_snapshot(memory, module)

    assert [row.account_id for row in snapshot.players] == [111]
    assert snapshot.players[0].rank_tier is None
    assert snapshot.read_error_count == 0


def test_empty_container_does_not_require_data_pointer():
    memory, module, _ = _container(0, 8)

    snapshot = read_player_snapshot(memory, module)

    assert snapshot.raw_count == 0
    assert snapshot.capacity == 8
    assert snapshot.players == ()


def test_null_player_resource_means_no_active_match():
    memory = FakeMemory()
    module = 0x180000000
    memory.u64[module + PLAYER_RESOURCE_GLOBAL_OFFSET] = 0
    with pytest.raises(PlayerResourceUnavailableError):
        read_player_snapshot(memory, module)


@pytest.mark.parametrize(
    ("count", "capacity"),
    [(-1, 1), (1, -1), (257, 257), (2, 1), (1, 257)],
)
def test_rejects_invalid_count_and_capacity(count, capacity):
    memory, module, _ = _container(count, capacity)
    with pytest.raises(InvalidPlayerContainerError):
        read_player_snapshot(memory, module)


def test_rejects_element_address_overflow():
    memory, module, _ = _container(2)
    resource = memory.u64[module + PLAYER_RESOURCE_GLOBAL_OFFSET]
    memory.u64[resource + PLAYER_DATA_POINTER_OFFSET] = MAX_USER_POINTER - 0x10
    with pytest.raises(InvalidPlayerContainerError, match="Переполнение"):
        read_player_snapshot(memory, module)
