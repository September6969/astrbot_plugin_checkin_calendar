"""十连结算的 AstrBot 消息顺序与回退。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from astrbot.api import logger

from ..gacha.assets import PortraitAssetResolver
from ..gacha.commands import ten_pull_text
from ..gacha.presentation import GachaGifRenderer, result_image_payload
from ..gacha.queries import resolve_ten_pull
from ..gacha.repository import TenPullRecord
from ..gacha.service import GachaService
from ..presentation import clean_name
from ..rendering_jobs import AnimationRuntime
from ..runtime import TEMPLATES
from .onebot import OneBotDelivery, image_segment

GIF_RENDER_TIMEOUT = 12.0
RESULT_RENDER_TIMEOUT = 30.0
ONEBOT_SEND_TIMEOUT = 8.0
ONEBOT_RECALL_TIMEOUT = 3.0
MAX_PLAY_WAIT_SECONDS = 10.0
DEFAULT_RESULT_TEMPLATE = TEMPLATES / "gacha_result.html"


async def orchestrate_ten_pull_presentation(
    *,
    record: TenPullRecord,
    event,
    service: GachaService,
    calendar_renderer,
    gif_renderer: GachaGifRenderer | None,
    resolver: PortraitAssetResolver,
    owner_name: str,
    tz: ZoneInfo,
    animations: AnimationRuntime,
    fast_mode: bool = False,
    gif_enabled: bool = True,
    gif_buffer_seconds: float = 1.0,
    result_format: str = "webp",
    result_template_path: Path = DEFAULT_RESULT_TEMPLATE,
):
    result = resolve_ten_pull(service, record)
    user = str(event.get_sender_id() or "")
    safe_owner = clean_name(owner_name)
    fallback = ten_pull_text(result, tz)

    def text_reply():
        return event.make_result().use_t2i(False).at(safe_owner, user).message("\n" + fallback)

    async def render_result():
        try:
            template = await asyncio.to_thread(result_template_path.read_text, encoding="utf-8")
            data = await asyncio.to_thread(result_image_payload, result, owner_name, tz, resolver)
            fmt = result_format if result_format in {"webp", "jpeg"} else "webp"
            options = {
                "prefix": "gacha-result", "output_format": fmt,
                "target_bytes": 150_000, "soft_cap_bytes": 250_000,
            }
            path = await asyncio.wait_for(calendar_renderer.render(template, data, options), RESULT_RENDER_TIMEOUT)
            if isinstance(path, str) and path.strip():
                return path
        except Exception as exc:
            logger.warning("[妮姬招募] 十连结果图生成失败：%s", type(exc).__name__)
        return None

    delivery = None
    if not fast_mode and gif_enabled and gif_renderer is not None:
        delivery = OneBotDelivery.from_event(event, recruitment=True)

    if delivery is None:
        image_path = await render_result()
        if image_path is None:
            return text_reply()
        return event.make_result().use_t2i(False).at(safe_owner, user).message("\n").file_image(image_path)

    rarities = tuple(slot.rarity for slot in record.slots)
    gif_task = animations.start_gif(gif_renderer.render_bytes, rarities)
    result_task = animations.start_result(render_result) if gif_task is not None else None
    try:
        gif_msg_id = None
        if gif_task is not None:
            try:
                gif_bytes, duration = await asyncio.wait_for(asyncio.shield(gif_task), GIF_RENDER_TIMEOUT)
                if not animations.closed:
                    gif_msg_id = await delivery.send([image_segment(gif_bytes)], ONEBOT_SEND_TIMEOUT)
                    gif_sent_at = time.monotonic()
            except Exception as exc:
                logger.warning("[妮姬招募] 招募动画合成或发送失败，直接发送结果：%s", type(exc).__name__)
            if gif_msg_id is not None:
                budget = min(MAX_PLAY_WAIT_SECONDS, max(0.0, duration + max(0.0, gif_buffer_seconds)))
                remaining = budget - (time.monotonic() - gif_sent_at)
                if remaining > 0:
                    await asyncio.sleep(remaining)

        if animations.closed:
            return text_reply()
        image_path = await result_task if result_task is not None else await render_result()
        message = [
            {"type": "at", "data": {"qq": user}},
            {"type": "text", "data": {"text": "\n" if image_path is not None else "\n" + fallback}},
        ]
        try:
            if image_path is not None:
                payload = await asyncio.to_thread(Path(image_path).read_bytes)
                message.append(image_segment(payload))
            if animations.closed:
                return text_reply()
            await delivery.send(message, ONEBOT_SEND_TIMEOUT)
        except Exception as exc:
            # 无法确认结算送达时保留已发 GIF，交给 AstrBot 标准回复返回文字。
            logger.warning("[妮姬招募] 十连结果 OneBot 发送失败：%s", type(exc).__name__)
            return text_reply()
        if gif_msg_id is not None:
            try:
                await delivery.recall(gif_msg_id, ONEBOT_RECALL_TIMEOUT)
            except Exception as exc:
                logger.warning("[妮姬招募] 招募动画撤回失败：%s", type(exc).__name__)
        return None
    finally:
        if result_task is not None:
            if not result_task.done() and not result_task.cancelling():
                result_task.cancel()
            await asyncio.gather(result_task, return_exceptions=True)
