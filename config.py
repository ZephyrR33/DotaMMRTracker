from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


APP_NAME = "DotaMMRTracker"


def app_data_dir() -> Path:
    """Return the per-user roaming application directory."""
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".dota_mmr_tracker"


@dataclass(slots=True)
class AppConfig:
    poll_interval_seconds: float = 5.0
    root_offset: int = 0x5BA3BA0
    lookup_mode: str = "tree_key_6"
    min_mmr: int = 0
    max_mmr: int = 20_000
    max_delta_per_event: int = 1_000
    confirmation_reads: int = 2
    notifications_enabled: bool = True
    account_id: int | None = None
    steam_id64: str | None = None
    account_name: str = ""
    auto_detect_steam: bool = True
    match_sync_interval_minutes: int = 10
    launch_with_windows: bool = False
    minimize_to_tray: bool = True
    theme: str = "dark"

    def validate(self) -> None:
        if not 1.0 <= self.poll_interval_seconds <= 300.0:
            raise ValueError("Интервал опроса должен быть от 1 до 300 секунд.")
        if not 0 <= self.root_offset <= 0x7FFFFFFFFFFFFFFF:
            raise ValueError("Смещение client.dll должно быть неотрицательным.")
        if self.lookup_mode != "tree_key_6":
            raise ValueError("Поддерживается только lookup_mode='tree_key_6'.")
        if self.min_mmr < 0 or self.max_mmr <= self.min_mmr:
            raise ValueError("Некорректный допустимый диапазон MMR.")
        if not 1 <= self.max_delta_per_event <= self.max_mmr:
            raise ValueError("Максимальное изменение MMR должно быть положительным.")
        if not 1 <= self.confirmation_reads <= 10:
            raise ValueError("Количество подтверждений должно быть от 1 до 10.")
        if self.account_id is not None and not 0 < self.account_id <= 0xFFFFFFFF:
            raise ValueError("Account ID должен быть положительным 32-битным числом.")
        if self.steam_id64 is not None and not self.steam_id64.isdigit():
            raise ValueError("SteamID64 должен содержать только цифры.")
        if not 1 <= self.match_sync_interval_minutes <= 1440:
            raise ValueError("Интервал синхронизации должен быть от 1 до 1440 минут.")
        if self.theme not in {"dark"}:
            raise ValueError("Поддерживается только тёмная тема.")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppConfig":
        known = {field: raw[field] for field in cls.__dataclass_fields__ if field in raw}
        # Transparently migrate configs created by the diagnostic first-slot build.
        if known.get("lookup_mode") == "first_slot":
            known["lookup_mode"] = "tree_key_6"
        config = cls(**known)
        config.validate()
        return config


class ConfigManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_dir() / "config.json"

    def load(self) -> AppConfig:
        if not self.path.exists():
            config = AppConfig()
            self.save(config)
            return config
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            config = AppConfig.from_dict(raw)
            # Remove credentials/settings belonging to retired integrations.
            if "stratz_api_token" in raw:
                self.save(config)
            return config
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            broken = self.path.with_suffix(".invalid.json")
            try:
                self.path.replace(broken)
            except OSError:
                pass
            config = AppConfig()
            self.save(config)
            return config

    def save(self, config: AppConfig) -> None:
        config.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(asdict(config), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.path)
