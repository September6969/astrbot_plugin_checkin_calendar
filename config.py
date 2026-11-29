"""AstrBot 插件配置的默认值、解析与校验。"""

import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from .roulette import ROULETTE_MIN_VIEW_SECONDS
from .store import (
    DEFAULT_BLAST_COOLDOWN_MINUTES,
    DEFAULT_BLAST_MAX_PERCENT,
    DEFAULT_COOLDOWN_MINUTES,
    MAX_COOLDOWN_MINUTES,
    bounded_int,
)


def valid_qq(value: str) -> bool:
    return re.fullmatch(r"[1-9][0-9]{4,11}", value) is not None


def _bounded_seconds(value, default: float, maximum: float) -> float:
    try:
        return max(0.0, min(maximum, float(value)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class PluginSettings:
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("Asia/Shanghai"))
    cooldown: int = DEFAULT_COOLDOWN_MINUTES
    blast_cooldown_minutes: int = DEFAULT_BLAST_COOLDOWN_MINUTES
    blast_max_percent: int = DEFAULT_BLAST_MAX_PERCENT
    cooldown_reset_admin_qq: str = ""
    roulette_enabled: bool = True
    roulette_delay_seconds: float = ROULETTE_MIN_VIEW_SECONDS
    gacha_gif_enabled: bool = True
    gacha_gif_buffer_seconds: float = 1.0
    gacha_result_format: str = "webp"

    @classmethod
    def from_mapping(cls, config):
        config = config or {}
        admin_qq = str(config.get("cooldown_reset_admin_qq", "")).strip()
        result_format = str(config.get("gacha_result_format", "webp")).strip().lower()
        return cls(
            timezone=ZoneInfo(str(config.get("timezone", "Asia/Shanghai"))),
            cooldown=bounded_int(config.get("cooldown"), DEFAULT_COOLDOWN_MINUTES, 0, MAX_COOLDOWN_MINUTES),
            blast_cooldown_minutes=bounded_int(
                config.get("blast_cooldown_minutes"), DEFAULT_BLAST_COOLDOWN_MINUTES, 1, MAX_COOLDOWN_MINUTES,
            ),
            blast_max_percent=bounded_int(config.get("blast_max_percent"), DEFAULT_BLAST_MAX_PERCENT, 0, 100),
            cooldown_reset_admin_qq=admin_qq if valid_qq(admin_qq) else "",
            roulette_enabled=bool(config.get("roulette_enabled", True)),
            roulette_delay_seconds=_bounded_seconds(config.get("roulette_delay_seconds"), ROULETTE_MIN_VIEW_SECONDS, 15.0),
            gacha_gif_enabled=bool(config.get("gacha_gif_enabled", True)),
            gacha_gif_buffer_seconds=_bounded_seconds(config.get("gacha_gif_buffer_seconds"), 1.0, 5.0),
            gacha_result_format=result_format if result_format in {"webp", "jpeg"} else "webp",
        )
