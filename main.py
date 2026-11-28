"""AstrBot 打卡月历入口。"""

import re

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .adapters.checkin import handle_checkin, handle_history, help_text
from .adapters.recruitment import GACHA_ACTIONS, handle_recruitment
from .config import PluginSettings
from .runtime import PluginRuntime

TRIGGER_PATTERN = r"\A🦌\ufe0f?(?:\s+[\s\S]*)?\Z"


class CheckinCalendarPlugin(Star):
    def __init__(self, context: Context, config=None):
        super().__init__(context)
        settings = PluginSettings.from_mapping(config)
        data_dir = StarTools.get_data_dir("astrbot_plugin_checkin_calendar")
        self.runtime = PluginRuntime(data_dir, settings)

    async def terminate(self):
        await self.runtime.close()

    @filter.regex(TRIGGER_PATTERN)
    async def checkin(self, event: AstrMessageEvent):
        text = event.get_message_str().strip()
        if not re.fullmatch(TRIGGER_PATTERN, text):
            return
        _, *args = text.split()
        action = args[0] if args else ""
        if action == "历史":
            yield await handle_history(self.runtime, event, args[1:])
        elif action in GACHA_ACTIONS:
            reply = await handle_recruitment(self.runtime, event, action, args[1:])
            if reply is not None:
                yield reply
        elif len(args) > 2:
            yield event.plain_result(help_text(self.runtime))
        else:
            value = args[1] if len(args) > 1 else ""
            async for reply in handle_checkin(self.runtime, event, action, value):
                yield reply
