from __future__ import annotations

import json
import logging
import secrets
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from steam_accounts import find_dota_path, steam_id64_to_account_id


LOGGER = logging.getLogger(__name__)
GSI_PORT = 32145


@dataclass(frozen=True, slots=True)
class CurrentHero:
    account_id: int
    hero_id: int | None
    state: str
    source: str = "gsi"


def _account_id(raw: object) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 < raw <= 0xFFFFFFFF:
        return raw
    if (isinstance(raw, int) and not isinstance(raw, bool)) or (
        isinstance(raw, str) and raw.isdigit()
    ):
        value = int(raw)
        if 0 < value <= 0xFFFFFFFF:
            return value
        try:
            return steam_id64_to_account_id(value)
        except ValueError:
            return None
    return None


def _records(block: object, path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], dict]]:
    if not isinstance(block, dict):
        return []
    if any(key in block for key in ("steamid", "accountid", "account_id")):
        return [(path, block)]
    result: list[tuple[tuple[str, ...], dict]] = []
    for key, value in block.items():
        if isinstance(value, dict):
            result.extend(_records(value, (*path, str(key))))
    return result


def _hero_records(block: object, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], dict]:
    if not isinstance(block, dict):
        return {}
    if "id" in block or "name" in block:
        return {path: block}
    result: dict[tuple[str, ...], dict] = {}
    for key, value in block.items():
        if isinstance(value, dict):
            result.update(_hero_records(value, (*path, str(key))))
    return result


def parse_gsi_heroes(payload: object) -> dict[int, CurrentHero]:
    """Map only identities explicitly paired by GSI; never infer from list order."""
    if not isinstance(payload, dict):
        return {}
    players = _records(payload.get("player"))
    heroes = _hero_records(payload.get("hero"))
    result: dict[int, CurrentHero] = {}
    for path, player in players:
        account = _account_id(
            player.get("accountid") or player.get("account_id") or player.get("steamid")
        )
        if account is None:
            continue
        hero = heroes.get(path)
        if hero is None and len(players) == 1 and len(heroes) == 1:
            hero = next(iter(heroes.values()))
        if hero is None:
            result[account] = CurrentHero(account, None, "unknown")
            continue
        hero_id = hero.get("id")
        if isinstance(hero_id, int) and not isinstance(hero_id, bool) and hero_id > 0:
            result[account] = CurrentHero(account, hero_id, "confirmed")
        elif hero_id == 0 or hero.get("name") in {"", None}:
            result[account] = CurrentHero(account, None, "not_picked")
        else:
            result[account] = CurrentHero(account, None, "unknown")
    return result


def install_gsi_config(token: str, dota_path: Path | None = None) -> Path:
    dota = dota_path or find_dota_path()
    if dota is None:
        raise OSError("Папка Dota 2 не найдена через библиотеки Steam.")
    directory = dota / "game" / "dota" / "cfg" / "gamestate_integration"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "gamestate_integration_dotammrtracker.cfg"
    body = f'''"DotaMMRTracker"
{{
    "uri" "http://127.0.0.1:{GSI_PORT}/"
    "timeout" "5.0"
    "buffer" "0.2"
    "throttle" "0.2"
    "heartbeat" "30.0"
    "auth" {{ "token" "{token}" }}
    "data"
    {{
        "provider" "1"
        "map" "1"
        "player" "1"
        "hero" "1"
        "draft" "1"
        "minimap" "1"
    }}
}}
'''
    if not target.is_file() or target.read_text(encoding="utf-8", errors="replace") != body:
        temporary = target.with_suffix(".tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(target)
    return target


class GSIServer:
    def __init__(self, callback: Callable[[dict[int, CurrentHero]], None], token: str | None = None) -> None:
        self.callback = callback
        self.token = token or secrets.token_urlsafe(24)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
                try:
                    length = min(int(self.headers.get("Content-Length", "0")), 2_000_000)
                    payload = json.loads(self.rfile.read(length))
                    auth = payload.get("auth") if isinstance(payload, dict) else None
                    if not isinstance(auth, dict) or auth.get("token") != owner.token:
                        self.send_response(403)
                        self.end_headers()
                        return
                    owner.callback(parse_gsi_heroes(payload))
                    self.send_response(200)
                    self.end_headers()
                except (ValueError, json.JSONDecodeError):
                    self.send_response(400)
                    self.end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", GSI_PORT), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="dota-gsi", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None
