"""招募命令共享的只读查询与展示数据。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .catalog import CharacterRecord, GoldenMileageEntry, PoolUnavailableError
from .collection import enhancement_sort_key, format_collection_rank
from .repository import InventoryItemRecord, PullStatsRecord, SessionSlotRecord, TenPullRecord
from .rewards import WalletBalance
from .service import GachaService

CORPORATION_ALIASES = {
    "极乐净土": "ELYSION",
    "ELYSION": "ELYSION",
    "米西利斯": "MISSILIS",
    "MISSILIS": "MISSILIS",
    "泰特拉": "TETRA",
    "TETRA": "TETRA",
    "朝圣者": "PILGRIM",
    "PILGRIM": "PILGRIM",
    "反常": "ABNORMAL",
    "ABNORMAL": "ABNORMAL",
}

CORPORATION_LABELS = {
    "ELYSION": "极乐净土",
    "MISSILIS": "米西利斯",
    "TETRA": "泰特拉",
    "PILGRIM": "朝圣者",
    "ABNORMAL": "反常",
}

RARITY_ORDER = {"SSR": 0, "SR": 1, "R": 2}


def format_local_time(utc_iso: str, tz: ZoneInfo) -> str:
    return datetime.fromisoformat(utc_iso).astimezone(tz).strftime("%Y-%m-%d %H:%M")


def parse_page_token(token: str) -> int:
    if not token.isdecimal() or int(token) < 1:
        raise ValueError("页码必须为大于等于 1 的正整数。")
    return int(token)


def ambiguous_names(characters: list[CharacterRecord]) -> str:
    names = "、".join(character.name_cn for character in characters[:10])
    more = f" 等共 {len(characters)} 位" if len(characters) > 10 else ""
    return f"匹配到多位角色，请指定完整名称：{names}{more}"


@dataclass(frozen=True)
class PokedexEntry:
    character: CharacterRecord
    inventory: InventoryItemRecord | None

    @property
    def rank(self) -> str:
        if self.inventory is None:
            return "未解锁"
        return format_collection_rank(self.character.rarity, self.inventory.total_obtained)


@dataclass(frozen=True)
class PokedexPage:
    owned_total: int
    catalog_total: int
    totals: dict[str, int]
    owned: dict[str, int]
    filter_label: str
    unowned_only: bool
    filtered_total: int
    page: int
    pages: int
    entries: tuple[PokedexEntry, ...]


def query_pokedex(
    service: GachaService, actor: str, args: list[str], *, page_size: int = 20,
) -> PokedexPage | PokedexEntry | str:
    snapshot = service.catalog.snapshot
    inventory = service.repo.get_inventory(actor)
    page = 1
    rarity_filter = corporation_filter = None
    unowned_only = False
    if args:
        token = args[0].strip()
        upper = token.upper()
        try:
            if len(args) == 1 and args[0].isdecimal():
                page = parse_page_token(args[0])
            else:
                if upper in RARITY_ORDER:
                    rarity_filter = upper
                elif token in CORPORATION_ALIASES or upper in CORPORATION_ALIASES:
                    corporation_filter = CORPORATION_ALIASES.get(token) or CORPORATION_ALIASES[upper]
                elif token == "未拥有":
                    unowned_only = True
                else:
                    name = " ".join(args).strip()
                    matches = service.catalog.find_characters_by_name(name, snapshot=snapshot)
                    if not matches:
                        return f"图鉴中未找到角色：{name}"
                    if len(matches) > 1:
                        return ambiguous_names(matches)
                    character = matches[0]
                    return PokedexEntry(character, inventory.get(character.character_id))
                if len(args) > 2:
                    return "用法：🦌 图鉴 [页码 | SSR/SR/R | 企业 | 未拥有 | 角色名]"
                if len(args) == 2:
                    page = parse_page_token(args[1])
        except ValueError as exc:
            return str(exc)

    totals = dict.fromkeys(RARITY_ORDER, 0)
    owned = dict.fromkeys(RARITY_ORDER, 0)
    filtered = []
    for character in snapshot.characters:
        item = inventory.get(character.character_id)
        totals[character.rarity] += 1
        owned[character.rarity] += item is not None
        if (item is None) != unowned_only:
            continue
        if rarity_filter and character.rarity != rarity_filter:
            continue
        if corporation_filter and character.corporation != corporation_filter:
            continue
        filtered.append(character)

    filtered.sort(key=lambda char: (
        RARITY_ORDER[char.rarity],
        0 if unowned_only else -enhancement_sort_key(char.rarity, inventory[char.character_id].total_obtained),
        char.character_id,
    ))
    pages = (len(filtered) + page_size - 1) // page_size
    if filtered and page > pages:
        return f"页码超出范围，当前筛选共 {pages} 页。"
    label = rarity_filter or CORPORATION_LABELS.get(corporation_filter, corporation_filter)
    if unowned_only:
        label = "未拥有"
    start = (page - 1) * page_size
    entries = tuple(
        PokedexEntry(character, inventory.get(character.character_id))
        for character in filtered[start : start + page_size]
    )
    return PokedexPage(
        len(inventory), len(snapshot.characters), totals, owned, label or "", unowned_only,
        len(filtered), page, pages, entries,
    )


@dataclass(frozen=True)
class RecruitmentStats:
    pulls: PullStatsRecord
    wallet: WalletBalance
    actual_ssr_percent: float | None
    expected_ssr: float
    ssr_deviation: float
    next_ssr_percent: float
    algorithm: str

    def percentage(self, count: int) -> float:
        if not self.pulls.total_pulls:
            return 0
        return round(count / self.pulls.total_pulls * 100, 2)


def query_stats(service: GachaService, actor: str) -> RecruitmentStats:
    stats, wallet = service.repo.get_stats_and_wallet(actor)
    model = service.engine.model
    next_rates = model.compute_rates(stats.total_pulls, stats.total_ssr)
    actual = stats.total_ssr / stats.total_pulls * 100 if stats.total_pulls else None
    expected = 0.04 * stats.total_pulls
    return RecruitmentStats(stats, wallet, actual, expected, expected - stats.total_ssr,
                            next_rates.p_ssr * 100, model.algorithm_version)


@dataclass(frozen=True)
class MileageOffer:
    entry: GoldenMileageEntry
    character: CharacterRecord | None

    @property
    def display_name(self) -> str:
        return self.character.name_cn if self.character else f"ID:{self.entry.character_id}"


@dataclass(frozen=True)
class ShopResult:
    wallet: WalletBalance
    offers: tuple[MileageOffer, ...]
    unavailable: str | None = None


def query_shop(service: GachaService, actor: str, now: datetime) -> ShopResult:
    wallet = service.repo.get_wallet(actor)
    try:
        snapshot = service.catalog.snapshot
        active = service.catalog.get_active_golden_mileage(now, snapshot=snapshot)
    except PoolUnavailableError as exc:
        return ShopResult(wallet, (), str(exc))
    if not active:
        return ShopResult(wallet, ())
    characters = service.catalog.lookup_characters((entry.character_id for entry in active), snapshot=snapshot)
    return ShopResult(wallet, tuple(MileageOffer(entry, characters.get(entry.character_id)) for entry in active))


@dataclass(frozen=True)
class TenPullItem:
    slot: SessionSlotRecord
    character: CharacterRecord | None

    @property
    def name(self) -> str:
        return self.character.name_cn if self.character is not None else f"ID:{self.slot.character_id}"

    @property
    def rank(self) -> str:
        return format_collection_rank(self.slot.rarity, self.slot.after_count)

    @property
    def full_limit_break(self) -> bool:
        return (self.slot.rarity, self.slot.after_count) in {("SSR", 4), ("SR", 3)}


@dataclass(frozen=True)
class TenPullResult:
    record: TenPullRecord
    items: tuple[TenPullItem, ...]


def resolve_ten_pull(service: GachaService, record: TenPullRecord) -> TenPullResult:
    characters = service.catalog.lookup_characters(slot.character_id for slot in record.slots)
    return TenPullResult(record, tuple(TenPullItem(slot, characters.get(slot.character_id)) for slot in record.slots))
