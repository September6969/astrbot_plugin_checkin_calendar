"""构建只含运行文件及公开素材同步工具的 AstrBot 安装包。"""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP_LEVEL = {
    "__init__.py", "_conf_schema.json", "config.py", "database.py", "history.py",
    "LICENSE", "main.py", "metadata.yaml", "presentation.py", "ranking.py",
    "README.md", "rendering.py", "rendering_jobs.py", "requirements.txt", "risk.py",
    "roulette.py", "runtime.py", "store.py",
}
RUNTIME_PACKAGES = ("adapters", "application", "gacha")
BUNDLED_SCRIPTS = ("scripts/sync_nikke_assets.py",)
ASSET_SUFFIXES = {".woff2", ".ttf", ".png", ".webp", ".gif", ".json", ".md", ".txt"}


def runtime_files(root: Path = ROOT):
    files = [root / name for name in (*TOP_LEVEL, *BUNDLED_SCRIPTS)]
    for name in RUNTIME_PACKAGES:
        files.extend((root / name).rglob("*.py"))
    files.extend(path for path in (root / "assets").rglob("*") if path.is_file() and path.suffix in ASSET_SUFFIXES)
    files.extend(
        path for path in (root / "templates").rglob("*") if path.is_file() and path.suffix in {".html", ".css"}
    )
    return sorted(files)


def build(output: Path):
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = {}
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in runtime_files():
            member = "astrbot_plugin_checkin_calendar/" + path.relative_to(ROOT).as_posix()
            archive.write(path, member)
            manifest[member] = hashlib.sha256(path.read_bytes()).hexdigest()
    output.with_suffix(".manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已打包 {len(manifest)} 个文件：{output}（{output.stat().st_size:,} bytes）")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    build(parser.parse_args().output)
