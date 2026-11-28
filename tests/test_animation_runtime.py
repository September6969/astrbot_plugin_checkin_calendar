"""后台线程、动画降级及已提交招募结果的生命周期回归。"""

import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from astrbot_plugin_checkin_calendar.adapters.recruitment_delivery import orchestrate_ten_pull_presentation
from astrbot_plugin_checkin_calendar.gacha.assets import PortraitAssetResolver
from astrbot_plugin_checkin_calendar.rendering_jobs import AnimationRuntime
from test_gacha_animation import ACTOR, TZ, _make_onebot_event, _prepare_ten_pull_record


@pytest.mark.asyncio
async def test_timed_out_gif_occupies_shared_slot_until_thread_exits():
    runtime = AnimationRuntime()
    entered, release = Event(), Event()

    def encode():
        entered.set()
        assert release.wait(3)
        return b"GIF"

    job = runtime.start_gif(encode)
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(job), 0.01)
        new_encoder = Mock()
        assert runtime.start_gif(new_encoder) is None
        new_encoder.assert_not_called()

        close = asyncio.create_task(runtime.close())
        await asyncio.sleep(0)
        assert runtime.closed and not close.done()
        release.set()
        assert await job == b"GIF"
        await close
        assert runtime.start_gif(new_encoder) is None
    finally:
        release.set()
        await runtime.close()


@pytest.mark.asyncio
async def test_cancellation_joins_result_task_after_gif_was_sent(tmp_path):
    service, record = _prepare_ten_pull_record(tmp_path)
    sent = asyncio.Event()
    running = asyncio.Event()
    closed = asyncio.Event()

    async def send(**kwargs):
        sent.set()
        return {"message_id": 371}

    async def render(*args):
        running.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    runtime = AnimationRuntime()
    bot = SimpleNamespace(send_group_msg=AsyncMock(side_effect=send), delete_msg=AsyncMock())
    task = asyncio.create_task(orchestrate_ten_pull_presentation(
        record=record, event=_make_onebot_event(bot), service=service,
        calendar_renderer=SimpleNamespace(render=render),
        gif_renderer=SimpleNamespace(render_bytes=lambda _: (b"GIF", 10)),
        resolver=PortraitAssetResolver(tmp_path / "empty_assets"),
        owner_name="测试玩家", tz=TZ, animations=runtime,
    ))
    try:
        await asyncio.wait_for(sent.wait(), 2)
        await asyncio.wait_for(running.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set()
        bot.delete_msg.assert_not_awaited()
        assert service.repo.get_wallet(ACTOR).consumed_tickets == 1
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


@pytest.mark.asyncio
async def test_missing_result_template_returns_committed_ten_pull_text(tmp_path):
    service, record = _prepare_ten_pull_record(tmp_path)
    runtime = AnimationRuntime()
    bot = SimpleNamespace(send_group_msg=AsyncMock(), delete_msg=AsyncMock())
    renderer = SimpleNamespace(render=AsyncMock())
    reply = await orchestrate_ten_pull_presentation(
        record=record, event=_make_onebot_event(bot), service=service,
        calendar_renderer=renderer, gif_renderer=None,
        resolver=PortraitAssetResolver(tmp_path / "empty_assets"),
        owner_name="测试玩家", tz=TZ, animations=runtime, fast_mode=True,
        result_template_path=tmp_path / "missing-result.html",
    )
    await runtime.close()
    assert any(f"十连招募结果 #{record.session_id:04d}" in getattr(segment, "text", "") for segment in reply.chain)
    assert service.repo.get_wallet(ACTOR).consumed_tickets == 1
    renderer.render.assert_not_awaited()
    bot.send_group_msg.assert_not_awaited()
