from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

from models import MatchRecord, PlayerProfile, PlayerPublicData, PopularHero


MAX_STORED_MATCHES = 20
MAX_STORED_MMR_CHANGES = 20
SCHEMA_VERSION = 6


@dataclass(frozen=True, slots=True)
class MMRChange:
    id: int | None
    timestamp: str
    old_mmr: int
    new_mmr: int
    delta: int
    account_id: int | None = None


@dataclass(frozen=True, slots=True)
class MMRMatchLink:
    change_id: int
    account_id: int
    status: str
    match_id: int | None
    baseline_match_id: int | None
    reason: str
    last_attempt_at: str | None


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        had_existing_database = path.exists() and path.stat().st_size > 0
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self.migration_backup_path: Path | None = None
        if had_existing_database:
            self.migration_backup_path = self._backup_before_migration()
        with self._lock, self._connection:
            self._connection.execute("PRAGMA foreign_keys=ON")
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

    def _backup_before_migration(self) -> Path | None:
        """Create one consistent SQLite backup before the v6 destructive trim."""
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version >= SCHEMA_VERSION:
            return None
        backup = self.path.with_name(f"{self.path.stem}.pre-v{SCHEMA_VERSION}.bak{self.path.suffix}")
        if not backup.exists():
            destination = sqlite3.connect(backup)
            try:
                self._connection.backup(destination)
            finally:
                destination.close()
        return backup

    def _columns(self, table: str) -> set[str]:
        rows = self._connection.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(row["name"]) for row in rows}

    def _migrate(self) -> None:
        """Migrate safely, then enforce the per-account retention contract."""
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
                source TEXT NOT NULL DEFAULT 'OpenDota',
                synced_at TEXT NOT NULL,
                PRIMARY KEY(account_id, match_id)
            )
            """
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_matches_account_time "
            "ON matches(account_id, start_time DESC)"
        )
        if "source" not in self._columns("matches"):
            self._connection.execute(
                "ALTER TABLE matches ADD COLUMN source TEXT NOT NULL DEFAULT 'OpenDota'"
            )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS mmr_match_links (
                change_id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                match_id INTEGER,
                baseline_match_id INTEGER,
                reason TEXT NOT NULL DEFAULT '',
                last_attempt_at TEXT,
                FOREIGN KEY(change_id) REFERENCES mmr_history(id),
                UNIQUE(account_id, match_id)
            )
            """
        )
        self._connection.execute(
            """
            INSERT OR IGNORE INTO mmr_match_links(change_id, account_id, status, reason)
            SELECT id, account_id, 'pending', 'Ожидается синхронизация OpenDota'
            FROM mmr_history WHERE account_id IS NOT NULL
            """
        )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS player_public_cache (
                account_id INTEGER PRIMARY KEY,
                profile_json TEXT NOT NULL,
                heroes_json TEXT NOT NULL,
                profile_fetched_at TEXT NOT NULL,
                heroes_fetched_at TEXT NOT NULL
            )
            """
        )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                account_id INTEGER,
                level TEXT NOT NULL,
                event TEXT NOT NULL,
                message TEXT NOT NULL
            )
            """
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_log_time ON sync_log(timestamp DESC)"
        )
        self._connection.execute(
            "DELETE FROM mmr_match_links WHERE change_id NOT IN (SELECT id FROM mmr_history)"
        )
        self._connection.execute(
            """
            UPDATE mmr_match_links
            SET status = 'unavailable', match_id = NULL,
                reason = 'Данные матча больше не хранятся локально'
            WHERE match_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM matches m
                WHERE m.account_id = mmr_match_links.account_id
                  AND m.match_id = mmr_match_links.match_id
            )
            """
        )
        self._prune_all_locked()
        integrity = str(self._connection.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.casefold() != "ok":
            raise sqlite3.DatabaseError(f"SQLite integrity_check: {integrity}")
        foreign_key_error = self._connection.execute("PRAGMA foreign_key_check").fetchone()
        if foreign_key_error is not None:
            raise sqlite3.DatabaseError(f"SQLite foreign_key_check: {tuple(foreign_key_error)}")
        self._connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _set_state_locked(self, key: str, value: str) -> None:
        self._connection.execute(
            """
            INSERT INTO app_state(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def _prune_matches_locked(self, account_id: int) -> int:
        stale = self._connection.execute(
            """
            SELECT match_id FROM matches WHERE account_id = ?
            ORDER BY start_time DESC, match_id DESC
            LIMIT -1 OFFSET ?
            """,
            (account_id, MAX_STORED_MATCHES),
        ).fetchall()
        match_ids = [int(row["match_id"]) for row in stale]
        if not match_ids:
            return 0
        placeholders = ",".join("?" for _ in match_ids)
        params = (account_id, *match_ids)
        self._connection.execute(
            f"""
            UPDATE mmr_match_links
            SET status = 'unavailable', match_id = NULL,
                reason = 'Данные матча больше не хранятся локально'
            WHERE account_id = ? AND match_id IN ({placeholders})
            """,
            params,
        )
        self._connection.execute(
            f"DELETE FROM matches WHERE account_id = ? AND match_id IN ({placeholders})",
            params,
        )
        self._set_state_locked(f"matches_truncated:{account_id}", "1")
        return len(match_ids)

    def _prune_mmr_locked(self, account_id: int | None) -> int:
        predicate = "account_id IS NULL" if account_id is None else "account_id = ?"
        params: tuple[int, ...] = () if account_id is None else (account_id,)
        stale = self._connection.execute(
            f"""
            SELECT id FROM mmr_history WHERE {predicate}
            ORDER BY timestamp DESC, id DESC
            LIMIT -1 OFFSET ?
            """,
            (*params, MAX_STORED_MMR_CHANGES),
        ).fetchall()
        ids = [int(row["id"]) for row in stale]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        self._connection.execute(
            f"DELETE FROM mmr_match_links WHERE change_id IN ({placeholders})", ids
        )
        self._connection.execute(
            f"DELETE FROM mmr_history WHERE id IN ({placeholders})", ids
        )
        suffix = "legacy" if account_id is None else str(account_id)
        self._set_state_locked(f"mmr_history_truncated:{suffix}", "1")
        return len(ids)

    def _prune_all_locked(self) -> None:
        accounts = self._connection.execute(
            "SELECT DISTINCT account_id FROM matches"
        ).fetchall()
        for row in accounts:
            self._prune_matches_locked(int(row["account_id"]))
        mmr_accounts = self._connection.execute(
            "SELECT DISTINCT account_id FROM mmr_history"
        ).fetchall()
        for row in mmr_accounts:
            value = row["account_id"]
            self._prune_mmr_locked(None if value is None else int(value))

    def _latest_match_id_locked(self, account_id: int | None) -> int | None:
        if account_id is None:
            return None
        row = self._connection.execute(
            "SELECT match_id FROM matches WHERE account_id = ? "
            "ORDER BY start_time DESC, match_id DESC LIMIT 1",
            (account_id,),
        ).fetchone()
        return int(row["match_id"]) if row else None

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
            self._set_state_locked(key, value)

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
            existing = self._connection.execute(
                """
                SELECT id, timestamp, old_mmr, new_mmr, delta, account_id
                FROM mmr_history
                WHERE timestamp = ? AND old_mmr = ? AND new_mmr = ?
                  AND account_id IS ?
                LIMIT 1
                """,
                (change.timestamp, old_mmr, new_mmr, account_id),
            ).fetchone()
            if existing:
                return MMRChange(**dict(existing))
            cursor = self._connection.execute(
                """
                INSERT INTO mmr_history(timestamp, old_mmr, new_mmr, delta, account_id)
                VALUES(?, ?, ?, ?, ?)
                """,
                (change.timestamp, change.old_mmr, change.new_mmr, change.delta, account_id),
            )
            if account_id is not None:
                self._connection.execute(
                    """
                    INSERT INTO mmr_match_links(
                        change_id, account_id, status, baseline_match_id, reason
                    ) VALUES(?, ?, 'pending', ?, 'Ожидается новый матч OpenDota')
                    """,
                    (int(cursor.lastrowid), account_id, self._latest_match_id_locked(account_id)),
                )
            self._prune_mmr_locked(account_id)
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
            existing = self._connection.execute(
                """
                SELECT id, timestamp, old_mmr, new_mmr, delta, account_id
                FROM mmr_history
                WHERE timestamp = ? AND old_mmr = ? AND new_mmr = ?
                  AND account_id IS ?
                LIMIT 1
                """,
                (stamp, old_mmr, new_mmr, account_id),
            ).fetchone()
            if existing:
                self._set_state_locked(
                    self._account_state_key("last_mmr", account_id), str(new_mmr)
                )
                return MMRChange(**dict(existing))
            cursor = self._connection.execute(
                """
                INSERT INTO mmr_history(timestamp, old_mmr, new_mmr, delta, account_id)
                VALUES(?, ?, ?, ?, ?)
                """,
                (stamp, old_mmr, new_mmr, delta, account_id),
            )
            if account_id is not None:
                self._connection.execute(
                    """
                    INSERT INTO mmr_match_links(
                        change_id, account_id, status, baseline_match_id, reason
                    ) VALUES(?, ?, 'pending', ?, 'Ожидается новый матч OpenDota')
                    """,
                    (int(cursor.lastrowid), account_id, self._latest_match_id_locked(account_id)),
                )
            self._set_state_locked(
                self._account_state_key("last_mmr", account_id), str(new_mmr)
            )
            self._prune_mmr_locked(account_id)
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

    def mmr_history_is_complete_since(
        self, account_id: int, start: datetime | None
    ) -> bool:
        """Whether retained events cover a requested period (None means all time)."""
        if self.get_state(f"mmr_history_truncated:{account_id}") != "1":
            return True
        if start is None:
            return False
        with self._lock:
            row = self._connection.execute(
                "SELECT MIN(timestamp) AS oldest FROM mmr_history WHERE account_id = ?",
                (account_id,),
            ).fetchone()
        if not row or row["oldest"] is None:
            return False
        oldest = datetime.fromisoformat(str(row["oldest"])).astimezone(timezone.utc)
        return oldest <= start.astimezone(timezone.utc)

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
                    game_mode, raw_json, source, synced_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, match_id) DO UPDATE SET
                    hero_id=excluded.hero_id, start_time=excluded.start_time,
                    duration=excluded.duration, player_slot=excluded.player_slot,
                    radiant_win=excluded.radiant_win, won=excluded.won,
                    kills=excluded.kills, deaths=excluded.deaths, assists=excluded.assists,
                    gpm=excluded.gpm, xpm=excluded.xpm, lobby_type=excluded.lobby_type,
                    game_mode=excluded.game_mode, raw_json=excluded.raw_json,
                    source=excluded.source,
                    synced_at=excluded.synced_at
                """,
                [
                    (
                        row.account_id, row.match_id, row.hero_id, row.start_time,
                        row.duration, row.player_slot, row.radiant_win, row.won,
                        row.kills, row.deaths, row.assists, row.gpm, row.xpm,
                        row.lobby_type, row.game_mode, row.raw_json, row.source, stamp,
                    )
                    for row in matches
                ],
            )
            for account_id in {row.account_id for row in matches}:
                self._prune_matches_locked(account_id)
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
                       lobby_type, game_mode, raw_json, source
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

    def get_match(self, account_id: int, match_id: int) -> MatchRecord | None:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT account_id, match_id, hero_id, start_time, duration, player_slot,
                       radiant_win, won, kills, deaths, assists, gpm, xpm,
                       lobby_type, game_mode, raw_json, source
                FROM matches WHERE account_id = ? AND match_id = ?
                """,
                (account_id, match_id),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        for key in ("radiant_win", "won"):
            data[key] = None if data[key] is None else bool(data[key])
        return MatchRecord(**data)

    def linked_match_ids(self, account_id: int) -> set[int]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT match_id FROM mmr_match_links "
                "WHERE account_id = ? AND status = 'linked' AND match_id IS NOT NULL",
                (account_id,),
            ).fetchall()
        return {int(row["match_id"]) for row in rows}

    def change_match_links(self, account_id: int) -> dict[int, tuple[str, int | None]]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT change_id, status, match_id FROM mmr_match_links
                WHERE account_id = ?
                """,
                (account_id,),
            ).fetchall()
        return {
            int(row["change_id"]): (
                str(row["status"]),
                None if row["match_id"] is None else int(row["match_id"]),
            )
            for row in rows
        }

    def pending_mmr_links(self, account_id: int) -> list[tuple[MMRChange, MMRMatchLink]]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT h.id, h.timestamp, h.old_mmr, h.new_mmr, h.delta, h.account_id,
                       l.status, l.match_id, l.baseline_match_id, l.reason, l.last_attempt_at
                FROM mmr_history h JOIN mmr_match_links l ON l.change_id = h.id
                WHERE h.account_id = ? AND l.status = 'pending'
                ORDER BY h.timestamp, h.id
                """,
                (account_id,),
            ).fetchall()
        result: list[tuple[MMRChange, MMRMatchLink]] = []
        for row in rows:
            change = MMRChange(
                row["id"], row["timestamp"], row["old_mmr"], row["new_mmr"],
                row["delta"], row["account_id"],
            )
            link = MMRMatchLink(
                row["id"], row["account_id"], row["status"], row["match_id"],
                row["baseline_match_id"], row["reason"], row["last_attempt_at"],
            )
            result.append((change, link))
        return result

    def update_mmr_link(
        self,
        change_id: int,
        *,
        status: str,
        reason: str,
        match_id: int | None = None,
    ) -> None:
        if status not in {"pending", "ambiguous", "linked", "unavailable"}:
            raise ValueError("Некорректный статус связи MMR.")
        stamp = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connection:
            self._connection.execute(
                """
                UPDATE mmr_match_links
                SET status = ?, reason = ?, match_id = ?, last_attempt_at = ?
                WHERE change_id = ?
                """,
                (status, reason, match_id, stamp, change_id),
            )

    def linked_mmr_for_match(self, account_id: int, match_id: int) -> MMRChange | None:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT h.id, h.timestamp, h.old_mmr, h.new_mmr, h.delta, h.account_id
                FROM mmr_history h JOIN mmr_match_links l ON l.change_id = h.id
                WHERE l.account_id = ? AND l.match_id = ? AND l.status = 'linked'
                """,
                (account_id, match_id),
            ).fetchone()
        return MMRChange(**dict(row)) if row else None

    def mmr_link_summary(self, account_id: int) -> tuple[int, int]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT status, COUNT(*) AS count FROM mmr_match_links
                WHERE account_id = ? GROUP BY status
                """,
                (account_id,),
            ).fetchall()
        counts = {str(row["status"]): int(row["count"]) for row in rows}
        return counts.get("pending", 0), counts.get("ambiguous", 0)

    def add_sync_log(
        self, account_id: int | None, event: str, message: str, level: str = "INFO"
    ) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO sync_log(timestamp, account_id, level, event, message) "
                "VALUES(?, ?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), account_id, level, event, message),
            )

    def list_sync_log(self, limit: int = 100) -> list[dict[str, object]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT timestamp, account_id, level, event, message "
                "FROM sync_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_player_public_data(self, data: PlayerPublicData) -> None:
        stamp = datetime.now(timezone.utc).isoformat()
        profile = {
            "account_id": data.profile.account_id,
            "personaname": data.profile.personaname,
            "avatar_url": data.profile.avatar_url,
            "rank_tier": data.profile.rank_tier,
            "leaderboard_rank": data.profile.leaderboard_rank,
            "profile_available": data.profile.profile_available,
        }
        heroes = [
            {"hero_id": row.hero_id, "games": row.games, "wins": row.wins}
            for row in data.popular_heroes[:2]
        ]
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO player_public_cache(
                    account_id, profile_json, heroes_json,
                    profile_fetched_at, heroes_fetched_at
                ) VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    profile_json=excluded.profile_json,
                    heroes_json=excluded.heroes_json,
                    profile_fetched_at=excluded.profile_fetched_at,
                    heroes_fetched_at=excluded.heroes_fetched_at
                """,
                (
                    data.profile.account_id,
                    json.dumps(profile, ensure_ascii=False),
                    json.dumps(heroes, ensure_ascii=False),
                    stamp,
                    stamp,
                ),
            )

    def load_player_public_data(
        self, account_id: int
    ) -> tuple[PlayerPublicData, datetime] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT profile_json, heroes_json, profile_fetched_at "
                "FROM player_public_cache WHERE account_id = ?",
                (account_id,),
            ).fetchone()
        if not row:
            return None
        try:
            profile = PlayerProfile(**json.loads(row["profile_json"]))
            heroes = tuple(PopularHero(**item) for item in json.loads(row["heroes_json"]))[:2]
            fetched = datetime.fromisoformat(row["profile_fetched_at"]).astimezone(timezone.utc)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        return PlayerPublicData(profile, heroes), fetched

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
            self._connection.execute(
                """
                INSERT OR IGNORE INTO mmr_match_links(change_id, account_id, status, reason)
                SELECT id, ?, 'pending', 'Ожидается синхронизация OpenDota'
                FROM mmr_history WHERE account_id = ?
                """,
                (account_id, account_id),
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
            self._prune_mmr_locked(account_id)
        return int(cursor.rowcount)
