"""装配共用同一 SQLite 文件的打卡与招募存储。"""

from contextlib import closing
from pathlib import Path

from .database import connect, transaction
from .gacha.repository import GachaRepository
from .gacha.rewards import apply_checkin_event
from .store import CalendarStore


def open_stores(path: Path, **calendar_options) -> tuple[CalendarStore, GachaRepository]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as con, transaction(con, write=True):
        CalendarStore.ensure_schema(con)
        GachaRepository.ensure_schema(con)

    store = CalendarStore(path, on_entry_event=apply_checkin_event, initialize=False, **calendar_options)
    return store, GachaRepository(path, initialize=False)
