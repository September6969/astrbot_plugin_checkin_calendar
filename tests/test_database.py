"""共库启动、写锁与跨域判定的回归。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest

from astrbot_plugin_checkin_calendar.database import connect
from astrbot_plugin_checkin_calendar.gacha.catalog import CatalogManager
from astrbot_plugin_checkin_calendar.gacha.repository import GachaRepository, InsufficientTicketsError
from astrbot_plugin_checkin_calendar.gacha.service import GachaService
from astrbot_plugin_checkin_calendar.runtime import open_stores
from test_history import ACTOR, ZONE
from test_history_migration import legacy, original_data

NOW = datetime(2026, 11, 26, 12, tzinfo=ZONE)
SNAPSHOT = Path(__file__).resolve().parents[1] / "assets/gacha/jp_pool_snapshot.json"


def schema(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall()


def test_shared_upgrade_rolls_back_both_schemas_and_preserves_cutoff(legacy, monkeypatch):
    old_data = original_data(legacy)
    old_schema = schema(legacy)
    initialize = GachaRepository.ensure_schema

    def fail_after_gacha_schema(con):
        initialize(con)
        raise sqlite3.OperationalError("模拟招募迁移故障")

    with monkeypatch.context() as fixtures:
        fixtures.setattr(GachaRepository, "ensure_schema", staticmethod(fail_after_gacha_schema))
        with pytest.raises(sqlite3.OperationalError, match="模拟招募迁移故障"):
            open_stores(legacy)
    assert schema(legacy) == old_schema
    assert original_data(legacy) == old_data

    store, repo = open_stores(legacy, cooldown_minutes=0, blast_max_percent=0)
    assert store.history(ACTOR, None, False, 1).matching == 4
    assert repo.get_wallet(ACTOR).checkin_count == 0
    assert store.change(ACTOR, "first", "add", NOW).status == "added"
    store, repo = open_stores(legacy, cooldown_minutes=0, blast_max_percent=0)
    assert store.history(ACTOR, None, False, 1).matching == 5
    assert repo.get_wallet(ACTOR).checkin_count == 1
    with closing(connect(legacy)) as con:
        assert con.execute("SELECT value FROM gacha_meta WHERE key='cutoff_entry_id'").fetchone() == ("2",)
        assert con.execute("SELECT version FROM history_migrations").fetchall() == [(1,)]
        assert con.execute("SELECT version FROM gacha_migrations").fetchall() == [(1,)]
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_busy_and_ledger_failures_do_not_save_partial_checkin(tmp_path, monkeypatch):
    path = tmp_path / "calendar.sqlite3"
    store, repo = open_stores(path)
    old_connect = store._connect

    def short_wait():
        con = old_connect()
        con.execute("PRAGMA busy_timeout=1")
        return con

    monkeypatch.setattr(store, "_connect", short_wait)
    with closing(connect(path)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            store.change(ACTOR, "same", "add", NOW)
    with closing(connect(path)) as con, con:
        con.execute(
            """CREATE TRIGGER fail_ledger BEFORE INSERT ON gacha_reward_ledger
               BEGIN SELECT RAISE(ABORT, 'ledger failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="ledger failure"):
        store.change(ACTOR, "same", "add", NOW)
    assert store.month(ACTOR, "2026-11").total == 0
    assert store.history(ACTOR, None, False, 1).matching == 0
    assert repo.get_wallet(ACTOR).checkin_count == 0
    with closing(connect(path)) as con, con:
        assert con.execute("SELECT * FROM receipts").fetchall() == []
        assert con.execute("SELECT * FROM gacha_reward_ledger").fetchall() == []
        con.execute("DROP TRIGGER fail_ledger")
    assert store.change(ACTOR, "same", "add", NOW).status == "added"
    assert store.change(ACTOR, "same", "add", NOW).replay
    assert repo.get_wallet(ACTOR).checkin_count == 1


def test_concurrent_undo_and_ten_pull_only_allow_serial_outcomes(tmp_path):
    path = tmp_path / "calendar.sqlite3"
    store, repo = open_stores(path, cooldown_minutes=0, blast_max_percent=0)
    service = GachaService(CatalogManager(SNAPSHOT), repo)
    for offset in (0, 1):
        assert store.change(ACTOR, str(offset), "add", NOW + timedelta(minutes=offset)).status == "added"
    started = Barrier(2)

    def undo():
        started.wait()
        return store.change(ACTOR, "undo", "undo", NOW + timedelta(minutes=2))

    def pull():
        started.wait()
        try:
            return service.ten_pull(ACTOR, "pull", NOW + timedelta(minutes=2))
        except InsufficientTicketsError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        undone = pool.submit(undo)
        recruited = pool.submit(pull)
        assert undone.result().status == "undone"
        session = recruited.result()

    wallet = repo.get_wallet(ACTOR)
    assert wallet.checkin_count == 1
    assert store.month(ACTOR, "2026-11").total == 1
    assert store.change(ACTOR, "undo", "undo", NOW + timedelta(minutes=2)).replay
    expected = int(session is not None)
    assert (wallet.consumed_tickets, wallet.debt_tickets) == (expected, expected)
    assert repo.list_sessions(ACTOR)[0] == expected
    with closing(connect(path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM gacha_reward_ledger WHERE event_type='checkin_undo'"
        ).fetchone() == (1,)
        assert con.execute("SELECT COUNT(*) FROM gacha_acquisitions").fetchone() == (expected * 10,)
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_concurrent_mold_and_exchange_keep_resource_and_inventory_consistent(tmp_path):
    path = tmp_path / "calendar.sqlite3"
    _, repo = open_stores(path)
    snapshot = CatalogManager(SNAPSHOT).get_mold_snapshot(NOW)
    character_id = snapshot.mold_pool[0]
    with closing(connect(path)) as con, con:
        con.execute(
            "INSERT INTO gacha_wallet(actor, body_labels, golden_mileage, updated_at) VALUES (?, 6000, 200, ?)",
            (ACTOR, NOW.isoformat()),
        )

    started = Barrier(4)

    def mold():
        started.wait()
        return repo.execute_mold(actor=ACTOR, idempotency_key="mold", snapshot=snapshot,
                                 now=NOW, rng=SimpleNamespace(randbelow=lambda _: 0))

    def exchange():
        started.wait()
        return repo.execute_golden_mileage(actor=ACTOR, idempotency_key="exchange",
                                           character_id=character_id, now=NOW)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(operation) for operation in (mold, mold, exchange, exchange)]
        results = [future.result() for future in futures]

    applied = [result for result in results if not result.replay]
    assert sorted(result.source for result in applied) == ["golden_mileage", "mold"]
    assert sorted((result.before_count, result.after_count) for result in applied) == [(0, 1), (1, 2)]
    assert repo.get_inventory(ACTOR)[character_id].total_obtained == 2
    wallet = repo.get_wallet(ACTOR)
    assert (wallet.body_labels, wallet.golden_mileage) == (0, 0)
    stats = repo.get_pull_stats(ACTOR)
    assert (stats.mold_count, stats.mileage_exchange_count, stats.total_pulls) == (1, 1, 0)
    assert repo.list_character_acquisitions(ACTOR, character_id)[0] == 2
