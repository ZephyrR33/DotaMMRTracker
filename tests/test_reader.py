import pytest

from reader import (
    MMRDiagnosticMismatchError,
    MMRRecordNotFoundError,
    MemoryReadError,
    read_compared_mmr,
    read_pointer_chain,
    read_tree_mmr,
)


class FakeMemory:
    def __init__(self, uint64=None, int32=None):
        self.uint64 = uint64 or {}
        self.int32 = int32 or {}
        self.reads = []

    def read_uint64(self, address):
        self.reads.append(("u64", address))
        return self.uint64[address]

    def read_int32(self, address):
        self.reads.append(("i32", address))
        return self.int32[address]


def test_verified_pointer_chain_uses_module_relative_root():
    base = 0x7FF800000000
    offset = 0x5BA3BA0
    root = base + offset
    table = 0x123400000
    entry = 0x223400000
    obj = 0x323400000
    memory = FakeMemory(
        uint64={root + 0x18: table, table + 0x18: entry, entry: obj},
        int32={obj + 0x1C: 1907},
    )

    result = read_pointer_chain(memory, base, offset)

    assert result.mmr == 1907
    assert (result.table_address, result.entry_address, result.object_address) == (
        table,
        entry,
        obj,
    )
    assert memory.reads == [
        ("u64", root + 0x18),
        ("u64", table + 0x18),
        ("u64", entry),
        ("i32", obj + 0x1C),
    ]


def test_pointer_chain_rejects_null_pointer():
    base = 0x7FF800000000
    memory = FakeMemory(uint64={base + 0x18: 0})
    with pytest.raises(MemoryReadError):
        read_pointer_chain(memory, base, 0)


def _dynamic_tree(root_index, nodes):
    base = 0x7FF800000000
    offset = 0x5BA3BA0
    cache = base + offset
    tree = cache + 0x08
    node_storage = 0x123400000
    uint64 = {tree + 0x10: node_storage}
    int32 = {
        tree + 0x0C: max(nodes) + 1,
        tree + 0x18: root_index,
    }
    for index, (left, right, key, entry, obj, mmr) in nodes.items():
        node = node_storage + index * 0x20
        int32[node] = left
        int32[node + 0x04] = right
        int32[node + 0x10] = key
        uint64[node + 0x18] = entry
        if entry is not None:
            uint64[entry] = obj
            int32[obj + 0x1C] = mmr
    return base, offset, node_storage, FakeMemory(uint64=uint64, int32=int32)


def test_tree_lookup_finds_key_six_at_root():
    base, offset, _, memory = _dynamic_tree(
        0,
        {0: (-1, -1, 6, 0x223400000, 0x323400000, 1907)},
    )

    result = read_tree_mmr(memory, base, offset)

    assert result.mmr == 1907
    assert result.node_index == 0


def test_tree_lookup_finds_key_when_it_is_not_first_node():
    base, offset, storage, memory = _dynamic_tree(
        1,
        {
            0: (-1, -1, 3, 0x223400000, 0x323400000, 1111),
            1: (2, 3, 10, 0x223400100, 0x323400100, 2222),
            2: (-1, -1, 6, 0x223400200, 0x323400200, 1907),
            3: (-1, -1, 14, 0x223400300, 0x323400300, 3333),
        },
    )

    result = read_tree_mmr(memory, base, offset)

    assert result.mmr == 1907
    assert result.node_index == 2
    assert result.node_address == storage + 2 * 0x20


def test_tree_lookup_uses_right_child_for_greater_key():
    base, offset, _, memory = _dynamic_tree(
        0,
        {
            0: (-1, 1, 3, 0x223400000, 0x323400000, 1111),
            1: (-1, -1, 6, 0x223400100, 0x323400100, 1907),
        },
    )

    assert read_tree_mmr(memory, base, offset).node_index == 1


def test_tree_lookup_reports_absent_key_at_invalid_index():
    base, offset, _, memory = _dynamic_tree(
        0,
        {0: (-1, -1, 10, 0x223400000, 0x323400000, 1111)},
    )

    with pytest.raises(MMRRecordNotFoundError):
        read_tree_mmr(memory, base, offset)


def test_tree_lookup_supports_zero_base_addressing_branch():
    base = 0x7FF800000000
    offset = 0x5BA3BA0
    tree = base + offset + 0x08
    index = 0x1000
    node = index * 0x20
    entry = 0x223400000
    obj = 0x323400000
    memory = FakeMemory(
        uint64={node + 0x18: entry, entry: obj},
        int32={
            tree + 0x0C: 0,
            tree + 0x18: index,
            node + 0x10: 6,
            obj + 0x1C: 1907,
        },
    )

    assert read_tree_mmr(memory, base, offset).node_address == node
    assert ("u64", tree + 0x10) not in memory.reads


def test_comparison_accepts_matching_primary_and_first_slot():
    base, offset, _, memory = _dynamic_tree(
        0,
        {0: (-1, -1, 6, 0x223400000, 0x323400000, 1907)},
    )

    result = read_compared_mmr(memory, base, offset)

    assert result.primary.mmr == result.diagnostic.mmr == 1907


def test_comparison_rejects_first_slot_disagreement():
    base, offset, _, memory = _dynamic_tree(
        1,
        {
            0: (-1, -1, 3, 0x223400000, 0x323400000, 1111),
            1: (2, -1, 10, 0x223400100, 0x323400100, 2222),
            2: (-1, -1, 6, 0x223400200, 0x323400200, 1907),
        },
    )

    with pytest.raises(MMRDiagnosticMismatchError, match="история не изменена"):
        read_compared_mmr(memory, base, offset)
