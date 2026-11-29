"""招募 schema 与上线前打卡记录的截断迁移。"""

import sqlite3

GACHA_SCHEMA_VERSION = 1


def ensure_gacha_schema(con: sqlite3.Connection, now_iso: str) -> None:
    """在调用方事务内执行幂等 Gacha 表结构迁移与上线基线边界记录。"""
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_migrations (
               version INTEGER PRIMARY KEY,
               applied_at TEXT NOT NULL
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_meta (
               key TEXT PRIMARY KEY,
               value TEXT NOT NULL
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_wallet (
               actor TEXT PRIMARY KEY,
               checkin_count INTEGER NOT NULL DEFAULT 0 CHECK(checkin_count >= 0),
               consumed_tickets INTEGER NOT NULL DEFAULT 0 CHECK(consumed_tickets >= 0),
               golden_mileage INTEGER NOT NULL DEFAULT 0 CHECK(golden_mileage >= 0),
               body_labels INTEGER NOT NULL DEFAULT 0 CHECK(body_labels >= 0),
               updated_at TEXT NOT NULL
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_reward_ledger (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               actor TEXT NOT NULL,
               event_type TEXT NOT NULL CHECK(event_type IN ('checkin_add','checkin_undo','ten_pull_consume')),
               entry_id INTEGER,
               session_id INTEGER,
               delta_checkins INTEGER NOT NULL DEFAULT 0,
               delta_tickets INTEGER NOT NULL DEFAULT 0,
               created_at TEXT NOT NULL,
               UNIQUE(event_type, entry_id)
           )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS gacha_reward_ledger_actor_idx ON gacha_reward_ledger(actor, id)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_pull_stats (
               actor TEXT PRIMARY KEY,
               total_pulls INTEGER NOT NULL DEFAULT 0 CHECK(total_pulls >= 0),
               total_ssr INTEGER NOT NULL DEFAULT 0 CHECK(total_ssr >= 0),
               total_sr INTEGER NOT NULL DEFAULT 0 CHECK(total_sr >= 0),
               total_r INTEGER NOT NULL DEFAULT 0 CHECK(total_r >= 0),
               current_no_ssr_streak INTEGER NOT NULL DEFAULT 0 CHECK(current_no_ssr_streak >= 0),
               max_no_ssr_streak INTEGER NOT NULL DEFAULT 0 CHECK(max_no_ssr_streak >= 0),
               max_ssr_in_ten_pull INTEGER NOT NULL DEFAULT 0 CHECK(max_ssr_in_ten_pull >= 0),
               mold_count INTEGER NOT NULL DEFAULT 0 CHECK(mold_count >= 0),
               mileage_exchange_count INTEGER NOT NULL DEFAULT 0 CHECK(mileage_exchange_count >= 0),
               updated_at TEXT NOT NULL
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_inventory (
               actor TEXT NOT NULL,
               character_id INTEGER NOT NULL,
               total_obtained INTEGER NOT NULL CHECK(total_obtained >= 1),
               first_obtained_at TEXT NOT NULL,
               mlb_at TEXT,
               core_max_at TEXT,
               last_obtained_at TEXT NOT NULL,
               PRIMARY KEY(actor, character_id)
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_sessions (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               actor TEXT NOT NULL,
               idempotency_key TEXT NOT NULL,
               snapshot_version TEXT NOT NULL,
               snapshot_sha256 TEXT NOT NULL,
               algorithm_version TEXT NOT NULL,
               ssr_count INTEGER NOT NULL CHECK(ssr_count >= 0),
               sr_count INTEGER NOT NULL CHECK(sr_count >= 0),
               r_count INTEGER NOT NULL CHECK(r_count >= 0),
               mileage_gained INTEGER NOT NULL DEFAULT 10,
               labels_gained INTEGER NOT NULL DEFAULT 0,
               created_at TEXT NOT NULL,
               CHECK(ssr_count + sr_count + r_count = 10),
               UNIQUE(actor, idempotency_key)
           )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS gacha_sessions_actor_idx ON gacha_sessions(actor, id DESC)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_results (
               session_id INTEGER NOT NULL REFERENCES gacha_sessions(id),
               slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 10),
               character_id INTEGER NOT NULL,
               rarity TEXT NOT NULL CHECK(rarity IN ('R','SR','SSR')),
               p_ssr_ppm INTEGER NOT NULL,
               p_sr_ppm INTEGER NOT NULL,
               p_r_ppm INTEGER NOT NULL,
               before_count INTEGER NOT NULL CHECK(before_count >= 0),
               after_count INTEGER NOT NULL CHECK(after_count >= 1),
               outcome_tag TEXT NOT NULL,
               labels_gained INTEGER NOT NULL DEFAULT 0 CHECK(labels_gained >= 0),
               PRIMARY KEY(session_id, slot)
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS gacha_acquisitions (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               actor TEXT NOT NULL,
               character_id INTEGER NOT NULL,
               rarity TEXT NOT NULL CHECK(rarity IN ('R','SR','SSR')),
               source TEXT NOT NULL CHECK(source IN ('ten_pull','mold','golden_mileage')),
               session_id INTEGER REFERENCES gacha_sessions(id),
               slot INTEGER,
               idempotency_key TEXT,
               before_count INTEGER NOT NULL CHECK(before_count >= 0),
               after_count INTEGER NOT NULL CHECK(after_count >= 1),
               outcome_tag TEXT NOT NULL,
               labels_delta INTEGER NOT NULL DEFAULT 0,
               mileage_delta INTEGER NOT NULL DEFAULT 0,
               created_at TEXT NOT NULL
           )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS gacha_acquisitions_char_idx ON gacha_acquisitions(actor, character_id, id DESC)"
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS gacha_acquisitions_idem_idx
           ON gacha_acquisitions(actor, source, idempotency_key)
           WHERE idempotency_key IS NOT NULL"""
    )

    applied = con.execute(
        "SELECT 1 FROM gacha_migrations WHERE version=?",
        (GACHA_SCHEMA_VERSION,),
    ).fetchone()
    if not applied:
        has_entries = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entries'"
        ).fetchone()
        cutoff_id = 0
        if has_entries:
            row = con.execute("SELECT COALESCE(MAX(id), 0) FROM entries").fetchone()
            cutoff_id = int(row[0]) if row else 0
        con.execute(
            "INSERT OR IGNORE INTO gacha_meta(key, value) VALUES ('cutoff_entry_id', ?)",
            (str(cutoff_id),),
        )
        con.execute(
            "INSERT INTO gacha_migrations(version, applied_at) VALUES (?, ?)",
            (GACHA_SCHEMA_VERSION, now_iso),
        )
