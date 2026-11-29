"""招募及集卡的 AstrBot 命令适配。"""

import asyncio
import sqlite3

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..gacha.catalog import PoolUnavailableError
from ..gacha.commands import (
    format_gacha_history,
    handle_exchange_command,
    handle_mold_command,
    pokedex_text,
    shop_text,
    stats_text,
)
from ..gacha.queries import query_pokedex, query_shop, query_stats
from ..gacha.repository import InsufficientTicketsError
from ..gacha.views import pokedex_payload, shop_payload, stats_payload
from ..runtime import TEMPLATES, PluginRuntime
from .common import actor_key, event_identity, message_key, save_sender_name
from .recruitment_delivery import orchestrate_ten_pull_presentation

GACHA_ACTIONS = frozenset({"十连", "图鉴", "抽卡历史", "统计", "商店", "铸模", "兑换"})

async def _gacha_card(runtime, event, template_name, query, build, text_fn):
    """从同一次查询生成图片，在渲染失败时用原数据回复文字。"""
    try:
        result = await asyncio.to_thread(query)
    except (sqlite3.Error, OSError, PoolUnavailableError):
        logger.exception("[妮姬招募] %s 查询失败", template_name)
        return event.make_result().message("招募信息暂时读取失败，请稍后重试。").use_t2i(False)

    try:
        data = await asyncio.to_thread(build, result)
        if data is not None:
            template = (TEMPLATES / template_name).read_text(encoding="utf-8")
            options = {"prefix": "gacha-card", "output_format": "webp", "target_bytes": 220_000, "soft_cap_bytes": 380_000}
            image = await asyncio.wait_for(runtime.calendar_renderer.render(template, data, options), timeout=30)
            if isinstance(image, str) and image.strip():
                return event.make_result().use_t2i(False).file_image(image)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("[妮姬招募] %s 图片生成失败：%s", template_name, type(exc).__name__)
    text = text_fn(result)
    return event.make_result().message(text).use_t2i(False)


async def handle_recruitment(runtime: PluginRuntime, event: AstrMessageEvent, action: str, args: list[str]):
    platform, bot, user = event_identity(event)
    if not platform or not bot or not user:
        return event.make_result().message("未取得完整用户身份，暂时无法操作招募系统。").use_t2i(False)
    if getattr(runtime, "gacha_service", None) is None:
        return event.make_result().message("招募系统尚未初始化。").use_t2i(False)

    actor = actor_key(platform, bot, user)
    now = runtime.now()
    await save_sender_name(runtime.store, event, actor, "[妮姬招募]")

    if action == "图鉴":
        return await _gacha_card(
            runtime,
            event, "pokedex.html",
            lambda: query_pokedex(runtime.gacha_service, actor, args),
            lambda result: pokedex_payload(result, runtime.gacha_assets),
            lambda result: pokedex_text(result, runtime.settings.timezone),
        )
    if action == "抽卡历史":
        text = await asyncio.to_thread(format_gacha_history, runtime.gacha_service, actor, args, runtime.settings.timezone)
        return event.make_result().message(text).use_t2i(False)
    if action == "统计":
        if args:
            return event.make_result().message("用法：🦌 统计").use_t2i(False)
        return await _gacha_card(
            runtime,
            event, "stats.html",
            lambda: query_stats(runtime.gacha_service, actor),
            stats_payload, stats_text,
        )
    if action == "商店":
        if args:
            return event.make_result().message("用法：🦌 商店").use_t2i(False)
        return await _gacha_card(
            runtime,
            event, "shop.html",
            lambda: query_shop(runtime.gacha_service, actor, now),
            lambda result: shop_payload(result, now, runtime.settings.timezone, runtime.gacha_assets),
            lambda result: shop_text(result, runtime.settings.timezone),
        )
    if action == "铸模":
        if args:
            return event.make_result().message("用法：🦌 铸模").use_t2i(False)
        idem = message_key(event, prefix="mold")
        text = await asyncio.to_thread(handle_mold_command, runtime.gacha_service, actor, idem, now, runtime.settings.timezone)
        return event.make_result().message(text).use_t2i(False)
    if action == "兑换":
        idem = message_key(event, prefix="exchange")
        text = await asyncio.to_thread(handle_exchange_command, runtime.gacha_service, actor, idem, args, now, runtime.settings.timezone)
        return event.make_result().message(text).use_t2i(False)

    # action == "十连"
    if args not in ([], ["快速"]):
        return event.make_result().message("用法：🦌 十连 或 🦌 十连 快速").use_t2i(False)
    fast_mode = args == ["快速"]
    idem = message_key(event, prefix="ten_pull")
    try:
        record = await asyncio.to_thread(runtime.gacha_service.ten_pull, actor, idem, now)
    except (InsufficientTicketsError, PoolUnavailableError, ValueError) as exc:
        return event.make_result().message(str(exc)).use_t2i(False)
    except (sqlite3.Error, OSError):
        logger.exception("[妮姬招募] 十连事务保存异常")
        return event.make_result().message("十连结算暂时无法确认，请先用 🦌 抽卡历史 或 🦌 统计 核对。").use_t2i(False)

    return await orchestrate_ten_pull_presentation(
        record=record,
        event=event,
        service=runtime.gacha_service,
        calendar_renderer=runtime.calendar_renderer,
        gif_renderer=getattr(runtime, "gacha_gif_renderer", None),
        resolver=runtime.gacha_assets,
        animations=runtime.animations,
        owner_name=event.get_sender_name() or "我",
        tz=runtime.settings.timezone,
        fast_mode=fast_mode or record.replay,
        gif_enabled=runtime.settings.gacha_gif_enabled,
        gif_buffer_seconds=runtime.settings.gacha_gif_buffer_seconds,
        result_format=runtime.settings.gacha_result_format,
    )
