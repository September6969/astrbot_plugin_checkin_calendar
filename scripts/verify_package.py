"""验证 AstrBot 安装包的元数据、文件清单及解包后的 SDK 加载。"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from astrbot.core.star.updater import _PluginUpdater

PACKAGE_NAME = "astrbot_plugin_checkin_calendar"
REQUIRED = {
    "_conf_schema.json", "metadata.yaml", "main.py", "requirements.txt", "LICENSE", "README.md",
    "config.py", "database.py", "store.py", "risk.py", "runtime.py", "rendering.py", "rendering_jobs.py",
    "application/__init__.py", "application/checkin.py", "adapters/checkin_data.py",
    "adapters/checkin.py", "adapters/recruitment.py", "adapters/recruitment_delivery.py", "adapters/onebot.py",
    "history.py", "ranking.py", "roulette.py", "gacha/repository.py", "gacha/schema.py", "gacha/state.py",
    "gacha/service.py", "gacha/engine.py", "gacha/queries.py", "gacha/views.py", "scripts/sync_nikke_assets.py",
    "assets/arcana.webp", "assets/arcana-roulette.png", "assets/roulette-sans.ttf",
    "assets/fonts/index.json", "assets/OFL-NotoSansSC.txt", "assets/NOTICE.md",
    "assets/gacha/jp_pool_snapshot.json", "assets/gacha/gate_reference.png",
    "assets/gacha/intro_r.gif", "assets/gacha/intro_sr.gif", "assets/gacha/intro_ssr.gif",
    "templates/_card_base.css", "templates/calendar.html", "templates/history.html", "templates/ranking.html",
    "templates/gacha_result.html", "templates/pokedex.html", "templates/stats.html", "templates/shop.html",
}
LOAD_CHECK = """
import asyncio
import importlib
import pkgutil
from pathlib import Path
from types import SimpleNamespace

import astrbot_plugin_checkin_calendar as package
from astrbot_plugin_checkin_calendar.application.checkin import CalendarRequest
from astrbot_plugin_checkin_calendar.main import CheckinCalendarPlugin, StarTools

assert Path(package.__file__).parent.parent == Path.cwd()
for module in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
    importlib.import_module(module.name)
StarTools.get_data_dir = lambda name: Path.cwd() / "smoke-data" / name
plugin = CheckinCalendarPlugin(SimpleNamespace())
async def check_loaded():
    try:
        assert plugin.runtime.gacha_repo.get_wallet('["test", "bot", "user"]').available_tickets == 0
        now = plugin.runtime.now()
        request = CalendarRequest('["test", "bot", "user"]', now.strftime("%Y-%m"), now)
        card = await plugin.runtime.checkin_application().read_card(request, include_status=True)
        assert card.snapshot.total == 0 and card.status.today_count == 0
    finally:
        await plugin.terminate()

asyncio.run(check_loaded())
"""


def _verify_load(extracted):
    env = os.environ.copy()
    env["ASTRBOT_ROOT"] = str(extracted / "astrbot")
    env.pop("PYTHONPATH", None)
    subprocess.run([sys.executable, "-c", LOAD_CHECK], cwd=extracted, env=env, check=True)
    sync = extracted / PACKAGE_NAME / "scripts/sync_nikke_assets.py"
    subprocess.run([sys.executable, str(sync), "--help"], cwd=extracted, env=env,
                   stdout=subprocess.DEVNULL, check=True)


def verify(path: Path):
    metadata = _PluginUpdater.inspect_plugin_archive(str(path))["metadata"]
    assert metadata["name"] == PACKAGE_NAME
    manifest = json.loads(path.with_suffix(".manifest.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == len(manifest) and set(names) == set(manifest)
        members = set()
        for name, digest in manifest.items():
            entry = PurePosixPath(name)
            assert entry.parts[0] == PACKAGE_NAME and ".." not in entry.parts and "\\" not in name
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
            members.add(entry.relative_to(PACKAGE_NAME).as_posix())
        assert not (REQUIRED - members), sorted(REQUIRED - members)
        assert {name for name in members if name.startswith("scripts/")} == {"scripts/sync_nikke_assets.py"}
        assert not any(name.startswith(("tests/", "docs/", "data/", "previews/")) for name in members)
        assert not any("__pycache__" in name or ".sqlite" in name or "nikke_assets/" in name for name in members)
        index = json.loads(archive.read(f"{PACKAGE_NAME}/assets/fonts/index.json"))
        for face in [index["base"], *index["blocks"].values()]:
            assert f"assets/fonts/{face['file']}" in members
        with tempfile.TemporaryDirectory(prefix="calendar-install-check-") as tmp:
            extracted = Path(tmp)
            archive.extractall(extracted)
            _verify_load(extracted)
    print(f"安装包验证通过：{metadata['name']} {metadata['version']}，{len(manifest)} 个文件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    verify(parser.parse_args().archive)
