"""모니터(Phase 5.141) 테스트 공용 헬퍼. 실제 DB는 절대 건드리지 않는다 — DB 이름이 'stock'이면 건너뛴다."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import delete

from app.db import async_session_factory, engine
from app.freshness import KST
from app.models import AlertEvent, Stock, WatchItem

WED = dt.date(2026, 12, 2)  # 거래일(수)
SAT = dt.date(2026, 12, 5)
HOLIDAY = dt.date(2026, 10, 9)  # krx_calendar 등록 휴장일(금)


def at(day: dt.date, h: int, m: int = 0, s: int = 0) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, h, m, s, tzinfo=KST)


def require_scratch_db() -> None:
    if engine.url.database in (None, "stock"):
        pytest.skip("scratch DB가 아니라 운영 DB입니다 — DATABASE_URL을 임시 DB로 지정하세요")


async def reset_tables(*stock_rows: tuple[str, str]) -> None:
    require_scratch_db()
    async with async_session_factory() as s:
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        for code, name in stock_rows:
            s.add(Stock(code=code, name=name, market="KOSPI", is_etf=False))
        await s.commit()
