"""签到用例：写入结果决定后续步骤，月历与状态可独立读取。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Generic, Literal, Protocol, TypeVar

ChangeOperation = Literal["add", "undo"]
MonthT = TypeVar("MonthT", covariant=True)
BalanceT = TypeVar("BalanceT", covariant=True)


class CheckinStorageError(Exception):
    """持久化操作失败；写入结果可能无法确认，不应在这里重试。"""


class ChangeResult(Protocol):
    @property
    def status(self) -> str: ...
    @property
    def replay(self) -> bool: ...
    @property
    def available_at(self) -> str | None: ...
    @property
    def risk_percent(self) -> float: ...


class StatusSnapshot(Protocol):
    @property
    def today_count(self) -> int: ...
    @property
    def recent_count(self) -> int: ...
    @property
    def risk_percent(self) -> float: ...
    @property
    def available_at(self) -> str | None: ...
    @property
    def blast_cooling(self) -> bool: ...


class CheckinData(Protocol[MonthT, BalanceT]):
    async def change(self, actor: str, token: str | None, operation: ChangeOperation, now: datetime) -> ChangeResult: ...
    async def read_balance(self, actor: str) -> BalanceT | None: ...
    async def read_month(self, actor: str, month: str) -> MonthT: ...
    async def read_month_and_status(self, actor: str, month: str, now: datetime) -> tuple[MonthT, StatusSnapshot]: ...


@dataclass(frozen=True)
class CalendarRequest:
    actor: str
    month: str
    now: datetime


@dataclass(frozen=True)
class CommittedChange:
    actor: str
    operation: ChangeOperation
    result: ChangeResult

    @property
    def play_roulette(self) -> bool:
        return self.operation == "add" and not self.result.replay and self.result.status in {"added", "blasted"}

    @property
    def blast_notice(self) -> bool:
        return self.result.status in {"blasted", "blast_cooldown"}

    @property
    def cooldown_notice(self) -> bool:
        return self.result.status == "cooldown"

    @property
    def show_balance(self) -> bool:
        return not self.result.replay and self.result.status in {"added", "undone"}


@dataclass(frozen=True)
class CalendarCard(Generic[MonthT]):
    snapshot: MonthT
    status: StatusSnapshot | None = None


class CheckinApplication(Generic[MonthT, BalanceT]):
    def __init__(self, data: CheckinData[MonthT, BalanceT]):
        self._data = data

    async def commit_change(
        self, request: CalendarRequest, token: str | None, operation: ChangeOperation,
    ) -> CommittedChange:
        """提交一次；投递转盘动画之前不读取余额或月历。"""
        result = await self._data.change(request.actor, token, operation, request.now)
        return CommittedChange(request.actor, operation, result)

    async def read_balance(self, committed: CommittedChange) -> BalanceT | None:
        if not committed.show_balance:
            return None
        return await self._data.read_balance(committed.actor)

    async def read_card(self, request: CalendarRequest, *, include_status: bool = False) -> CalendarCard[MonthT]:
        if include_status:
            snapshot, status = await self._data.read_month_and_status(request.actor, request.month, request.now)
            return CalendarCard(snapshot, status)
        return CalendarCard(await self._data.read_month(request.actor, request.month))
