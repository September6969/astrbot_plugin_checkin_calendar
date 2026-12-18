"""从同一个月快照生成月历数据和文字回退，不进行打卡写操作。"""

import base64
import calendar
import json
import math
import re
import unicodedata
from functools import lru_cache
from datetime import date, datetime
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

from .application.checkin import ChangeResult, StatusSnapshot
from .store import MonthSnapshot

ROOT = Path(__file__).resolve().parent
BEIJING_TZ = ZoneInfo("Asia/Shanghai")


def is_night_beijing(now: datetime | None = None) -> bool:
    """按北京时间判断当前是否为夜间（18:00–次日 05:59 为深色模式，06:00–17:59 为浅色模式）。"""
    current = datetime.now(BEIJING_TZ) if now is None else now.astimezone(BEIJING_TZ)
    return current.hour < 6 or current.hour >= 18


def theme_class(now: datetime | None = None) -> str:
    return "theme-dark" if is_night_beijing(now) else "theme-light"


def clean_name(name: str) -> str:
    return "".join(c for c in str(name) if unicodedata.category(c)[0] != "C").strip()[:40] or "我"


def parse_month(value: str, today: date) -> str:
    value = value or today.strftime("%Y-%m")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        raise ValueError("月份请填写 YYYY-MM，例如 2026-10")
    try:
        year, month = map(int, value.split("-"))
        date(year, month, 1)
    except ValueError:
        raise ValueError("月份无效，请填写 0001-01 至 9998-12") from None
    if not 1 <= year <= 9998:
        raise ValueError("年份需在 0001 至 9998 之间")
    return value


@lru_cache(maxsize=1)
def font_index() -> dict:
    return json.loads((ROOT / "assets/fonts/index.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=128)
def font_data(filename: str) -> str:
    return "data:font/woff2;base64," + base64.b64encode((ROOT / "assets/fonts" / filename).read_bytes()).decode("ascii")


def font_faces(text: str) -> list[dict]:
    """静态文案使用基本分片，昵称等动态文本只加载包含所需字形的分片。"""
    index = font_index()
    common = set(index["base_codepoints"])
    blocks = sorted({ord(char) // 256 for char in text if ord(char) not in common})
    entries = [index["base"]] + [index["blocks"][str(block)] for block in blocks if str(block) in index["blocks"]]
    return [{"data": font_data(entry["file"]), "unicode_range": entry["unicode_range"]} for entry in entries]


@lru_cache(maxsize=1)
def shared_css() -> str:
    """抽卡、排行、历史等深色卡片共用的设计变量与基础样式。"""
    return (ROOT / "templates/_card_base.css").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def background_data() -> str | None:
    """装饰立绘随包提供；素材缺失时仍可显示完整月历。"""
    path = ROOT / "assets/arcana.webp"
    return "data:image/webp;base64," + base64.b64encode(path.read_bytes()).decode("ascii") if path.is_file() else None


def payload(snapshot: MonthSnapshot, name: str, today: date, timezone: str, message: str = "") -> dict:
    year, month = map(int, snapshot.month.split("-"))
    weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)
    return {
        "name": clean_name(name), "heading": f"{clean_name(name)}本月的🦌馆足迹", "month": snapshot.month,
        "title": f"{year} 年 {month} 月", "total": snapshot.total, "active_days": snapshot.days,
        "total_font": min(32, max(12, 240 // (len(str(snapshot.total)) + 2))),
        "today_font": min(32, max(12, 240 // (len(str(snapshot.counts.get(today.day, 0))) + 2))),
        "message": message, "timezone": timezone,
        "current_month": today.strftime("%Y-%m") == snapshot.month,
        "today_count": snapshot.counts.get(today.day, 0) if today.strftime("%Y-%m") == snapshot.month else None,
        "weekdays": ["一", "二", "三", "四", "五", "六", "日"],
        "weeks": [[{
            "day": day, "count": snapshot.counts.get(day, 0),
            "level": min(snapshot.counts.get(day, 0), 5),
            "today": bool(day and date(year, month, day) == today),
            "future": bool(day and date(year, month, day) > today),
        } for day in week] for week in weeks],
        "fonts": font_faces(clean_name(name) + message),
        "background_art": background_data(),
        "theme_class": theme_class(),
    }


def text_summary(snapshot: MonthSnapshot, name: str, timezone: str, message: str = "") -> str:
    details = "、".join(f"{day}日 {count}次" for day, count in sorted(snapshot.counts.items())) or "这个月还没有记录"
    return "\n".join(part for part in [message, f"{clean_name(name)}本月的🦌馆足迹 · {snapshot.month}", f"累计 {snapshot.total} 次，打卡 {snapshot.days} 天", details, f"日期时区：{timezone}", "查看：🦌 月历　撤销今天最近一次：🦌 撤销"] if part)


def format_probability(percent: float, *, decimal_places: int = 1) -> str:
    """显示精度不参与抽签，微小非零概率不能标成零。"""
    if percent == 0:
        return "0%"
    minimum = 10 ** -decimal_places
    if percent < minimum:
        return f"<{minimum:.{decimal_places}f}%"
    return f"{percent:.{decimal_places}f}%"


_CHECKIN_REPLAY = "这条消息已处理，未重复计数或撤销"


def checkin_blast_notice(result: ChangeResult, now: datetime, timezone: ZoneInfo) -> str:
    until = datetime.fromisoformat(cast(str, result.available_at))
    remaining = max(0, math.ceil((until - now).total_seconds()))
    hours, seconds = divmod(remaining, 3600)
    minutes, seconds = divmod(seconds, 60)
    deadline = until.astimezone(timezone).strftime("%m-%d %H:%M:%S")
    if result.status == "blasted":
        message = f"💥 炸膛了！本次概率 {format_probability(result.risk_percent)}，本次不计数。"
    else:
        message = "还在炸膛冷却中，歇会儿吧！本次不计数，也不会延长冷却。"
    message += f"\n冷却至 {deadline}（{timezone.key}），剩余{hours}小时{minutes}分钟{seconds}秒。"
    if result.replay:
        message = "这条消息已处理，以下为当时结果，不会重新抽签或延长冷却。\n" + message
        if not remaining:
            message += "\n该次冷却已结束；请发送新消息查询或记录。"
    return message


def checkin_cooldown_notice(result: ChangeResult, now: datetime, cooldown_minutes: int) -> str:
    remaining = max(1, math.ceil((datetime.fromisoformat(cast(str, result.available_at)) - now).total_seconds()))
    hours, seconds = divmod(remaining, 3600)
    minutes, seconds = divmod(seconds, 60)
    wait = (f"{hours}小时" if hours else "") + (f"{minutes}分钟" if minutes else "") + (f"{seconds}秒" if seconds else "")
    message = f"注意身体，歇会儿吧！（每{cooldown_minutes}分钟只能记录一次哦）\n还需等待{wait}。"
    return _CHECKIN_REPLAY if result.replay else message


def checkin_change_message(result: ChangeResult) -> str:
    message = {"added": "记录成功", "undone": "已撤销今天最近一次", "empty": "今天没有可撤销的记录"}[result.status]
    if result.status == "added" and result.risk_percent:
        message += f"（本次炸膛概率 {format_probability(result.risk_percent)}，未触发）"
    return _CHECKIN_REPLAY if result.replay else message


def checkin_status_message(state: StatusSnapshot, timezone: ZoneInfo) -> str:
    message = f"下次有效打卡炸膛概率：{format_probability(state.risk_percent)} · 当天 {state.today_count} 次 · 近72小时 {state.recent_count} 次（含已撤销）"
    if state.available_at:
        deadline = datetime.fromisoformat(state.available_at).astimezone(timezone).strftime("%m-%d %H:%M:%S")
        message += f"\n{'炸膛' if state.blast_cooling else '普通'}冷却至 {deadline}（{timezone.key}）"
    else:
        message += "\n当前无冷却。"
    return message
