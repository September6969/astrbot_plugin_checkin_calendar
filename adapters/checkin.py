"""签到、历史与排行榜的 AstrBot 命令适配。"""

import asyncio
import base64
import math
import sqlite3
from datetime import datetime
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At, AtAll

from ..config import valid_qq
from ..gacha.commands import format_checkin_gacha_hint
from ..history import history_payload, history_text, parse_history_args
from ..presentation import clean_name, font_faces, format_probability, parse_month, payload, text_summary
from ..ranking import ranking_payload, ranking_text
from ..roulette import ROULETTE_MIN_VIEW_SECONDS
from ..runtime import TEMPLATES, PluginRuntime
from .common import actor_key, event_identity, message_key, resolve_names, save_sender_name

ROULETTE_RENDER_TIMEOUT = 8
ROULETTE_SEND_TIMEOUT = 5
ROULETTE_RECALL_TIMEOUT = 2

HELP = (
    "🦌馆月历\n"
    "🦌：记录一次并查看本月月历（每2次有效打卡得1次十连资格）\n"
    "🦌 月历：只查看，不增加次数\n"
    "🦌 月历 2026-10：查看历史月份\n"
    "🦌 状态：查看月历、炸膛概率与冷却\n"
    "🦌 撤销：撤销今天最近一次\n"
    "🦌 排行：查看整个机器人本月前十名（可加 YYYY-MM）\n"
    "🦌 历史：随时查看本人判定（可组合 YYYY-MM、炸膛、页码；群内查询会发到当前群）\n"
    "🦌 十连 / 🦌 十连 快速：消耗1次资格十连招募（快速模式跳过GIF）\n"
    "🦌 图鉴 [页码|SSR/SR/R|企业|未拥有|角色名]：查看图鉴或角色详情\n"
    "🦌 抽卡历史 [编号|页 页码|角色名]：查看十连记录与角色获取历史\n"
    "🦌 统计：查看个人招募统计与仓检概率\n"
    "🦌 商店 / 🦌 铸模 / 🦌 兑换 角色名：查看余额、完美铸模或金票兑换\n"
    "🦌 帮助：查看说明\n"
    "直接发送即可，无需斜杠。撤销不降低风险或解除冷却。个人月历与抽卡记录仅本人可查，排行为机器人全部用户。"
)


def help_text(runtime: PluginRuntime) -> str:
    ordinary = runtime.store.cooldown_minutes
    ordinary_help = f"普通间隔 {ordinary} 分钟。" if ordinary else "普通间隔已关闭。"
    cap = runtime.store.blast_max_percent
    blast_help = (
        f"频繁打卡会提高炸膛概率（最高 {cap}%），休息后逐渐下降。"
        f"炸膛当次不计数，冷却 {runtime.store.blast_cooldown_minutes} 分钟。"
        if cap else "新炸膛已关闭，已有冷却按原截止时间结束。"
    )
    return HELP + "\n" + ordinary_help + blast_help


async def handle_checkin(runtime: PluginRuntime, event: AstrMessageEvent, action: str, value: str):
    if action == "帮助":
        yield event.plain_result(help_text(runtime))
        return
    if action not in {"", "月历", "状态", "撤销", "排行", "重置冷却"} or (value and action not in {"月历", "排行", "重置冷却"}):
        yield event.plain_result(help_text(runtime))
        return
    platform, bot, user = event_identity(event)
    if not platform or not bot or not user:
        yield event.plain_result("未取得完整用户身份，暂时无法读取或记录。")
        return
    now = runtime.now()
    if action == "重置冷却":
        message = await _reset_cooldown(runtime, event, platform, bot, user, value, now)
        yield event.make_result().message(message).use_t2i(False)
        return
    actor = actor_key(platform, bot, user)
    try:
        month = parse_month(value, now.date())
    except ValueError as exc:
        yield event.plain_result(str(exc))
        return
    await save_sender_name(runtime.store, event, actor, "[打卡月历]")
    if action == "排行":
        async for reply in _ranking(runtime, event, platform, bot, month):
            yield reply
        return
    message = ""
    if action in {"", "撤销"}:
        token = message_key(event)
        try:
            result = await asyncio.to_thread(runtime.store.change, actor, token, "undo" if action else "add", now)
        except (sqlite3.Error, OSError):
            logger.exception("[打卡月历] 保存记录异常")
            yield event.plain_result("保存结果暂时无法确认，请先用 🦌 月历 核对次数，再决定是否重新记录。")
            return
        if action == "" and not result.replay and result.status in {"blasted", "added"}:
            await _send_and_recall_roulette(runtime, event, result, token)
        if result.status in {"blasted", "blast_cooldown"}:
            until = datetime.fromisoformat(result.available_at)
            remaining = max(0, math.ceil((until - now).total_seconds()))
            hours, seconds = divmod(remaining, 3600)
            minutes, seconds = divmod(seconds, 60)
            deadline = until.astimezone(runtime.settings.timezone).strftime("%m-%d %H:%M:%S")
            if result.status == "blasted":
                message = f"💥 炸膛了！本次概率 {format_probability(result.risk_percent)}，本次不计数。"
            else:
                message = "还在炸膛冷却中，歇会儿吧！本次不计数，也不会延长冷却。"
            message += f"\n冷却至 {deadline}（{runtime.settings.timezone.key}），剩余{hours}小时{minutes}分钟{seconds}秒。"
            if result.replay:
                message = "这条消息已处理，以下为当时结果，不会重新抽签或延长冷却。\n" + message
                if not remaining:
                    message += "\n该次冷却已结束；请发送新消息查询或记录。"
            yield event.make_result().at(clean_name(event.get_sender_name() or "我"), user).message("\n" + message).use_t2i(False)
            return
        if result.status == "cooldown":
            remaining = max(1, math.ceil((datetime.fromisoformat(result.available_at) - now).total_seconds()))
            hours, seconds = divmod(remaining, 3600)
            minutes, seconds = divmod(seconds, 60)
            wait = (f"{hours}小时" if hours else "") + (f"{minutes}分钟" if minutes else "") + (f"{seconds}秒" if seconds else "")
            message = f"注意身体，歇会儿吧！（每{runtime.store.cooldown_minutes}分钟只能记录一次哦）\n还需等待{wait}。"
        else:
            message = {"added": "记录成功", "undone": "已撤销今天最近一次", "empty": "今天没有可撤销的记录"}[result.status]
        if result.status == "added" and result.risk_percent:
            message += f"（本次炸膛概率 {format_probability(result.risk_percent)}，未触发）"
        if not result.replay and result.status in {"added", "undone"} and getattr(runtime, "gacha_repo", None) is not None:
            try:
                wallet = await asyncio.to_thread(runtime.gacha_repo.get_wallet, actor)
                message += "\n" + format_checkin_gacha_hint(wallet)
            except (sqlite3.Error, OSError):
                logger.warning("[打卡月历] 读取招募进度失败")
        if result.replay:
            message = "这条消息已处理，未重复计数或撤销"
        if result.status == "cooldown":
            # 冷却艾特当前发送者并回复文字，禁用自动文转图，不读取或渲染月历。
            name = clean_name(event.get_sender_name() or "我")
            yield event.make_result().at(name, user).message("\n" + message).use_t2i(False)
            return
    try:
        if action == "状态":
            snapshot, state = await asyncio.to_thread(runtime.store.month_and_risk, actor, month, now)
            message = f"下次有效打卡炸膛概率：{format_probability(state.risk_percent)} · 当天 {state.today_count} 次 · 近72小时 {state.recent_count} 次（含已撤销）"
            if state.available_at:
                deadline = datetime.fromisoformat(state.available_at).astimezone(runtime.settings.timezone).strftime("%m-%d %H:%M:%S")
                message += f"\n{'炸膛' if state.blast_cooling else '普通'}冷却至 {deadline}（{runtime.settings.timezone.key}）"
            else:
                message += "\n当前无冷却。"
        else:
            snapshot = await asyncio.to_thread(runtime.store.month, actor, month)
    except (sqlite3.Error, OSError):
        logger.exception("[打卡月历] 读取月历异常")
        yield event.plain_result((message + "。" if message else "") + "月历暂时读取失败，请稍后用 🦌 月历 查询。")
        return
    name = event.get_sender_name() or "我"
    fallback = text_summary(snapshot, name, runtime.settings.timezone.key, message)
    try:
        data = payload(snapshot, name, now.date(), runtime.settings.timezone.key, message)
        options = {"compact_png": True}
        image = await asyncio.wait_for(runtime.calendar_renderer.render(runtime.template, data, options), timeout=30)
        if not isinstance(image, str) or not image.strip():
            raise ValueError("渲染器未返回图片")
    except Exception as exc:
        logger.warning("[打卡月历] 图片生成失败：%s", type(exc).__name__)
        yield event.make_result().message("月历图片暂时生成失败，可发送 🦌 月历 重试（不会增加次数）。\n" + fallback).use_t2i(False)
        return
    # 原生艾特放在图片之前，使用平台用户 ID，避免昵称同名造成误艾特。
    reply = event.make_result().use_t2i(False).at(clean_name(name), user).message("\n")
    yield reply.url_image(image) if image.startswith("http") else reply.file_image(image)


async def handle_history(runtime: PluginRuntime, event, args):
    if any(isinstance(component, (At, AtAll)) for component in event.get_messages()):
        return event.make_result().message("历史仅支持查询本人，请移除艾特。").use_t2i(False)
    identity = event_identity(event)
    if not all(identity):
        return event.make_result().message("未取得完整用户身份，暂时无法读取历史。").use_t2i(False)
    try:
        month, blast_only, page = parse_history_args(args, runtime.now().date())
    except ValueError as exc:
        return event.make_result().message(str(exc)).use_t2i(False)
    try:
        actor = actor_key(*identity)
        snapshot = await asyncio.to_thread(runtime.store.history, actor, month, blast_only, page)
    except (sqlite3.Error, OSError):
        logger.warning("[打卡月历] 历史读取失败")
        return event.make_result().message("历史暂时读取失败，请稍后重试。").use_t2i(False)
    if page > max(1, snapshot.pages):
        message = f"页码超出范围，共 {snapshot.pages} 页。" if snapshot.pages else "所选范围没有符合条件的记录。"
        return event.make_result().message(message).use_t2i(False)
    data = history_payload(snapshot, event.get_sender_name() or "我", runtime.settings.timezone)
    try:
        template = (TEMPLATES / "history.html").read_text(encoding="utf-8")
        data["fonts"] = font_faces(history_text(data) + "判定列表范围统计")
        image = await asyncio.wait_for(runtime.calendar_renderer.render(template, data, {}), timeout=30)
        if not isinstance(image, str) or not image.strip():
            raise ValueError("渲染器未返回图片")
    except Exception as exc:
        logger.warning("[打卡月历] 历史图片生成失败：%s", type(exc).__name__)
        return event.make_result().message(history_text(data)).use_t2i(False)
    return event.make_result().file_image(image).use_t2i(False)


async def _reset_cooldown(runtime, event, platform, bot, user, value, now):
    if event.get_platform_name() != "aiocqhttp" or user != runtime.settings.cooldown_reset_admin_qq:
        return "仅指定的 QQ 管理员可重置冷却。"
    if value and not valid_qq(value):
        return "用法：🦌 重置冷却 [QQ号]，省略 QQ 号时重置当前机器人全部用户。"
    actor = actor_key(platform, bot, value or user)
    action = "reset_cooldown" if value else "reset_all_cooldowns"
    token = message_key(event, prefix="reset_cooldown", generate=False)
    try:
        result = await asyncio.to_thread(runtime.store.change, actor, token, action, now)
    except (sqlite3.Error, OSError):
        logger.exception("[打卡月历] 重置冷却异常")
        return "重置结果暂时无法确认，请先查询状态。"
    if result.replay:
        return "这条重置命令已处理。"
    target = value or "当前机器人全部用户"
    return f"已重置 {target} 的普通冷却和炸膛冷却，历史记录及炸膛概率保留。"


async def _ranking(runtime, event, platform, bot, month):
    try:
        snapshot = await asyncio.to_thread(runtime.store.ranking, platform, bot, month)
    except (sqlite3.Error, OSError):
        yield event.make_result().message("排行榜暂时读取失败，请稍后重试。").use_t2i(False)
        return
    snapshot = await resolve_names(snapshot, event, runtime.store)
    data = ranking_payload(snapshot)
    try:
        template = (TEMPLATES / "ranking.html").read_text(encoding="utf-8")
        image = await asyncio.wait_for(runtime.calendar_renderer.render(template, data, {}), 30)
        if not isinstance(image, str) or not image.strip():
            raise ValueError("渲染器未返回图片")
    except Exception as exc:
        logger.warning("[打卡月历] 排行图片生成失败：%s", type(exc).__name__)
        yield event.make_result().message(ranking_text(data)).use_t2i(False)
        return
    yield event.make_result().file_image(image).use_t2i(False)


async def _send_and_recall_roulette(runtime, event: AstrMessageEvent, result, animation_key: str) -> None:
    if not runtime.settings.roulette_enabled:
        return
    if getattr(event, "get_platform_name", lambda: "")() != "aiocqhttp":
        return
    renderer = getattr(runtime, "roulette_renderer", None)
    bot = getattr(event, "bot", None)
    if renderer is None or bot is None:
        return

    group_id = event.get_group_id()
    target = str(group_id or event.get_sender_id())
    if not target.isdecimal():
        return
    # 超时后 CPU 任务可以收尾。期间跳过新演出，避免堆积渲染请求。
    previous_task = getattr(runtime, "_roulette_task", None)
    if previous_task is not None and not previous_task.done():
        return
    task = asyncio.create_task(asyncio.to_thread(
        renderer.render, result.risk_percent, result.status == "blasted", animation_key=animation_key,
    ))
    task.add_done_callback(lambda completed: None if completed.cancelled() else completed.exception())
    runtime._roulette_task = task

    try:
        gif_path = await asyncio.wait_for(asyncio.shield(task), timeout=ROULETTE_RENDER_TIMEOUT)
        payload = await asyncio.to_thread(Path(gif_path).read_bytes)
        # NapCat 与 AstrBot 在不同容器，之前的本地文件 URI 不可跨容器读取。
        message = [{"type": "image", "data": {"file": "base64://" + base64.b64encode(payload).decode("ascii")}}]
        raw_event = getattr(event.message_obj, "raw_message", None)
        self_id = raw_event.get("self_id") if hasattr(raw_event, "get") else None
        routing = {"self_id": self_id} if self_id else {}
        send = (
            bot.send_group_msg(group_id=int(target), message=message, **routing) if group_id
            else bot.send_private_msg(user_id=int(target), message=message, **routing)
        )
        response = await asyncio.wait_for(send, timeout=ROULETTE_SEND_TIMEOUT)
        message_id = response.get("message_id") if isinstance(response, dict) else None
        if message_id is not None:
            delay = runtime.settings.roulette_delay_seconds
            if delay:
                await asyncio.sleep(max(delay, ROULETTE_MIN_VIEW_SECONDS))
            await asyncio.wait_for(bot.delete_msg(message_id=message_id, **routing), timeout=ROULETTE_RECALL_TIMEOUT)
    except Exception as exc:
        logger.warning("[打卡月历] 转盘动画展示失败：%s", type(exc).__name__)
