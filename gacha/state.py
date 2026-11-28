"""招募钱包、统计和库存的连接内读写操作。"""

import sqlite3
from dataclasses import dataclass

from .collection import AcquisitionOutcome, apply_acquisition
from .rewards import WalletBalance, compute_wallet_balance


@dataclass(frozen=True)
class PullStatsRecord:
    total_pulls: int
    total_ssr: int
    total_sr: int
    total_r: int
    current_no_ssr_streak: int
    max_no_ssr_streak: int
    max_ssr_in_ten_pull: int
    mold_count: int
    mileage_exchange_count: int


@dataclass(frozen=True)
class InventoryItemRecord:
    character_id: int
    total_obtained: int
    first_obtained_at: str
    mlb_at: str | None
    core_max_at: str | None
    last_obtained_at: str


def read_wallet(con: sqlite3.Connection, actor: str) -> WalletBalance:
    row = con.execute(
        """SELECT checkin_count, consumed_tickets, golden_mileage, body_labels
           FROM gacha_wallet WHERE actor=?""",
        (actor,),
    ).fetchone()
    if not row:
        return compute_wallet_balance(0, 0, 0, 0)
    return compute_wallet_balance(int(row[0]), int(row[1]), int(row[2]), int(row[3]))

def read_stats(con: sqlite3.Connection, actor: str) -> PullStatsRecord:
    row = con.execute(
        """SELECT total_pulls, total_ssr, total_sr, total_r,
                  current_no_ssr_streak, max_no_ssr_streak,
                  max_ssr_in_ten_pull, mold_count, mileage_exchange_count
           FROM gacha_pull_stats WHERE actor=?""",
        (actor,),
    ).fetchone()
    if not row:
        return PullStatsRecord(0, 0, 0, 0, 0, 0, 0, 0, 0)
    return PullStatsRecord(*(int(x) for x in row))

def record_inventory_update(
    con: sqlite3.Connection,
    actor: str,
    character_id: int,
    rarity: str,
    now_iso: str,
) -> AcquisitionOutcome:
    inv_row = con.execute(
        "SELECT total_obtained, mlb_at, core_max_at FROM gacha_inventory WHERE actor=? AND character_id=?",
        (actor, character_id),
    ).fetchone()
    before_count = int(inv_row[0]) if inv_row else 0
    outcome = apply_acquisition(rarity, before_count)

    if inv_row:
        mlb_at = inv_row[1] if inv_row[1] is not None else (now_iso if outcome.reached_mlb else None)
        core_max_at = (
            inv_row[2] if inv_row[2] is not None else (now_iso if outcome.reached_core_max else None)
        )
        con.execute(
            """UPDATE gacha_inventory
               SET total_obtained=?, mlb_at=?, core_max_at=?, last_obtained_at=?
               WHERE actor=? AND character_id=?""",
            (outcome.after_count, mlb_at, core_max_at, now_iso, actor, character_id),
        )
    else:
        con.execute(
            """INSERT INTO gacha_inventory(
                   actor, character_id, total_obtained,
                   first_obtained_at, mlb_at, core_max_at, last_obtained_at
               ) VALUES (?, ?, 1, ?, NULL, NULL, ?)""",
            (actor, character_id, now_iso, now_iso),
        )
    return outcome

def read_inventory(con: sqlite3.Connection, actor: str) -> dict[int, InventoryItemRecord]:
    rows = con.execute(
        """SELECT character_id, total_obtained, first_obtained_at, mlb_at, core_max_at, last_obtained_at
           FROM gacha_inventory WHERE actor=?""",
        (actor,),
    ).fetchall()
    return {
        int(r[0]): InventoryItemRecord(
            character_id=int(r[0]),
            total_obtained=int(r[1]),
            first_obtained_at=str(r[2]),
            mlb_at=str(r[3]) if r[3] is not None else None,
            core_max_at=str(r[4]) if r[4] is not None else None,
            last_obtained_at=str(r[5]),
        )
        for r in rows
    }


def write_wallet(con: sqlite3.Connection, actor: str, wallet: WalletBalance, now_iso: str) -> None:
    con.execute(
        """INSERT INTO gacha_wallet(
               actor, checkin_count, consumed_tickets, golden_mileage, body_labels, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(actor) DO UPDATE SET
               consumed_tickets = excluded.consumed_tickets,
               golden_mileage = excluded.golden_mileage,
               body_labels = excluded.body_labels,
               updated_at = excluded.updated_at""",
        (actor, wallet.checkin_count, wallet.consumed_tickets, wallet.golden_mileage, wallet.body_labels, now_iso),
    )


def write_stats(con: sqlite3.Connection, actor: str, stats: PullStatsRecord, now_iso: str) -> None:
    con.execute(
        """INSERT INTO gacha_pull_stats(
               actor, total_pulls, total_ssr, total_sr, total_r,
               current_no_ssr_streak, max_no_ssr_streak, max_ssr_in_ten_pull,
               mold_count, mileage_exchange_count, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(actor) DO UPDATE SET
               total_pulls = excluded.total_pulls,
               total_ssr = excluded.total_ssr,
               total_sr = excluded.total_sr,
               total_r = excluded.total_r,
               current_no_ssr_streak = excluded.current_no_ssr_streak,
               max_no_ssr_streak = excluded.max_no_ssr_streak,
               max_ssr_in_ten_pull = excluded.max_ssr_in_ten_pull,
               mold_count = excluded.mold_count,
               mileage_exchange_count = excluded.mileage_exchange_count,
               updated_at = excluded.updated_at""",
        (
            actor, stats.total_pulls, stats.total_ssr, stats.total_sr, stats.total_r,
            stats.current_no_ssr_streak, stats.max_no_ssr_streak, stats.max_ssr_in_ten_pull,
            stats.mold_count, stats.mileage_exchange_count, now_iso,
        ),
    )
