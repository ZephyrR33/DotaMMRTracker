from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from storage import Storage


LOGGER = logging.getLogger(__name__)
MAX_LOOKBACK = timedelta(hours=8)
OBSERVATION_GRACE = timedelta(minutes=20)


@dataclass(frozen=True, slots=True)
class LinkOutcome:
    change_id: int
    status: str
    match_id: int | None
    reason: str


def reconcile_mmr_changes(storage: Storage, account_id: int) -> list[LinkOutcome]:
    """Link only an unambiguous ranked match sequence to each observed MMR event."""
    matches = storage.list_matches(account_id, 200, False)
    already_linked = storage.linked_match_ids(account_id)
    outcomes: list[LinkOutcome] = []

    for change, link in storage.pending_mmr_links(account_id):
        if change.id is None:
            continue
        observed = datetime.fromisoformat(change.timestamp).astimezone(timezone.utc)
        lower = observed - MAX_LOOKBACK
        baseline = (
            storage.get_match(account_id, link.baseline_match_id)
            if link.baseline_match_id is not None
            else None
        )
        if baseline is not None:
            lower = max(lower, datetime.fromtimestamp(baseline.start_time, timezone.utc))

        candidates = []
        for match in matches:
            if match.match_id in already_linked or not match.is_ranked:
                continue
            started = datetime.fromtimestamp(match.start_time, timezone.utc)
            ended = started + timedelta(seconds=match.duration)
            if started <= lower:
                continue
            if ended <= observed + OBSERVATION_GRACE:
                candidates.append(match)

        candidates.sort(key=lambda row: (row.start_time, row.match_id))
        if len(candidates) == 1:
            match = candidates[0]
            reason = (
                "Связано однозначно: тот же аккаунт, рейтинговый режим, "
                "единственный новый матч в последовательности до изменения MMR"
            )
            storage.update_mmr_link(
                change.id, status="linked", reason=reason, match_id=match.match_id
            )
            storage.add_sync_log(
                account_id,
                "mmr_linked",
                f"MMR {change.delta:+d} связан с матчем {match.match_id}",
            )
            already_linked.add(match.match_id)
            outcomes.append(LinkOutcome(change.id, "linked", match.match_id, reason))
        elif len(candidates) > 1:
            ids = ", ".join(str(row.match_id) for row in candidates)
            reason = (
                f"Между чтениями найдено {len(candidates)} рейтинговых матчей ({ids}); "
                "автоматическая привязка небезопасна"
            )
            storage.update_mmr_link(change.id, status="ambiguous", reason=reason)
            storage.add_sync_log(account_id, "mmr_ambiguous", reason, "WARNING")
            outcomes.append(LinkOutcome(change.id, "ambiguous", None, reason))
        else:
            reason = "OpenDota ещё не знает о подходящем рейтинговом матче"
            storage.update_mmr_link(change.id, status="pending", reason=reason)
            storage.add_sync_log(account_id, "mmr_pending", reason)
            outcomes.append(LinkOutcome(change.id, "pending", None, reason))
    return outcomes
