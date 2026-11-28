"""签到风险的纯计算规则。"""

import math
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone


SHORT_HALF_LIFE_HOURS = 6.0
LONG_HALF_LIFE_HOURS = 36.0
RISK_SCALE = 4.0
DRAW_RESOLUTION = 1_000_000
DEFAULT_BLAST_MAX_PERCENT = 80


def blast_probability(short_load: float, long_load: float, max_percent: float = DEFAULT_BLAST_MAX_PERCENT) -> float:
    """双时间尺度负荷经 Weibull 累积风险映射，使用 expm1 保留低风险精度。"""
    load = 0.75 * short_load + 0.25 * long_load
    return max_percent * -math.expm1(-(load / RISK_SCALE) ** 2)


def historical_risk(successes: Iterable[datetime], now: datetime, max_percent: float) -> tuple[int, int, float]:
    """按原始顺序累计历史风险，保持撤销前后的历史负荷一致。"""
    utc_now = now.astimezone(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    recent_start = utc_now - timedelta(hours=72)
    # 全部成功记录按绝对时间衰减，不按午夜或72小时硬截断；撤销不消除负荷。
    short_terms, long_terms = [], []
    today = recent = 0
    for when in successes:
        if when > utc_now:
            continue
        age_hours = (utc_now - when).total_seconds() / 3600
        short_terms.append(2.0 ** (-age_hours / SHORT_HALF_LIFE_HOURS))
        long_terms.append(2.0 ** (-age_hours / LONG_HALF_LIFE_HOURS))
        today += when >= day_start
        recent += when > recent_start
    probability = blast_probability(math.fsum(short_terms), math.fsum(long_terms), max_percent)
    return today, recent, probability
