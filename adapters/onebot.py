"""OneBot 11 的消息路由、跨容器图片与撤回。"""

import asyncio
import base64
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OneBotDelivery:
    bot: Any
    recipient: str
    is_group: bool
    routing: dict[str, Any]

    @classmethod
    def from_event(cls, event, *, recruitment: bool = False):
        if getattr(event, "get_platform_name", lambda: "")() != "aiocqhttp":
            return None
        bot = getattr(event, "bot", None)
        if bot is None or (recruitment and not hasattr(bot, "delete_msg")):
            return None
        group_id = str(getattr(event, "get_group_id", lambda: None)() or "")
        user_id = str(event.get_sender_id() or "")
        if recruitment:
            # 招募沿用原适配器的群号与私聊资格判断。
            is_group = group_id.isdigit()
            recipient = group_id if is_group else user_id
            valid = recipient.isdigit()
        else:
            is_group = bool(group_id)
            recipient = group_id or user_id
            valid = recipient.isdecimal()
        if not valid:
            return None
        raw_event = getattr(getattr(event, "message_obj", None), "raw_message", None)
        self_id = raw_event.get("self_id") if hasattr(raw_event, "get") else None
        return cls(bot, recipient, is_group, {"self_id": self_id} if self_id else {})

    async def send(self, message: list[dict[str, Any]], timeout: float) -> int | None:
        recipient = int(self.recipient)
        pending = (
            self.bot.send_group_msg(group_id=recipient, message=message, **self.routing)
            if self.is_group else self.bot.send_private_msg(user_id=recipient, message=message, **self.routing)
        )
        result = await asyncio.wait_for(pending, timeout)
        return result.get("message_id") if isinstance(result, dict) else None

    async def recall(self, message_id: int, timeout: float):
        await asyncio.wait_for(self.bot.delete_msg(message_id=message_id, **self.routing), timeout)


def image_segment(payload: bytes) -> dict[str, Any]:
    # AstrBot 与 NapCat 可能在不同容器，直接传输图片数据。
    return {"type": "image", "data": {"file": "base64://" + base64.b64encode(payload).decode("ascii")}}
