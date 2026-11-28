"""排行榜正式模板与生产渲染器的合成预览。"""

import argparse
import asyncio
import json
import shutil
import sys
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_checkin_calendar.ranking import ranking_payload
from astrbot_plugin_checkin_calendar.rendering import CalendarRenderer
from astrbot_plugin_checkin_calendar.store import RankEntry, RankingSnapshot

MONTH = "2026-10"
MAX_COUNT = (1 << 63) - 1


def _snapshot(names, counts, days, *, total, participants):
    entries = [
        RankEntry(str(index), str(index), name, count, active_days)
        for index, (name, count, active_days) in enumerate(zip(names, counts, days, strict=True))
    ]
    return RankingSnapshot(MONTH, total, participants, entries)


def _cases():
    long_names = [
        "W" * 40 if index % 2 else "<script>alert(1)</script>长名字" * 3
        for index in range(10)
    ]
    return {
        "normal": _snapshot(
            ["小鹿", "阿尔卡娜", "TenShI", "大妮", "Trusted", "railgun10314",
             "星辰大海", "ハイボール", "阿尘", "6.22"],
            [70, 62, 61, 61, 56, 53, 50, 47, 46, 40],
            [16, 17, 18, 18, 17, 18, 16, 16, 17, 14],
            total=1112, participants=100,
        ),
        "empty": RankingSnapshot(MONTH, 0, 0, []),
        "long": _snapshot(long_names, [9999999999] * 10, [31] * 10, total=999999999999, participants=10),
        "mixed": _snapshot(long_names[:3], [MAX_COUNT, 9999999999, 1], [31, 10, 1],
                           total=MAX_COUNT, participants=3),
    }


async def _check(renderer, html, snapshot, case, theme):
    page = await renderer._browser.new_page(viewport={"width": 720, "height": 1})
    try:
        await page.set_content(html)
        await page.evaluate("document.fonts.ready")
        result = await page.evaluate("""() => {
            const boxes = (selector) => [...document.querySelectorAll(selector)];
            const width = (element) => element.getBoundingClientRect().width;
            return {
                errors: boxes('.row,.name,.count,.days,.track,h1,.sub')
                    .filter(element => element.scrollWidth > element.clientWidth + 1
                        || element.getBoundingClientRect().right > 720)
                    .map(element => element.className),
                rows: boxes('.row').length,
                counts: boxes('.count').map(element => element.textContent),
                tracks: boxes('.track').map(width),
                countWidths: boxes('.count').map(width),
                scripts: document.scripts.length,
                height: document.documentElement.scrollHeight,
            };
        }""")
        details = {"case": case, "theme": theme, **result}
        assert not result["errors"] and not result["scripts"], details
        assert result["rows"] == len(snapshot.entries), details
        assert result["counts"] == [f"{entry.total} 次" for entry in snapshot.entries], details
        if snapshot.entries:
            assert min(result["tracks"]) > 0 and len(set(result["tracks"])) == 1, details
            assert len(set(result["countWidths"])) == 1, details
        if case == "normal":
            assert result["tracks"] == [242] * 10 and result["countWidths"] == [100] * 10, details
        return details
    finally:
        await page.close()


async def main(output: Path):
    renderer = CalendarRenderer(output)
    template = (ROOT / "templates/ranking.html").read_text(encoding="utf-8")
    layout_template = Environment(autoescape=True).from_string(template)
    checks = []
    try:
        for case, snapshot in _cases().items():
            data = ranking_payload(snapshot)
            for theme in ("dark", "light"):
                data["theme_class"] = f"theme-{theme}"
                image = await renderer.render(template, data, {})
                shutil.move(image, output / f"{case}-{theme}.png")
                checks.append(await _check(renderer, layout_template.render(**data), snapshot, case, theme))
    finally:
        await renderer.close()
    (output / "layout.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(checks, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(main(parser.parse_args().output))
