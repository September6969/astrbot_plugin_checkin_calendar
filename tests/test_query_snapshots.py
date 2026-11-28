"""共用查询结果、SQLite 分页与读快照的回归。"""

import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, Mock

import pytest

from astrbot_plugin_checkin_calendar.database import connect
from astrbot_plugin_checkin_calendar.gacha.repository import GachaRepository
from astrbot_plugin_checkin_calendar.runtime import open_stores
from test_database import NOW
from test_gacha_phase7_integration import _extract_text, _make_plugin, _run_cmd

ACTOR = '["qq-prod", "10000", "123456"]'


@pytest.mark.asyncio
async def test_gacha_card_fallback_uses_stats_from_before_render_failure(tmp_path, monkeypatch):
    plugin, data_dir = _make_plugin(tmp_path, monkeypatch)
    repo = plugin.runtime.gacha_repo
    query = Mock(wraps=repo.get_stats_and_wallet)
    monkeypatch.setattr(repo, "get_stats_and_wallet", query)

    async def render_and_fail(_, data, options):
        assert data["tickets"] == 0 and data["total_pulls"] == 0
        with closing(connect(data_dir / "calendar.sqlite3")) as con, con:
            con.execute(
                "INSERT INTO gacha_wallet(actor, checkin_count, updated_at) VALUES (?, 200, ?)",
                (ACTOR, NOW.isoformat()),
            )
        raise RuntimeError("模拟截图失败")

    plugin.runtime.calendar_renderer.render = AsyncMock(side_effect=render_and_fail)
    replies = await _run_cmd(plugin, "🦌 统计", "stats")
    assert "可用十连资格：0 次" in _extract_text(replies[0])
    assert "实际 SSR 出率：未产生统计" in _extract_text(replies[0])
    query.assert_called_once_with(ACTOR)
    assert repo.get_wallet(ACTOR).available_tickets == 100


def test_history_reads_at_most_two_queries_and_keeps_empty_ssr_sessions(tmp_path, monkeypatch):
    path = tmp_path / "calendar.sqlite3"
    repo = GachaRepository(path)
    with closing(connect(path)) as con, con:
        for identifier, actor, ssr in ((1, ACTOR, 2), (2, ACTOR, 0), (3, "other", 1)):
            con.execute(
                """INSERT INTO gacha_sessions(id, actor, idempotency_key, snapshot_version,
                   snapshot_sha256, algorithm_version, ssr_count, sr_count, r_count, created_at)
                   VALUES (?, ?, ?, 'bench', 'sha', 'nikke-balance-v1', ?, 0, ?, ?)""",
                (identifier, actor, str(identifier), ssr, 10 - ssr, NOW.isoformat()),
            )
        con.executemany(
            """INSERT INTO gacha_results(session_id, slot, character_id, rarity,
               p_ssr_ppm, p_sr_ppm, p_r_ppm, before_count, after_count, outcome_tag)
               VALUES (1, ?, ?, ?, 40000, 430000, 530000, 0, 1, 'NEW')""",
            [(7, 101, "SSR"), (2, 202, "SSR"), (4, 303, "R")],
        )
    statements = []

    def recording_connection():
        con = connect(path)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(repo, "_connect", recording_connection)
    total, sessions = repo.list_sessions(ACTOR, page_size=2)
    assert total == 2
    assert [(row.session_id, row.ssr_character_ids) for row in sessions] == [(2, ()), (1, (202, 101))]
    counts = [statement for statement in statements if statement.lstrip().startswith(("SELECT", "WITH"))]
    assert len(counts) == 2
    assert repo.list_sessions(ACTOR, page=10**50) == (2, [])
    assert repo.list_character_acquisitions(ACTOR, 202, page=10**50) == (0, [])
    assert repo.get_session_detail(ACTOR, 10**50) is None


def test_month_and_risk_keep_the_same_snapshot_during_another_commit(tmp_path, monkeypatch):
    path = tmp_path / "calendar.sqlite3"
    store, _ = open_stores(path, cooldown_minutes=0, blast_max_percent=0)
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    store.change(ACTOR, "before", "add", NOW)
    calculate = store._risk

    def concurrent_write(con, actor, now):
        with closing(connect(path)) as writer, writer:
            writer.execute(
                "INSERT INTO entries(actor, day, created_at) VALUES (?, ?, ?)",
                (actor, NOW.date().isoformat(), NOW.isoformat()),
            )
        return calculate(con, actor, now)

    monkeypatch.setattr(store, "_risk", concurrent_write)
    month, risk = store.month_and_risk(ACTOR, "2026-11", NOW)
    assert month.total == risk.today_count == 1
    assert store.month(ACTOR, "2026-11").total == 2
