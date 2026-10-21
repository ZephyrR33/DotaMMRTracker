from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

from models import MatchRecord


@dataclass(frozen=True, slots=True)
class MMRChange:
    id: int | None
    timestamp: str
    old_mmr: int
    new_mmr: int
    delta: int
    account_id: int | None = None


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        with self._lock, self._connection:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=NORMAL")
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS mmr_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    old_mmr INTEGER NOT NULL,
                    new_mmr INTEGER NOT NULL,
                    delta INTEGER NOT NULL
                )
                """
            )
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            self._migrate()

    def _columns(self, table: str) -> set[str]:
        rows = self._connection.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(row["name"]) for row in rows}

    def _migrate(self) -> None:
        """Apply additive migrations; existing MMR rows remain untouched."""
        if "account_id" not in self._columns("mmr_history"):
            self._connection.execute("ALTER TABLE mmr_history ADD COLUMN account_id INTEGER")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS matches (
                account_id INTEGER NOT NULL,
                match_id INTEGER NOT NULL,
                hero_id INTEGER NOT NULL,
                start_time INTEGER NOT NULL,
                duration INTEGER NOT NULL,
                player_slot INTEGER,
                radiant_win INTEGER,
                won INTEGER,
                kills INTEGER,
                deaths INTEGER,
                assists INTEGER,
                gpm INTEGER,
                xpm INTEGER,
                lobby_type INTEGER,
                game_mode INTEGER,
                raw_json TEXT NOT NULL,
                synced_at TEXT NOT NULL,
                PRIMARY KEY(account_id, match_id)
            )
            """
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_matches_account_time "
            "ON matches(account_id, start_time DESC)"
        )
        self._connection.execute("PRAGMA user_version = 2")

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def get_state(self, key: str) -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM app_state WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_state(self, key: str, value: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO app_state(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    @staticmethod
    def _account_state_key(key: str, account_id: int | None) -> str:
        return f"{key}:{account_id}" if account_id is not None else key

    def get_last_mmr(self, account_id: int | None = None) -> int | None:
        value = self.get_state(self._account_state_key("last_mmr", account_id))
        if (
            value is None
            and account_id is not None
            and self.get_state("legacy_mmr_bound") is None
        ):
            value = self.get_state("last_mmr")
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def set_last_mmr(self, mmr: int, account_id: int | None = None) -> None:
        self.set_state(self._account_state_key("last_mmr", account_id), str(mmr))

    def add_change(
        self,
        old_mmr: int,
        new_mmr: int,
        occurred_at: datetime | None = None,
        account_id: int | None = None,
    ) -> MMRChange:
        stamp = (occurred_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        change = MMRChange(None, stamp, old_mmr, new_mmr, new_mmr - old_mmr, account_id)
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO mmr_history(timestamp, old_mmr, new_mmr, delta, account_id)
                VALUES(?, ?, ?, ?, ?)
                """,
                (change.timestamp, change.old_mmr, change.new_mmr, change.delta, account_id),
            )
        return MMRChange(
            int(cursor.lastrowid), change.timestamp, change.old_mmr, change.new_mmr,
            change.delta, account_id
        )

    def commit_change(
        self,
        old_mmr: int,
        new_mmr: int,
        occurred_at: datetime | None = None,
        account_id: int | None = None,
    ) -> MMRChange:
        """Persist history and the new baseline in one transaction."""
        stamp = (occurred_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        delta = new_mmr - old_mmr
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO mmr_history(timestamp, old_mmr, new_mmr, delta, account_id)
                VALUES(?, ?, ?, ?, ?)
                """,
                (stamp, old_mmr, new_mmr, delta, account_id),
            )
            key = self._account_state_key("last_mmr", account_id)
            self._connection.execute(
                """
                INSERT INTO app_state(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(new_mmr)),
            )
        return MMRChange(int(cursor.lastrowid), stamp, old_mmr, new_mmr, delta, account_id)

    def list_changes(self, limit: int = 1000, account_id: int | None = None) -> list[MMRChange]:
        where = "WHERE account_id = ?" if account_id is not None else ""
        params: tuple[int, ...] = (account_id, limit) if account_id is not None else (limit,)
        with self._lock:
            rows = self._connection.execute(
                f"""
                SELECT id, timestamp, old_mmr, new_mmr, delta, account_id
                FROM mmr_history {where} ORDER BY timestamp DESC, id DESC LIMIT ?
                """,
                params,
            ).fetchall()
        return [MMRChange(**dict(row)) for row in rows]

    def latest_change(self, account_id: int | None = None) -> MMRChange | None:
        changes = self.list_changes(limit=1, account_id=account_id)
        return changes[0] if changes else None

    def sum_between(self, start: datetime, end: datetime) -> int:
        start_utc = start.astimezone(timezone.utc).isoformat()
        end_utc = end.astimezone(timezone.utc).isoformat()
        with self._lock:
            row = self._connection.execute(
                """
                SELECT COALESCE(SUM(delta), 0) AS total FROM mmr_history
                WHERE timestamp >= ? AND timestamp < ?
                """,
                (start_utc, end_utc),
            ).fetchone()
        return int(row["total"])

    def daily_total(self, day: date, tzinfo=None) -> int:
        tzinfo = tzinfo or datetime.now().astimezone().tzinfo
        start = datetime.combine(day, time.min, tzinfo=tzinfo)
        end = datetime.combine(day.fromordinal(day.toordinal() + 1), time.min, tzinfo=tzinfo)
        return self.sum_between(start, end)

    def count(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) AS count FROM mmr_history").fetchone()
        return int(row["count"])

    def upsert_matches(self, matches: list[MatchRecord]) -> int:
        if not matches:
            return 0
        stamp = datetime.now(timezone.utc).isoformat()
        before = self._connection.total_changes
        with self._lock, self._connection:
            self._connection.executemany(
                """
                INSERT INTO matches(
                    account_id, match_id, hero_id, start_time, duration, player_slot,
                    radiant_win, won, kills, deaths, assists, gpm, xpm, lobby_type,
                    game_mode, raw_json, synced_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, match_id) DO UPDATE SET
                    hero_id=excluded.hero_id, start_time=excluded.start_time,
                    duration=excluded.duration, player_slot=excluded.player_slot,
                    radiant_win=excluded.radiant_win, won=excluded.won,
                    kills=excluded.kills, deaths=excluded.deaths, assists=excluded.assists,
                    gpm=excluded.gpm, xpm=excluded.xpm, lobby_type=excluded.lobby_type,
                    game_mode=excluded.game_mode, raw_json=excluded.raw_json,
                    synced_at=excluded.synced_at
                """,
                [
                    (
                        row.account_id, row.match_id, row.hero_id, row.start_time,
                        row.duration, row.player_slot, row.radiant_win, row.won,
                        row.kills, row.deaths, row.assists, row.gpm, row.xpm,
                        row.lobby_type, row.game_mode, row.raw_json, stamp,
                    )
                    for row in matches
                ],
            )
        return self._connection.total_changes - before

    def list_matches(
        self, account_id: int, limit: int = 20, ranked_only: bool = False
    ) -> list[MatchRecord]:
        ranked = "AND lobby_type = 7" if ranked_only else ""
        with self._lock:
            rows = self._connection.execute(
                f"""
                SELECT account_id, match_id, hero_id, start_time, duration, player_slot,
                       radiant_win, won, kills, deaths, assists, gpm, xpm,
                       lobby_type, game_mode, raw_json
                FROM matches WHERE account_id = ? {ranked}
                ORDER BY start_time DESC, match_id DESC LIMIT ?
                """,
                (account_id, limit),
            ).fetchall()
        result: list[MatchRecord] = []
        for row in rows:
            data = dict(row)
            for key in ("radiant_win", "won"):
                data[key] = None if data[key] is None else bool(data[key])
            result.append(MatchRecord(**data))
        return result

    def match_count(self, account_id: int) -> int:
        with self._lock:
            row = self._connection.execute(
                "SELECT COUNT(*) AS count FROM matches WHERE account_id = ?", (account_id,)
            ).fetchone()
        return int(row["count"])

    def schema_version(self) -> int:
        with self._lock:
            row = self._connection.execute("PRAGMA user_version").fetchone()
        return int(row[0])

    def bind_legacy_mmr_history(self, account_id: int) -> int:
        """Attach pre-2.0 unscoped rows once, preserving every original event."""
        marker = self.get_state("legacy_mmr_bound")
        if marker is not None:
            return 0
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE mmr_history SET account_id = ? WHERE account_id IS NULL", (account_id,)
            )
            legacy = self.get_state("last_mmr")
            if legacy is not None and self.get_state(f"last_mmr:{account_id}") is None:
                self._connection.execute(
                    "INSERT INTO app_state(key, value) VALUES(?, ?)",
                    (f"last_mmr:{account_id}", legacy),
                )
            self._connection.execute(
                "INSERT INTO app_state(key, value) VALUES('legacy_mmr_bound', ?)",
                (str(account_id),),
            )
        return int(cursor.rowcount)
