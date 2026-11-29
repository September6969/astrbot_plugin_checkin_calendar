"""比较相同 Chromium、字体及 Pillow 环境下的合成视觉证据。"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image


def pixels(path):
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        return rgba.size, hashlib.sha256(rgba.tobytes()).hexdigest()


def compare(original_images, images, baseline, candidate):
    original = sorted(path.name for path in original_images.glob("*.png"))
    current = sorted(path.name for path in images.glob("*.png"))
    assert original and original == current, (original, current)
    for name in original:
        assert pixels(original_images / name) == pixels(images / name), name
    before, after = [json.loads(path.read_text(encoding="utf-8"))["rendering"] for path in (baseline, candidate)]
    for key in ("chromium_png_sha256", "recruitment_gif_sha256", "roulette_gif_sha256"):
        assert before[key] == after[key], key
    return {
        "identical_png_pixels": original,
        "identical_benchmark_png_bytes": True,
        "identical_recruitment_gif_bytes": len(before["recruitment_gif_sha256"]),
        "identical_roulette_gif_bytes": len(before["roulette_gif_sha256"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original-images", "images", "baseline", "candidate", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.original_images, args.images, args.baseline, args.candidate)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
