"""共享平台身份、消息键与展示名处理。"""

import asyncio
import json
import sqlite3
import uuid
from dataclasses import replace

from astrbot.api import logger

from ..presentation import clean_name


def event_identity(event) -> tuple[str, str, str]:
    return (
        str(event.get_platform_id() or ""),
        str(event.get_self_id() or ""),
        str(event.get_sender_id() or ""),
    )


def actor_key(platform: str, bot: str, user: str) -> str:
    return json.dumps([platform, bot, user], ensure_ascii=False)


def message_key(event, *, prefix: str | None = None, generate: bool = True) -> str | None:
    message_id = str(getattr(event.message_obj, "message_id", "") or "")
    if not message_id:
        # 按这次命令调用决定是否生成键，消息内容不参与去重。
        return str(uuid.uuid4()) if generate else None
    parts = [event.unified_msg_origin, message_id]
    if prefix:
        parts.insert(0, prefix)
    return json.dumps(parts)


async def save_sender_name(store, event, actor: str, log_prefix: str):
    try:
        name = event.get_sender_name()
        if name:
            await asyncio.to_thread(store.save_name, actor, clean_name(name))
    except (sqlite3.Error, OSError):
        logger.warning("%s 昵称暂未保存", log_prefix)


async def resolve_names(snapshot, event, store):
    """仅补全榜上缺失昵称；查询失败保留匿名标识，不阻止出榜。"""
    platform_name = getattr(event, 'get_platform_name', lambda: '')()
    client = getattr(event, 'bot', None)
    if platform_name != 'aiocqhttp' or client is None:
        return snapshot
    semaphore = asyncio.Semaphore(3)
    async def resolve(entry):
        if entry.name or not entry.user_id.isdecimal():
            return entry
        try:
            async with semaphore:
                result = await asyncio.wait_for(client.get_stranger_info(user_id=int(entry.user_id)), 2)
            name = result.get('nickname') if isinstance(result, dict) else None
            if not isinstance(name, str) or not name.strip():
                return entry
            name = clean_name(name)
            await asyncio.to_thread(store.save_name, entry.actor, name)
            return replace(entry, name=name)
        except Exception:
            return entry
    return replace(snapshot, entries=list(await asyncio.gather(*(resolve(e) for e in snapshot.entries))))
