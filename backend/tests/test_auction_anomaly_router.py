"""GET /api/markets/auction-anomaly 통합 테스트 (PLAN.md Phase 5.135).

실 `stock` DB는 건드리지 않는다: 임시 DB(stock_scratch_auction)를 만들어 필요한 3개 테이블만 생성하고 get_session만
그쪽으로 바꾼다(라우터·쿼리는 실제 코드). 가짜로 바꾸는 건 시계(_now_kst)뿐이다.
시간대: 거래일 15:30(종가 동시호가 미확정 → 오늘 값 사용 금지) / 15:45(사용) / 토요일(직전 금요일).
"""

from __future__ import annotations

import datetime as dt

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import settings
from app.db import get_session
from app.main import app
from app.market_hours import KST
from app.models import IndexIntradayBar, IndexOhlcv, MarketFlow
from app.routers import auction_anomaly as router_mod

SCRATCH = "stock_scratch_auction"
TODAY = dt.date(2026, 11, 30)  # 월요일
SAT = dt.date(2026, 12, 5)


def _admin_url() -> str:
    return settings.database_url.rsplit("/", 1)[0] + "/postgres"


def _scratch_url() -> str:
    return settings.database_url.rsplit("/", 1)[0] + f"/{SCRATCH}"


def _trading_days() -> list[dt.date]:
    """2026-09-01부터 11-30까지 평일(휴장 무시, 합성 데이터)."""
    d, out = dt.date(2026, 9, 1), []
    while d <= TODAY:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def _rows_for(code: str, d: dt.date, i: int, extreme: bool) -> list[IndexIntradayBar]:
    base = 5000.0 + i
    jump = 0.0013 * base if extreme else 0.0001 * base * (1 + i % 3)
    rows = [IndexIntradayBar(code=code, date=d, time="0900", open=base, high=base, low=base, close=base, volume=100)]
    t = dt.datetime(2026, 1, 1, 14, 0)
    for _ in range(80):  # 1400~1519
        rows.append(IndexIntradayBar(code=code, date=d, time=t.strftime("%H%M"), open=base, high=base, low=base, close=base, volume=10))
        t += dt.timedelta(minutes=1)
    rows.append(IndexIntradayBar(code=code, date=d, time="1520", open=base, high=base, low=base, close=base, volume=0))
    rows.append(
        IndexIntradayBar(code=code, date=d, time="1530", open=base + jump, high=base + jump, low=base, close=base + jump, volume=(1090 if extreme else 20 + i % 5))
    )
    return rows


@pytest.fixture
async def client():
    admin = create_async_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH}"))
        await conn.execute(text(f"CREATE DATABASE {SCRATCH}"))
    eng = create_async_engine(_scratch_url())
    async with eng.begin() as conn:
        for m in (IndexIntradayBar, IndexOhlcv, MarketFlow):
            await conn.run_sync(m.__table__.create)
    factory = async_sessionmaker(eng, expire_on_commit=False)
    days = _trading_days()
    async with factory() as s:
        for i, d in enumerate(days):
            extreme = d == TODAY
            for code in ("001", "101"):
                s.add_all(_rows_for(code, d, i, extreme))
            s.add(MarketFlow(market="kospi", date=d, investor="외국인", net_value=3_246_900 if extreme else 100))
            s.add(MarketFlow(market="k200_futures", date=d, investor="외국인", net_value=-1_338_600 if extreme else 50))
        await s.commit()

    async def _override():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    router_mod._cache.update({"ts": 0.0, "days": None, "data": None})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.pop(get_session, None)
    router_mod._cache.update({"ts": 0.0, "days": None, "data": None})
    await eng.dispose()
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH}"))
    await admin.dispose()


def _clock(monkeypatch, day: dt.date, hh: int, mm: int):
    monkeypatch.setattr(router_mod, "_now_kst", lambda: dt.datetime.combine(day, dt.time(hh, mm), tzinfo=KST))
    router_mod._cache.update({"ts": 0.0, "days": None, "data": None})


async def test_after_1541_today_close_auction_is_used(client, monkeypatch):
    _clock(monkeypatch, TODAY, 15, 45)
    body = (await client.get("/api/markets/auction-anomaly")).json()
    assert body["asof_date"] == TODAY.isoformat()
    k = body["latest"]["kospi"]
    assert k["flags"]["close_jump_pct"] is True and k["flags"]["close_vol_ratio"] is True
    assert round(k["close_jump_pct"], 2) == 0.13  # base x 0.0013
    assert k["top_pct"]["close_jump_pct"] == 1
    assert body["latest"]["foreign_kospi"] == 3_246_900 and body["latest"]["foreign_futures"] == -1_338_600
    assert "월말" in body["latest"]["tags"] and "MSCI 정기변경(추정)" in body["latest"]["tags"]
    assert body["flagged"][0]["date"] == TODAY.isoformat()


async def test_at_1530_today_close_auction_not_used(client, monkeypatch):
    _clock(monkeypatch, TODAY, 15, 30)
    body = (await client.get("/api/markets/auction-anomaly")).json()
    prev = max(d for d in _trading_days() if d < TODAY)
    assert body["asof_date"] == prev.isoformat()  # 미확정 오늘 값은 쓰지 않는다
    assert all(f["date"] != TODAY.isoformat() for f in body["flagged"])
    # 장중이므로 오늘 시가 갭만 별도로 내려간다(09:01 이후)
    assert body["today_open"] is not None and body["today_open"]["date"] == TODAY.isoformat()
    assert "close_jump_pct" not in body["today_open"]["kospi"]


async def test_before_0901_no_today_open(client, monkeypatch):
    _clock(monkeypatch, TODAY, 8, 30)
    body = (await client.get("/api/markets/auction-anomaly")).json()
    assert body["today_open"] is None


async def test_weekend_uses_last_friday_data(client, monkeypatch):
    _clock(monkeypatch, SAT, 12, 0)
    body = (await client.get("/api/markets/auction-anomaly")).json()
    assert body["asof_date"] == TODAY.isoformat()  # 합성 데이터의 마지막 날(월요일)이 확정일
    assert body["today_open"] is None


async def test_empty_db_returns_empty_payload(client, monkeypatch):
    _clock(monkeypatch, dt.date(2026, 8, 1), 16, 0)  # 데이터보다 과거: 확정일 없음
    body = (await client.get("/api/markets/auction-anomaly")).json()
    # 8/1(토)보다 앞선 데이터가 없음 → 비어 있어야 한다
    assert body["asof_date"] is None and body["latest"] is None and body["flagged"] == []
