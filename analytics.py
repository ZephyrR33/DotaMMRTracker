from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable

from models import MatchRecord
from storage import MMRChange


@dataclass(frozen=True, slots=True)
class WinrateSummary:
    played: int
    wins: int
    losses: int
    unknown: int
    winrate: float | None
    streak: int


@dataclass(frozen=True, slots=True)
class MMRPeriodSummary:
    today: int
    yesterday: int
    last_7_days: int
    calendar_week: int
    last_30_days: int
    calendar_month: int
    all_time: int
    maximum: int | None
    minimum: int | None
    changes: int


@dataclass(frozen=True, slots=True)
class HeroSummary:
    hero_id: int
    matches: int
    wins: int
    losses: int
    winrate: float | None
    average_kda: float | None
    average_gpm: float | None
    average_xpm: float | None
    confirmed_mmr: int | None = None


def summarize_winrate(matches: Iterable[MatchRecord]) -> WinrateSummary:
    rows = list(matches)
    wins = sum(row.won is True for row in rows)
    losses = sum(row.won is False for row in rows)
    counted = wins + losses
    streak = 0
    for row in rows:
        if row.won is None:
            continue
        direction = 1 if row.won else -1
        if streak and (streak > 0) != (direction > 0):
            break
        streak += direction
    return WinrateSummary(
        played=counted,
        wins=wins,
        losses=losses,
        unknown=len(rows) - counted,
        winrate=round(wins / counted * 100, 1) if counted else None,
        streak=streak,
    )


def _local_timestamp(change: MMRChange, tzinfo) -> datetime:
    return datetime.fromisoformat(change.timestamp).astimezone(tzinfo)


def summarize_mmr_periods(
    changes: Iterable[MMRChange], current_mmr: int | None, now: datetime | None = None
) -> MMRPeriodSummary:
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        raise ValueError("now должен содержать часовой пояс.")
    rows = list(changes)
    local = [(_local_timestamp(row, now.tzinfo), row) for row in rows]
    today_start = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
    yesterday_start = today_start - timedelta(days=1)
    week_start = today_start - timedelta(days=today_start.weekday())
    month_start = datetime.combine(date(now.year, now.month, 1), time.min, tzinfo=now.tzinfo)

    def total(start: datetime, end: datetime | None = None) -> int:
        return sum(row.delta for stamp, row in local if stamp >= start and (end is None or stamp < end))

    values: list[int] = []
    for row in rows:
        values.extend((row.old_mmr, row.new_mmr))
    if current_mmr is not None:
        values.append(current_mmr)
    return MMRPeriodSummary(
        today=total(today_start),
        yesterday=total(yesterday_start, today_start),
        last_7_days=total(now - timedelta(days=7)),
        calendar_week=total(week_start),
        last_30_days=total(now - timedelta(days=30)),
        calendar_month=total(month_start),
        all_time=sum(row.delta for row in rows),
        maximum=max(values) if values else None,
        minimum=min(values) if values else None,
        changes=len(rows),
    )


def summarize_heroes(matches: Iterable[MatchRecord]) -> list[HeroSummary]:
    grouped: dict[int, list[MatchRecord]] = {}
    for row in matches:
        grouped.setdefault(row.hero_id, []).append(row)
    result: list[HeroSummary] = []
    for hero_id, rows in grouped.items():
        wins = sum(row.won is True for row in rows)
        losses = sum(row.won is False for row in rows)
        counted = wins + losses
        kdas = [row.kda for row in rows if row.kda is not None]
        gpms = [row.gpm for row in rows if row.gpm is not None]
        xpms = [row.xpm for row in rows if row.xpm is not None]
        result.append(
            HeroSummary(
                hero_id=hero_id,
                matches=len(rows),
                wins=wins,
                losses=losses,
                winrate=round(wins / counted * 100, 1) if counted else None,
                average_kda=round(sum(kdas) / len(kdas), 2) if kdas else None,
                average_gpm=round(sum(gpms) / len(gpms), 1) if gpms else None,
                average_xpm=round(sum(xpms) / len(xpms), 1) if xpms else None,
            )
        )
    return sorted(result, key=lambda item: (item.matches, item.winrate or -1), reverse=True)
