"""图鉴、统计、商店的图片卡片数据（失败时调用方退回纯文本）。"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..presentation import font_faces, shared_css, theme_class
from .assets import PortraitAssetResolver
from .queries import (
    CORPORATION_LABELS,
    PokedexEntry,
    PokedexPage,
    RecruitmentStats,
    ShopResult,
    format_local_time,
    query_pokedex,
    query_shop,
    query_stats,
)
from .repository import GOLDEN_MILEAGE_COST, MOLD_LABEL_COST
from .service import GachaService

STATIC_TEXT = (
    "妮姬收藏图鉴收藏已收录未解锁未拥有筛选第页共位统计个人招募里程与铸模商店"
    "可用十连资格打卡进度待抵扣累计正常招募抽实际出率理论期望偏差下一抽仓检概率算法"
    "连续未出当前历史最长单次最多完美铸模开启次黄金里程兑换金票躯体标签张截至暂无已核验当期名单"
    "SSRSRR★☆%·/:+-.()"
)


def _collect_text(obj: Any) -> str:
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return "".join(_collect_text(v) for k, v in obj.items() if k not in {"fonts", "base_css", "uri"})
    if isinstance(obj, (list, tuple)):
        return "".join(_collect_text(v) for v in obj)
    if isinstance(obj, (int, float)):
        return str(obj)
    return ""


def _finish(data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    data["base_css"] = shared_css()
    data["theme_class"] = theme_class(now)
    data["fonts"] = font_faces(_collect_text(data) + STATIC_TEXT)
    return data


def _portrait(resolver: PortraitAssetResolver, resource_id: int) -> tuple[str | None, str]:
    res = resolver.resolve(resource_id)
    if res.path is None:
        return None, "placeholder"
    try:
        raw = res.path.read_bytes()
    except OSError:
        return None, "placeholder"
    return "data:image/webp;base64," + base64.b64encode(raw).decode("ascii"), res.kind


def pokedex_payload(
    result: PokedexPage | PokedexEntry | str, resolver: PortraitAssetResolver,
) -> dict[str, Any] | None:
    if not isinstance(result, PokedexPage) or not result.entries:
        return None
    cards = []
    for entry in result.entries:
        char, item = entry.character, entry.inventory
        uri, kind = _portrait(resolver, char.resource_id)
        cards.append({
            "name": char.name_cn,
            "rarity": char.rarity,
            "corp": CORPORATION_LABELS.get(char.corporation, char.corporation),
            "owned": item is not None,
            "rank": entry.rank,
            "count": item.total_obtained if item else 0,
            "uri": uri,
            "kind": kind,
        })
    filter_label = result.filter_label or "全部已收录"
    count_label = f"{result.filtered_total} 位"
    if result.filter_label and not result.unowned_only:
        count_label = "已拥有 " + count_label
    progress = [
        {
            "rarity": rarity,
            "owned": result.owned[rarity],
            "total": total,
            "pct": round(result.owned[rarity] / total * 100, 1) if total else 0,
        }
        for rarity, total in result.totals.items()
    ]
    return _finish({
        "owned_total": result.owned_total,
        "all_total": result.catalog_total,
        "progress": progress,
        "filter": f"{filter_label} · {count_label}",
        "page": result.page,
        "pages": result.pages,
        "cards": cards,
    })


def build_pokedex_payload(
    service: GachaService, actor: str, args: list[str], resolver: PortraitAssetResolver, *, page_size: int = 20,
) -> dict[str, Any] | None:
    return pokedex_payload(query_pokedex(service, actor, args, page_size=page_size), resolver)


def stats_payload(result: RecruitmentStats) -> dict[str, Any]:
    stats, wallet = result.pulls, result.wallet
    actual = f"{result.actual_ssr_percent:.2f}%" if result.actual_ssr_percent is not None else "—"
    return _finish({
        "tickets": wallet.available_tickets,
        "checkin_progress": wallet.checkin_progress,
        "debt": wallet.debt_tickets,
        "total_pulls": stats.total_pulls,
        "ssr": stats.total_ssr,
        "sr": stats.total_sr,
        "r": stats.total_r,
        "ssr_pct": result.percentage(stats.total_ssr),
        "sr_pct": result.percentage(stats.total_sr),
        "r_pct": result.percentage(stats.total_r),
        "actual_rate": actual,
        "expected": f"{result.expected_ssr:.2f}",
        "deviation": f"{result.ssr_deviation:+.2f}",
        "next_rate": f"{result.next_ssr_percent:.2f}%",
        "algorithm": result.algorithm,
        "streak": stats.current_no_ssr_streak,
        "max_streak": stats.max_no_ssr_streak,
        "max_ssr_ten": stats.max_ssr_in_ten_pull,
        "mold_count": stats.mold_count,
        "exchange_count": stats.mileage_exchange_count,
    })


def build_stats_payload(service: GachaService, actor: str) -> dict[str, Any]:
    return stats_payload(query_stats(service, actor))


def shop_payload(
    result: ShopResult, now: datetime, tz: ZoneInfo, resolver: PortraitAssetResolver,
) -> dict[str, Any]:
    wallet = result.wallet
    ups = []
    for offer in result.offers:
        uri, kind = _portrait(resolver, offer.character.resource_id) if offer.character else (None, "placeholder")
        ups.append({
            "name": offer.display_name,
            "banner": offer.entry.banner_name,
            "until": format_local_time(offer.entry.effective_until, tz),
            "uri": uri,
            "kind": kind,
        })
    if result.unavailable is not None:
        note = f"黄金里程兑换暂不可用（{result.unavailable}）"
    elif ups:
        note = ""
    else:
        note = "当前暂无已核验的当期 UP 兑换名单。"
    return _finish({
        "mileage": wallet.golden_mileage,
        "labels": wallet.body_labels,
        "tickets": wallet.available_tickets,
        "checkin_progress": wallet.checkin_progress,
        "debt": wallet.debt_tickets,
        "mold_pct": round(min(100, wallet.body_labels / MOLD_LABEL_COST * 100), 1),
        "mileage_pct": round(min(100, wallet.golden_mileage / GOLDEN_MILEAGE_COST * 100), 1),
        "ups": ups,
        "note": note,
    }, now)


def build_shop_payload(
    service: GachaService, actor: str, now: datetime, tz: ZoneInfo, resolver: PortraitAssetResolver,
) -> dict[str, Any]:
    return shop_payload(query_shop(service, actor, now), now, tz, resolver)
