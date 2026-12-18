"""装配并管理本次插件加载的资源。"""

from contextlib import closing
from datetime import datetime
from pathlib import Path

from .adapters.checkin_data import SqliteCheckinData
from .application.checkin import CheckinApplication
from .config import PluginSettings
from .database import connect, transaction
from .gacha.assets import PortraitAssetResolver
from .gacha.catalog import CatalogManager
from .gacha.presentation import GachaGifRenderer
from .gacha.repository import GachaRepository
from .gacha.rewards import WalletBalance, apply_checkin_event
from .gacha.service import GachaService
from .rendering import CalendarRenderer
from .rendering_jobs import AnimationRuntime
from .roulette import RouletteRenderer
from .store import CalendarStore, MonthSnapshot


def open_stores(path: Path, **calendar_options) -> tuple[CalendarStore, GachaRepository]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as con, transaction(con, write=True):
        CalendarStore.ensure_schema(con)
        GachaRepository.ensure_schema(con)

    store = CalendarStore(path, on_entry_event=apply_checkin_event, initialize=False, **calendar_options)
    return store, GachaRepository(path, initialize=False)


ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"


class PluginRuntime:
    """持有本次加载的存储、卡池和渲染资源。"""

    def __init__(self, data_dir: Path, settings: PluginSettings):
        self.settings = settings
        self.store, self.gacha_repo = open_stores(
            data_dir / "calendar.sqlite3",
            cooldown_minutes=settings.cooldown,
            blast_cooldown_minutes=settings.blast_cooldown_minutes,
            blast_max_percent=settings.blast_max_percent,
        )
        gacha_assets_dir = ROOT / "assets/gacha"
        self.gacha_catalog = CatalogManager(
            gacha_assets_dir / "jp_pool_snapshot.json", runtime_dir=data_dir / "gacha_catalog",
        )
        self.gacha_service = GachaService(self.gacha_catalog, self.gacha_repo)
        self.gacha_assets = PortraitAssetResolver(data_dir / "nikke_assets")
        output_dir = data_dir / "rendered"
        self.calendar_renderer = CalendarRenderer(output_dir)
        self.animations = AnimationRuntime()
        self.gacha_gif_renderer = GachaGifRenderer(gacha_assets_dir, output_dir=output_dir)
        self.roulette_renderer = RouletteRenderer(output_dir)
        self.template = (TEMPLATES / "calendar.html").read_text(encoding="utf-8")

    def checkin_application(self) -> CheckinApplication[MonthSnapshot, WalletBalance]:
        # 各步读取当时的仓储；不是把命令开始时的方法绑定到后续查询。
        return CheckinApplication(SqliteCheckinData(lambda: self.store, lambda: getattr(self, "gacha_repo", None)))

    def now(self) -> datetime:
        return datetime.now(self.settings.timezone)

    async def close(self):
        try:
            await self.animations.close()
        finally:
            await self.calendar_renderer.close()
