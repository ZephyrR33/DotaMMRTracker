from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable

from models import PlayerProfile, PlayerPublicData
from opendota_service import OpenDotaError, OpenDotaErrorKind, OpenDotaService
from storage import Storage


LOGGER = logging.getLogger(__name__)
PROFILE_TTL = timedelta(hours=6)


class PlayerDataRepository:
    def __init__(
        self,
        storage: Storage,
        service: OpenDotaService | None = None,
        ttl: timedelta = PROFILE_TTL,
    ) -> None:
        self.storage = storage
        self.service = service or OpenDotaService()
        self.ttl = ttl

    def get_many(self, account_ids: Iterable[int]) -> dict[int, PlayerPublicData]:
        now = datetime.now(timezone.utc)
        result: dict[int, PlayerPublicData] = {}
        remote_blocked = False
        for account_id in dict.fromkeys(int(value) for value in account_ids if int(value) > 0):
            cached = self.storage.load_player_public_data(account_id)
            if cached is not None and now - cached[1] < self.ttl:
                result[account_id] = cached[0]
                continue
            if remote_blocked:
                result[account_id] = (
                    cached[0]
                    if cached is not None
                    else PlayerPublicData(
                        PlayerProfile(account_id, "", "", None, None, False), ()
                    )
                )
                continue
            try:
                data = self.service.player_public_data(account_id)
            except OpenDotaError as exc:
                LOGGER.warning("Player profile %d unavailable: %s", account_id, exc)
                if exc.kind in {OpenDotaErrorKind.RATE_LIMIT, OpenDotaErrorKind.NETWORK}:
                    remote_blocked = True
                if cached is not None:
                    result[account_id] = cached[0]
                    continue
                data = PlayerPublicData(
                    PlayerProfile(account_id, "", "", None, None, False), ()
                )
            self.storage.save_player_public_data(data)
            result[account_id] = data
        return result

    def cached_many(self, account_ids: Iterable[int]) -> dict[int, PlayerPublicData]:
        result: dict[int, PlayerPublicData] = {}
        for account_id in dict.fromkeys(int(value) for value in account_ids if int(value) > 0):
            cached = self.storage.load_player_public_data(account_id)
            if cached is not None:
                result[account_id] = cached[0]
        return result
