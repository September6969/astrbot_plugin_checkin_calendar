"""生成两种正式动画的合成预览，并验证解码、体积、时长和循环策略。"""

import argparse
import json
import shutil
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_checkin_calendar.gacha.presentation import GachaGifRenderer
from astrbot_plugin_checkin_calendar.roulette import RouletteRenderer


def inspect(path, *, animated_size, loop):
    assert path.stat().st_size <= 650_000, path.name
    with Image.open(path) as image:
        assert image.format == "GIF" and image.size == animated_size, path.name
        assert image.info.get("loop") == loop, path.name
        duration = []
        for frame in range(image.n_frames):
            image.seek(frame)
            image.load()
            duration.append(image.info.get("duration", 0))
        assert len(duration) >= 25 and all(value > 0 for value in duration), path.name
    return {
        "file": path.name,
        "frames": len(duration),
        "duration_ms": sum(duration),
        "hold_ms": duration[-1],
        "bytes": path.stat().st_size,
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }


def main(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory(prefix="calendar-preview-animation-") as tmp:
        roulette = RouletteRenderer(Path(tmp))
        for label, chance, blasted in (("safe", 0.0, False), ("success", 24.5, False), ("blasted", 24.5, True)):
            image = output / f"roulette-{label}.gif"
            shutil.copyfile(roulette.render(chance, blasted, animation_key="stable-preview"), image)
            rows.append(inspect(image, animated_size=(400, 400), loop=1))

    gacha = GachaGifRenderer()
    for rarity in ("R", "SR", "SSR"):
        image = output / f"recruitment-{rarity.lower()}.gif"
        data, recall_seconds = gacha.render_bytes((rarity,) + ("R",) * 9)
        image.write_bytes(data)
        timing = inspect(image, animated_size=(360, 640), loop=None)
        assert timing["bytes"] <= 500_000 and timing["hold_ms"] >= 3000, timing
        assert 2.0 < recall_seconds < timing["duration_ms"] / 1000.0, timing
        rows.append(timing)
    (output / "animation.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    main(parser.parse_args().output)
