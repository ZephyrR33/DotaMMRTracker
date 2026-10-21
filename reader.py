from __future__ import annotations

import ctypes
import logging
import os
import struct
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Protocol

import psutil


LOGGER = logging.getLogger(__name__)

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class ReaderError(RuntimeError):
    """Base class for expected reader failures."""


class GameNotRunningError(ReaderError):
    pass


class ProcessAccessError(ReaderError):
    pass


class ClientModuleNotFoundError(ReaderError):
    pass


class MemoryReadError(ReaderError):
    pass


class UnsupportedLookupModeError(ReaderError):
    pass


class MMRRecordNotFoundError(ReaderError):
    pass


class MMRDiagnosticMismatchError(ReaderError):
    pass


class MemoryBackend(Protocol):
    def read_uint64(self, address: int) -> int: ...

    def read_int32(self, address: int) -> int: ...


@dataclass(frozen=True, slots=True)
class PointerChainResult:
    mmr: int
    table_address: int
    entry_address: int
    object_address: int


@dataclass(frozen=True, slots=True)
class TreeLookupResult:
    mmr: int
    node_index: int
    node_address: int
    entry_address: int
    object_address: int


@dataclass(frozen=True, slots=True)
class ComparedMMRResult:
    primary: TreeLookupResult
    diagnostic: PointerChainResult


@dataclass(frozen=True, slots=True)
class MMRReading:
    pid: int
    mmr: int


def _validate_pointer(value: int, label: str) -> int:
    if value < 0x10000 or value > 0x7FFFFFFFFFFF:
        raise MemoryReadError(f"Некорректный указатель {label}.")
    return value


def read_pointer_chain(
    memory: MemoryBackend,
    module_base: int,
    root_offset: int,
) -> PointerChainResult:
    """Resolve the legacy first-slot chain for diagnostic comparison only."""
    root = module_base + root_offset
    table = _validate_pointer(memory.read_uint64(root + 0x18), "table")
    entry = _validate_pointer(memory.read_uint64(table + 0x18), "entry")
    obj = _validate_pointer(memory.read_uint64(entry), "obj")
    mmr = memory.read_int32(obj + 0x1C)
    return PointerChainResult(mmr, table, entry, obj)


TREE_OFFSET = 0x08
TREE_STORAGE_STATE_OFFSET = 0x0C
TREE_STORAGE_POINTER_OFFSET = 0x10
TREE_ROOT_INDEX_OFFSET = 0x18
TREE_NODE_SIZE = 0x20
TREE_NODE_LEFT_OFFSET = 0x00
TREE_NODE_RIGHT_OFFSET = 0x04
TREE_NODE_KEY_OFFSET = 0x10
TREE_NODE_ENTRY_OFFSET = 0x18
TREE_INVALID_INDEX = -1
MMR_CACHE_KEY = 6
MMR_VALUE_OFFSET = 0x1C
MAX_TREE_DEPTH = 4096


def _tree_node_address(
    memory: MemoryBackend,
    tree_address: int,
    node_index: int,
    storage_size: int,
) -> int:
    if node_index < 0:
        raise MemoryReadError(f"Некорректный индекс узла дерева: {node_index}.")
    if storage_size and node_index >= storage_size:
        raise MemoryReadError(
            f"Индекс узла дерева {node_index} выходит за размер хранилища {storage_size}."
        )

    # This exactly mirrors the tested x86-64 code. A non-zero masked storage
    # field selects the allocated node array. With a zero field the generated
    # code uses a zero base; normally that state is paired with root == -1.
    nodes_base = 0
    if storage_size:
        nodes_base = _validate_pointer(
            memory.read_uint64(tree_address + TREE_STORAGE_POINTER_OFFSET),
            "tree node storage",
        )
    return _validate_pointer(
        nodes_base + node_index * TREE_NODE_SIZE,
        "tree node",
    )


def read_tree_mmr(
    memory: MemoryBackend,
    module_base: int,
    root_offset: int,
    key: int = MMR_CACHE_KEY,
) -> TreeLookupResult:
    """Find a CAsyncDataCache record by its signed int32 tree key."""
    cache_address = module_base + root_offset
    tree_address = cache_address + TREE_OFFSET
    storage_state = memory.read_int32(tree_address + TREE_STORAGE_STATE_OFFSET)
    storage_size = storage_state & 0x7FFFFFFF
    node_index = memory.read_int32(tree_address + TREE_ROOT_INDEX_OFFSET)

    if node_index == TREE_INVALID_INDEX:
        raise MMRRecordNotFoundError(f"Запись рейтинга с ключом {key} отсутствует в кэше.")

    visited: set[int] = set()
    for _ in range(MAX_TREE_DEPTH):
        if node_index == TREE_INVALID_INDEX:
            raise MMRRecordNotFoundError(
                f"Запись рейтинга с ключом {key} отсутствует в кэше."
            )
        if node_index in visited:
            raise MemoryReadError("Обнаружен цикл в дереве рейтингового кэша.")
        visited.add(node_index)

        node_address = _tree_node_address(
            memory,
            tree_address,
            node_index,
            storage_size,
        )
        node_key = memory.read_int32(node_address + TREE_NODE_KEY_OFFSET)
        if key == node_key:
            entry = _validate_pointer(
                memory.read_uint64(node_address + TREE_NODE_ENTRY_OFFSET),
                "cache entry",
            )
            obj = _validate_pointer(memory.read_uint64(entry), "rating object")
            mmr = memory.read_int32(obj + MMR_VALUE_OFFSET)
            return TreeLookupResult(mmr, node_index, node_address, entry, obj)

        child_offset = (
            TREE_NODE_LEFT_OFFSET if key < node_key else TREE_NODE_RIGHT_OFFSET
        )
        node_index = memory.read_int32(node_address + child_offset)

    raise MemoryReadError("Превышена допустимая глубина дерева рейтингового кэша.")


def read_compared_mmr(
    memory: MemoryBackend,
    module_base: int,
    root_offset: int,
) -> ComparedMMRResult:
    """Read key 6 and require the retained first-slot diagnostic to agree."""
    primary = read_tree_mmr(memory, module_base, root_offset)
    try:
        diagnostic = read_pointer_chain(memory, module_base, root_offset)
    except ReaderError as exc:
        raise MMRDiagnosticMismatchError(
            "Диагностика MMR: поиск по ключу 6 сработал, но резервное чтение "
            "first_slot недоступно; история не изменена."
        ) from exc
    if primary.mmr != diagnostic.mmr:
        raise MMRDiagnosticMismatchError(
            "Диагностика MMR: поиск по ключу 6 вернул "
            f"{primary.mmr}, а резервный first_slot — {diagnostic.mmr}; "
            "история не изменена."
        )
    return ComparedMMRResult(primary, diagnostic)


if os.name == "nt":
    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("th32ModuleID", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("GlblcntUsage", wintypes.DWORD),
            ("ProccntUsage", wintypes.DWORD),
            ("modBaseAddr", ctypes.POINTER(ctypes.c_ubyte)),
            ("modBaseSize", wintypes.DWORD),
            ("hModule", wintypes.HMODULE),
            ("szModule", wintypes.WCHAR * 256),
            ("szExePath", wintypes.WCHAR * 260),
        ]


class WinProcessMemory:
    def __init__(self, pid: int) -> None:
        if os.name != "nt":
            raise ProcessAccessError("Чтение памяти поддерживается только в Windows.")
        if struct.calcsize("P") != 8:
            raise ProcessAccessError("Требуется 64-битная сборка Python/приложения.")
        self.pid = pid
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure_api()
        access = PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION
        self.handle = self._kernel32.OpenProcess(access, False, pid)
        if not self.handle:
            code = ctypes.get_last_error()
            raise ProcessAccessError(
                f"Нет доступа к dota2.exe (WinAPI error {code}). "
                "Обход защиты не выполняется."
            )

    def _configure_api(self) -> None:
        self._kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.LPVOID,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self._kernel32.ReadProcessMemory.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL

    def close(self) -> None:
        if getattr(self, "handle", None):
            self._kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "WinProcessMemory":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _read(self, address: int, size: int) -> bytes:
        buffer = (ctypes.c_ubyte * size)()
        read = ctypes.c_size_t()
        ok = self._kernel32.ReadProcessMemory(
            self.handle,
            ctypes.c_void_p(address),
            buffer,
            size,
            ctypes.byref(read),
        )
        if not ok or read.value != size:
            code = ctypes.get_last_error()
            raise MemoryReadError(f"ReadProcessMemory не смог прочитать данные (ошибка {code}).")
        return bytes(buffer)

    def read_uint64(self, address: int) -> int:
        return struct.unpack("<Q", self._read(address, 8))[0]

    def read_int32(self, address: int) -> int:
        return struct.unpack("<i", self._read(address, 4))[0]


class DotaMemoryReader:
    def __init__(self, root_offset: int, lookup_mode: str = "tree_key_6") -> None:
        self.root_offset = root_offset
        self.lookup_mode = lookup_mode

    @staticmethod
    def find_dota_pid() -> int:
        candidates: list[tuple[float, int]] = []
        for process in psutil.process_iter(["pid", "name", "create_time"]):
            try:
                if (process.info.get("name") or "").casefold() == "dota2.exe":
                    candidates.append((float(process.info.get("create_time") or 0), process.pid))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not candidates:
            raise GameNotRunningError("dota2.exe не запущен.")
        return max(candidates)[1]

    @staticmethod
    def find_module_base(pid: int, module_name: str = "client.dll") -> int:
        if os.name != "nt":
            raise ClientModuleNotFoundError("Поиск модулей поддерживается только в Windows.")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
        kernel32.Module32FirstW.restype = wintypes.BOOL
        kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
        kernel32.Module32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        snapshot = kernel32.CreateToolhelp32Snapshot(
            TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid
        )
        if snapshot == INVALID_HANDLE_VALUE:
            code = ctypes.get_last_error()
            raise ProcessAccessError(f"Не удалось перечислить модули dota2.exe (ошибка {code}).")
        try:
            entry = MODULEENTRY32W()
            entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
            ok = kernel32.Module32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                if entry.szModule.casefold() == module_name.casefold():
                    address = ctypes.cast(entry.modBaseAddr, ctypes.c_void_p).value
                    if address:
                        return int(address)
                ok = kernel32.Module32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        raise ClientModuleNotFoundError("client.dll ещё не загружен в dota2.exe.")

    def read(self) -> MMRReading:
        if self.lookup_mode != "tree_key_6":
            raise UnsupportedLookupModeError(
                "Поддерживается только lookup_mode='tree_key_6'."
            )
        pid = self.find_dota_pid()
        module_base = self.find_module_base(pid)
        with WinProcessMemory(pid) as memory:
            result = read_compared_mmr(memory, module_base, self.root_offset)
        LOGGER.debug(
            "MMR read completed for pid=%d via tree node=%d",
            pid,
            result.primary.node_index,
        )
        return MMRReading(pid=pid, mmr=result.primary.mmr)


def platform_is_supported() -> bool:
    return sys.platform == "win32" and struct.calcsize("P") == 8
