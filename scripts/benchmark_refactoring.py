"""在临时数据库和同一份合成工作负载上比较两个 Git 工作树。"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import os
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from threading import Barrier, Event, Thread
from time import perf_counter, process_time, sleep
from unittest.mock import patch

import psutil

PACKAGE = "astrbot_plugin_checkin_calendar"
NOW = datetime(2026, 11, 26, 7, tzinfo=timezone.utc)
SIZES = (100, 10_000, 100_000)
ACTOR = '["bench", "bot", "collector"]'
RARITIES = ("SSR", "SR", "R", "SR", "R", "SR", "R", "R", "SR", "R")


class SeededRandom:
    def __init__(self):
        self.random = random.Random(7)

    def randbelow(self, upper):
        return self.random.randrange(upper)


def load_repo(repo):
    spec = importlib.util.spec_from_file_location(
        PACKAGE, repo / "__init__.py", submodule_search_locations=[str(repo)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)


def summary(samples):
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "samples_ms": [round(sample * 1000, 3) for sample in samples],
        "median_ms": round(statistics.median(ordered) * 1000, 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1] * 1000, 3),
    }


def measure(operation, runs, warmup=3):
    durations = []
    for index in range(runs + warmup):
        started = perf_counter()
        operation(index)
        if index >= warmup:
            durations.append(perf_counter() - started)
    return summary(durations)


def rss_tree(process):
    total = 0
    for child in [process, *process.children(recursive=True)]:
        try:
            total += child.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total


def seed_history(path, size):
    times = [(NOW - timedelta(minutes=size - offset)).isoformat(timespec="microseconds")
             for offset in range(size)]
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executemany(
            "INSERT INTO entries(actor, day, created_at) VALUES (?, ?, ?)",
            ((ACTOR, stamp[:10], stamp) for stamp in times),
        )
        connection.execute(
            """INSERT INTO draw_history(actor, day, created_at, result, entry_id, source)
               SELECT actor, day, created_at, 'added', id, 'legacy_entry' FROM entries"""
        )
        connection.execute(
            """INSERT INTO gacha_reward_ledger(actor, event_type, entry_id, delta_checkins, created_at)
               SELECT actor, 'checkin_add', id, 1, created_at FROM entries"""
        )
        connection.execute(
            "INSERT INTO gacha_wallet(actor, checkin_count, updated_at) VALUES (?, ?, ?)",
            (ACTOR, size, NOW.isoformat()),
        )


def lock_wait(path, runs):
    with ThreadPoolExecutor(max_workers=1) as executor:
        def compete(ready):
            with closing(sqlite3.connect(path)) as connection:
                started = perf_counter()
                ready.set()
                connection.execute("BEGIN IMMEDIATE")
                return perf_counter() - started

        samples = []
        for _ in range(runs):
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                ready = Event()
                contender = executor.submit(compete, ready)
                ready.wait()
                sleep(.025)
                connection.rollback()
                samples.append(contender.result())
    return summary(samples)


def database_runs(repo, temp, runs):
    from astrbot_plugin_checkin_calendar.gacha.assets import PortraitAssetResolver
    from astrbot_plugin_checkin_calendar.gacha.catalog import CatalogManager
    from astrbot_plugin_checkin_calendar.gacha.engine import PullEngine
    from astrbot_plugin_checkin_calendar.gacha.repository import GachaRepository
    from astrbot_plugin_checkin_calendar.gacha.rewards import apply_checkin_event
    from astrbot_plugin_checkin_calendar.gacha.service import GachaService
    from astrbot_plugin_checkin_calendar.gacha.views import build_pokedex_payload
    from astrbot_plugin_checkin_calendar.store import CalendarStore

    catalog = CatalogManager(repo / "assets/gacha/jp_pool_snapshot.json")
    portraits = PortraitAssetResolver(temp / "portraits")
    results = {}
    for size in SIZES:
        path = temp / f"calendar-{size}.sqlite3"
        store = CalendarStore(path, cooldown_minutes=0, on_entry_event=apply_checkin_event)
        repository = GachaRepository(path)
        seed_history(path, size)
        service = GachaService(catalog, repository, engine=PullEngine(rng=SeededRandom()))

        def add(index):
            assert store.change(ACTOR, f"add-{index}", "add", NOW).status == "added"

        def undo(index):
            assert store.change(ACTOR, f"undo-{index}", "undo", NOW).status == "undone"

        with patch("astrbot_plugin_checkin_calendar.store.secrets.randbelow", return_value=999_999):
            row = results[str(size)] = {
                "risk": measure(lambda _: store.risk(ACTOR, NOW), runs),
                "checkin": measure(add, runs),
                "undo": measure(undo, runs),
                "ten_pull": measure(lambda i: service.ten_pull(ACTOR, f"pull-{i}", NOW), runs),
                "checkin_history": measure(lambda _: store.history(ACTOR, None, False, 1), runs),
                "recruitment_history": measure(lambda _: repository.list_sessions(ACTOR), runs),
                "pokedex": measure(lambda _: build_pokedex_payload(service, ACTOR, [], portraits), runs),
            }
        row["database_bytes"] = path.stat().st_size

    def concurrent(store, batch):
        barrier = Barrier(4)
        def perform(index):
            barrier.wait()
            started = perf_counter()
            actor = json.dumps(["bench", "bot", index])
            assert store.change(actor, f"batch-{batch}", "add", NOW).status == "added"
            return perf_counter() - started
        return list(executor.map(perform, range(4)))

    concurrent_path = temp / "concurrent.sqlite3"
    store = CalendarStore(concurrent_path, cooldown_minutes=0, blast_max_percent=0,
                          on_entry_event=apply_checkin_event)
    GachaRepository(concurrent_path)
    with ThreadPoolExecutor(max_workers=4) as executor:
        concurrent_samples = [elapsed for batch in range(runs) for elapsed in concurrent(store, batch)]
    results["four_concurrent_checkins"] = summary(concurrent_samples)
    results["held_database_lock_25ms"] = lock_wait(concurrent_path, runs)
    return results


async def rendering_runs(repo, temp, runs, process):
    from astrbot_plugin_checkin_calendar.gacha.presentation import GachaGifRenderer
    from astrbot_plugin_checkin_calendar.main import CheckinCalendarPlugin, StarTools
    from astrbot_plugin_checkin_calendar.presentation import payload
    from astrbot_plugin_checkin_calendar.roulette import RouletteRenderer
    from astrbot_plugin_checkin_calendar.store import MonthSnapshot

    template = (repo / "templates/calendar.html").read_text(encoding="utf-8")
    data = payload(MonthSnapshot("2026-11", {18: 3, 20: 1, 26: 4}, 8, 4), "合成基准", NOW.date(), "UTC")
    data["theme_class"] = "theme-dark"
    init, cold, warm, bytes_png, after_close = [], [], [], [], []
    png_sha256 = ""
    for index in range(5):
        with patch.object(StarTools, "get_data_dir", return_value=temp / f"app-{index}"):
            started = perf_counter()
            plugin = CheckinCalendarPlugin(None)
            init.append(perf_counter() - started)
        try:
            for sample in range(1 + min(runs, 5)):
                started = perf_counter()
                image = await getattr(plugin, "runtime", plugin).calendar_renderer.render(template, data, {})
                duration = perf_counter() - started
                (warm if sample else cold).append(duration)
                bytes_png.append(Path(image).stat().st_size)
                if not png_sha256:
                    png_sha256 = sha256(Path(image).read_bytes()).hexdigest()
        finally:
            await plugin.terminate()
        after_close.append(len(process.children(recursive=True)))

    gif_bytes, roulette_bytes, gif_hashes, roulette_hashes = [], [], [], []
    gif = GachaGifRenderer(repo / "assets/gacha")
    def recruit(index):
        rarities = RARITIES[index % 10:] + RARITIES[:index % 10]
        if index >= 10:
            rarities = ("SSR",) * (index // 10) + rarities[index // 10:]
        image, _ = gif.render_bytes(rarities)
        gif_bytes.append(len(image))
        gif_hashes.append(sha256(image).hexdigest())

    wheel = RouletteRenderer(temp / "roulette")

    def roulette(index):
        path = wheel.render(27.5, False, animation_key=f"bench-{index}")
        data = Path(path).read_bytes()
        roulette_bytes.append(len(data))
        roulette_hashes.append(sha256(data).hexdigest())

    gif_runs = min(runs, 10)
    return {
        "startup": summary(init),
        "chromium_cold": summary(cold),
        "chromium_warm": summary(warm),
        "chromium_png_bytes": bytes_png[0],
        "chromium_png_sha256": png_sha256,
        "child_processes_after_each_reload": after_close,
        "recruitment_gif": measure(recruit, gif_runs, warmup=0),
        "recruitment_gif_bytes": [min(gif_bytes), max(gif_bytes)],
        "recruitment_gif_sha256": gif_hashes,
        "roulette_gif": measure(roulette, gif_runs, warmup=0),
        "roulette_gif_bytes": [min(roulette_bytes), max(roulette_bytes)],
        "roulette_gif_sha256": roulette_hashes,
    }


def run(repo, runs, one_cpu):
    process = psutil.Process()
    if one_cpu:
        process.cpu_affinity(process.cpu_affinity()[:1])
    with tempfile.TemporaryDirectory(prefix="checkin-benchmark-") as workspace:
        temp = Path(workspace)
        os.environ["ASTRBOT_ROOT"] = str(temp / "astrbot")
        load_repo(repo)
        done = Event()
        peak = rss_tree(process)

        def monitor():
            nonlocal peak
            while not done.wait(.025):
                peak = max(peak, rss_tree(process))

        sampler = Thread(target=monitor)
        sampler.start()
        cpu_start = process_time()
        try:
            db = database_runs(repo, temp, runs)
            rendering = asyncio.run(rendering_runs(repo, temp, runs, process))
        finally:
            done.set()
            sampler.join()
        return {
            "commit": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip(),
            "environment": {
                "platform": platform.platform(), "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version, "playwright": version("playwright"),
                "pillow": version("Pillow"), "cpu_affinity": process.cpu_affinity(),
            },
            "database": db,
            "rendering": rendering,
            "python_process_cpu_seconds": round(process_time() - cpu_start, 3),
            "combined_peak_rss_bytes": peak,
            "final_combined_rss_bytes": rss_tree(process),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--one-cpu", action="store_true")
    arguments = parser.parse_args()
    if not 5 <= arguments.runs <= 36:
        parser.error("--runs 需要在 5 至 36 之间")
    results = run(arguments.repo.resolve(), arguments.runs, arguments.one_cpu)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
