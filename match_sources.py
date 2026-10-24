from __future__ import annotations

from dataclasses import replace
from typing import Protocol

from opendota_service import OpenDotaService, SyncResult
from storage import Storage


class MatchSource(Protocol):
    name: str
    is_cache: bool

    def fetch(self, account_id: int, limit: int) -> SyncResult: ...


class OpenDotaMatchSource:
    name = "OpenDota"
    is_cache = False

    def __init__(self, service: OpenDotaService | None = None) -> None:
        self.service = service

    def fetch(self, account_id: int, limit: int) -> SyncResult:
        return (self.service or OpenDotaService()).sync(account_id, limit)


class CachedMatchSource:
    name = "Локальный кеш"
    is_cache = True

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def fetch(self, account_id: int, limit: int) -> SyncResult:
        matches = self.storage.list_matches(account_id, min(20, limit))
        if not matches:
            raise RuntimeError("Локальный кеш матчей пуст")
        return SyncResult(
            account_id,
            matches,
            {},
            recent_count=len(matches),
            history_count=len(matches),
            source_name=self.name,
            cached=True,
            attempted_sources=(self.name,),
        )


class MatchSourceCoordinator:
    """Try permitted sources in order and return a de-duplicated 20-row view."""

    def __init__(self, sources: list[MatchSource]) -> None:
        self.sources = sources

    def sync(self, account_id: int, limit: int = 20) -> SyncResult:
        attempts: list[str] = []
        errors: list[str] = []
        for source in self.sources:
            attempts.append(source.name)
            try:
                result = source.fetch(account_id, min(20, limit))
            except Exception as exc:
                errors.append(f"{source.name}: {str(exc) or 'ошибка'}")
                continue
            unique = {}
            for match in result.matches:
                unique[match.match_id] = match
            matches = sorted(
                unique.values(), key=lambda row: (row.start_time, row.match_id), reverse=True
            )[:20]
            if not matches and not source.is_cache:
                errors.append(f"{source.name}: история пуста")
                continue
            return replace(
                result,
                matches=matches,
                source_name=source.name,
                cached=source.is_cache,
                attempted_sources=tuple(attempts),
                source_errors=tuple(errors),
            )
        raise RuntimeError("; ".join(errors) or "Нет доступных источников матчей")
