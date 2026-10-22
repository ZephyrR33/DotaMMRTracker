from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


STEAM_ID64_BASE = 76561197960265728
MAX_ACCOUNT_ID = 2**32 - 1


class SteamDiscoveryError(RuntimeError):
    """Steam installation or login metadata could not be discovered."""


@dataclass(frozen=True, slots=True)
class SteamAccount:
    steam_id64: str
    account_id: int
    account_name: str
    persona_name: str
    most_recent: bool
    timestamp: int

    @property
    def display_name(self) -> str:
        return self.persona_name or self.account_name or self.steam_id64


def steam_id64_to_account_id(value: str | int) -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError("SteamID64 должен содержать только цифры.")
    steam_id = int(text)
    account_id = steam_id - STEAM_ID64_BASE
    if not 0 < account_id <= MAX_ACCOUNT_ID:
        raise ValueError("SteamID64 находится вне допустимого диапазона.")
    return account_id


def account_id_to_steam_id64(value: int) -> str:
    if isinstance(value, bool) or not 0 < value <= MAX_ACCOUNT_ID:
        raise ValueError("Account ID находится вне допустимого диапазона.")
    return str(STEAM_ID64_BASE + value)


def find_steam_path() -> Path | None:
    """Find Steam without reading account secrets or authentication files."""
    candidates: list[Path] = []
    if os.name == "nt":
        try:
            import winreg

            for hive, key_name, field in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ):
                try:
                    with winreg.OpenKey(hive, key_name) as key:
                        candidates.append(Path(winreg.QueryValueEx(key, field)[0]))
                except OSError:
                    continue
        except ImportError:
            pass
    for variable in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / "Steam")
    for path in candidates:
        if (path / "config" / "loginusers.vdf").is_file():
            return path
    return None


def find_dota_path(steam_path: Path | None = None) -> Path | None:
    """Locate app 570 using Steam library metadata without reading credentials."""
    root = steam_path or find_steam_path()
    if root is None:
        return None
    libraries = [root]
    metadata = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = metadata.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for raw in re.findall(r'"path"\s+"([^"]+)"', text, flags=re.IGNORECASE):
        path = Path(raw.replace(r"\\", "\\"))
        if path not in libraries:
            libraries.append(path)
    for library in libraries:
        steamapps = library / "steamapps"
        dota = steamapps / "common" / "dota 2 beta"
        if (steamapps / "appmanifest_570.acf").is_file() and dota.is_dir():
            return dota
    return None


_TOKEN = re.compile(r'"((?:\\.|[^"\\])*)"|([{}])')


def _parse_vdf(text: str) -> dict[str, object]:
    tokens: list[str] = []
    for match in _TOKEN.finditer(text):
        quoted, brace = match.groups()
        tokens.append(quoted.replace(r'\"', '"').replace(r'\\', '\\') if quoted is not None else brace)

    def parse_object(index: int) -> tuple[dict[str, object], int]:
        result: dict[str, object] = {}
        while index < len(tokens):
            token = tokens[index]
            if token == "}":
                return result, index + 1
            if token == "{":
                raise SteamDiscoveryError("Некорректная структура loginusers.vdf.")
            key = token
            index += 1
            if index >= len(tokens):
                raise SteamDiscoveryError("Незавершённый loginusers.vdf.")
            if tokens[index] == "{":
                value, index = parse_object(index + 1)
            else:
                value = tokens[index]
                index += 1
            result[key] = value
        return result, index

    parsed, _ = parse_object(0)
    return parsed


def parse_loginusers_vdf(text: str) -> list[SteamAccount]:
    parsed = _parse_vdf(text)
    users = parsed.get("users") or parsed.get("Users")
    if not isinstance(users, dict):
        return []
    accounts: list[SteamAccount] = []
    for steam_id64, raw in users.items():
        if not isinstance(raw, dict):
            continue
        try:
            account_id = steam_id64_to_account_id(steam_id64)
        except ValueError:
            continue
        most_recent = str(raw.get("MostRecent", "0")) == "1"
        try:
            timestamp = max(0, int(str(raw.get("Timestamp", "0"))))
        except ValueError:
            timestamp = 0
        accounts.append(
            SteamAccount(
                steam_id64=str(steam_id64),
                account_id=account_id,
                account_name=str(raw.get("AccountName", "")),
                persona_name=str(raw.get("PersonaName", "")),
                most_recent=most_recent,
                timestamp=timestamp,
            )
        )
    return sorted(accounts, key=lambda item: (item.most_recent, item.timestamp), reverse=True)


def discover_steam_accounts(steam_path: Path | None = None) -> list[SteamAccount]:
    path = steam_path or find_steam_path()
    if path is None:
        return []
    loginusers = path / "config" / "loginusers.vdf"
    try:
        return parse_loginusers_vdf(loginusers.read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise SteamDiscoveryError("Не удалось прочитать Steam config/loginusers.vdf.") from exc
