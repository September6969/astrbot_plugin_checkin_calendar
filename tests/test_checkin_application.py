"""用假数据端口验证签到用例；无需插件主机、SQLite 或渲染。"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_checkin_calendar.application.checkin import CalendarRequest, CheckinApplication, CheckinStorageError

REQUEST = CalendarRequest('["fixture", "bot-a", "alice"]', "2026-11", datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc))


@pytest.mark.parametrize(
    ("operation", "status", "replay", "roulette", "blast_notice", "cooldown_notice", "wallet"),
    [
        ("add", "added", False, True, False, False, True),
        ("add", "added", True, False, False, False, False),
        ("add", "blasted", False, True, True, False, False),
        ("add", "blasted", True, False, True, False, False),
        ("add", "blast_cooldown", False, False, True, False, False),
        ("add", "cooldown", False, False, False, True, False),
        ("add", "cooldown", True, False, False, True, False),
        ("undo", "undone", False, False, False, False, True),
        ("undo", "undone", True, False, False, False, False),
        ("undo", "empty", False, False, False, False, False),
    ],
)
async def test_committed_change_stages_follow_up_work(
    operation, status, replay, roulette, blast_notice, cooldown_notice, wallet,
):
    result = SimpleNamespace(status=status, replay=replay, available_at=None, risk_percent=0)
    balance, snapshot = object(), object()
    data = SimpleNamespace(change=AsyncMock(return_value=result),
                           read_balance=AsyncMock(return_value=balance),
                           read_month=AsyncMock(return_value=snapshot),
                           read_month_and_status=AsyncMock())
    app = CheckinApplication(data)

    committed = await app.commit_change(REQUEST, "original-token", operation)
    data.change.assert_awaited_once_with(REQUEST.actor, "original-token", operation, REQUEST.now)
    assert committed.result is result
    assert (committed.play_roulette, committed.blast_notice, committed.cooldown_notice) == (
        roulette, blast_notice, cooldown_notice,
    )
    data.read_balance.assert_not_awaited()
    data.read_month.assert_not_awaited()
    data.read_month_and_status.assert_not_awaited()

    assert await app.read_balance(committed) is (balance if wallet else None)
    if wallet:
        data.read_balance.assert_awaited_once_with(REQUEST.actor)
    else:
        data.read_balance.assert_not_awaited()
    if not (blast_notice or cooldown_notice):
        card = await app.read_card(REQUEST)
        assert (card.snapshot, card.status) == (snapshot, None)
        data.read_month.assert_awaited_once_with(REQUEST.actor, REQUEST.month)
    else:
        data.read_month.assert_not_awaited()
    data.read_month_and_status.assert_not_awaited()


async def test_status_uses_one_snapshot_and_no_write():
    snapshot, status = object(), object()
    data = SimpleNamespace(change=AsyncMock(), read_balance=AsyncMock(), read_month=AsyncMock(),
                           read_month_and_status=AsyncMock(return_value=(snapshot, status)))
    card = await CheckinApplication(data).read_card(REQUEST, include_status=True)
    assert card.snapshot is snapshot and card.status is status
    data.read_month_and_status.assert_awaited_once_with(REQUEST.actor, REQUEST.month, REQUEST.now)
    data.change.assert_not_awaited()
    data.read_balance.assert_not_awaited()
    data.read_month.assert_not_awaited()


async def test_uncertain_write_is_never_retried_and_does_not_read():
    error = CheckinStorageError("synthetic uncertain commit")
    data = SimpleNamespace(change=AsyncMock(side_effect=error), read_balance=AsyncMock(),
                           read_month=AsyncMock(), read_month_and_status=AsyncMock())
    with pytest.raises(CheckinStorageError) as raised:
        await CheckinApplication(data).commit_change(REQUEST, "original-token", "add")
    assert raised.value is error
    data.change.assert_awaited_once_with(REQUEST.actor, "original-token", "add", REQUEST.now)
    data.read_balance.assert_not_awaited()
    data.read_month.assert_not_awaited()
    data.read_month_and_status.assert_not_awaited()
