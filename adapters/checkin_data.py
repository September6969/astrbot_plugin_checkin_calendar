"""把签到用例的数据端口接到原有的 SQLite 仓储。"""

import asyncio
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import TypeVar

from ..application.checkin import ChangeOperation, CheckinStorageError
from ..gacha.repository import GachaRepository
from ..gacha.rewards import WalletBalance
from ..store import CalendarStore, Change, MonthSnapshot, RiskState


ResultT = TypeVar("ResultT")


async def _run(operation: Callable[..., ResultT], *args) -> ResultT:
    try:
        return await asyncio.to_thread(operation, *args)
    except (sqlite3.Error, OSError) as exc:
        raise CheckinStorageError(str(exc)) from exc


class SqliteCheckinData:
    def __init__(
        self, store: Callable[[], CalendarStore], gacha_repo: Callable[[], GachaRepository | None],
    ):
        self._store = store
        self._gacha_repo = gacha_repo

    async def change(self, actor: str, token: str | None, operation: ChangeOperation, now: datetime) -> Change:
        return await _run(self._store().change, actor, token, operation, now)

    async def read_balance(self, actor: str) -> WalletBalance | None:
        repo = self._gacha_repo()
        if repo is None:
            return None
        return await _run(repo.get_wallet, actor)

    async def read_month(self, actor: str, month: str) -> MonthSnapshot:
        return await _run(self._store().month, actor, month)

    async def read_month_and_status(self, actor: str, month: str, now: datetime) -> tuple[MonthSnapshot, RiskState]:
        return await _run(self._store().month_and_risk, actor, month, now)
