"""GET /api/markets/foreign-momentum 통합 테스트 (PLAN.md Phase 5.137).

실 `stock` DB는 건드리지 않는다: 임시 DB(stock_scratch_fmom)에 intraday_sample만 만들고 get_session만 바꾼다.
가짜로 바꾸는 건 시계(_now_kst)뿐. 시간대: 평일 08:30(전일 데이터) / 09:21 장중 / 16:00 장 마감 후 / 토요일.
"""

from __future__ import annotations

import datetime as dt

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import get_session, settings
from app.main import app
from app.market_hours import KST
from app.models import IntradaySample
from app.routers import foreign_momentum as router_mod

SCRATCH = "stock_scratch_fmom"
TODAY = dt.date(2026, 12, 1)  # 화요일
YESTERDAY = dt.date(2026, 11, 30)
SAT = dt.date(2026, 12, 5)
FRI = dt.date(2026, 12, 4)


def _admin_url() -> str:
    return settings.database_url.rsplit("/", 1)[0] + "/postgres"


def _scratch_url() -> str:
    return settings.database_url.rsplit("/", 1)[0] + f"/{SCRATCH}"


def _s(key: str, d: dt.date, hh: int, mm: int, v: float) -> IntradaySample:
    return IntradaySample(series_key=key, time=dt.datetime.combine(d, dt.time(hh, mm), tzinfo=KST), value=v, resolution_seconds=0)


def _rows() -> list[IntradaySample]:
    k = "flow_kospi_외국인"
    rows = [
        # 어제(전 거래일): 09:00 이전 노이즈 포함
        _s(k, YESTERDAY, 8, 50, 999999),
        _s(k, YESTERDAY, 9, 1, 100),
        _s(k, YESTERDAY, 15, 30, 5100),
        _s("futures_외국인", YESTERDAY, 9, 5, -1000),
        _s("futures_외국인", YESTERDAY, 15, 30, -2000),
        # 오늘
        _s(k, TODAY, 8, 55, 777777),  # 09:00 이전 → 무시
        _s(k, TODAY, 9, 1, -289300),
        _s(k, TODAY, 9, 7, -174100),
        _s(k, TODAY, 9, 21, -195500),
        _s(k, TODAY, 15, 30, -400000),
        _s("flow_kosdaq_외국인", TODAY, 9, 2, -10000),
        _s("flow_kosdaq_외국인", TODAY, 9, 21, -12000),
        _s("flow_kosdaq_외국인", TODAY, 15, 30, -50000),
        # 금요일(주말 테스트용)
        _s(k, FRI, 9, 1, 10),
        _s(k, FRI, 15, 30, 20),
    ]
    return rows


@pytest.fixture
async def client():
    admin = create_async_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH}"))
        await conn.execute(text(f"CREATE DATABASE {SCRATCH}"))
    eng = create_async_engine(_scratch_url())
    async with eng.begin() as conn:
        await conn.run_sync(IntradaySample.__table__.create)
    factory = async_sessionmaker(eng, expire_on_commit=False)
    async with factory() as s:
        s.add_all(_rows())
        await s.commit()

    async def _override():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    router_mod._cache.update({"ts": 0.0, "data": None})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.pop(get_session, None)
    router_mod._cache.update({"ts": 0.0, "data": None})
    await eng.dispose()
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH}"))
    await admin.dispose()


def _clock(monkeypatch, day: dt.date, hh: int, mm: int):
    monkeypatch.setattr(router_mod, "_now_kst", lambda: dt.datetime.combine(day, dt.time(hh, mm), tzinfo=KST))
    router_mod._cache.update({"ts": 0.0, "data": None})


async def test_before_open_uses_previous_day(client, monkeypatch):
    _clock(monkeypatch, TODAY, 8, 30)  # 오늘 표본은 모두 08:30 이후 시각 → 전 거래일 데이터
    body = (await client.get("/api/markets/foreign-momentum")).json()
    assert body["date"] == YESTERDAY.isoformat() and body["is_today"] is False
    k = body["series"]["kospi"]
    assert k["open_value"] == 100 and k["cum"] == 5100  # 어제 08:50 노이즈(999999) 제외
    assert body["series"]["kosdaq"] is None
    assert body["series"]["futures"]["since_open"] == -1000


async def test_intraday_0921_today(client, monkeypatch):
    _clock(monkeypatch, TODAY, 9, 21)
    body = (await client.get("/api/markets/foreign-momentum")).json()
    assert body["date"] == TODAY.isoformat() and body["is_today"] is True and body["as_of"] == "09:21"
    assert body["thresholds"] == {"neutral_band_million": 10000.0, "bucket_minutes": 5}
    k = body["series"]["kospi"]
    assert k["open_value"] == -289300  # 08:55 노이즈 무시, 첫 표본은 09:01
    assert k["cum"] == -195500 and k["since_open"] == 93800  # 15:30 미래 표본은 아직 없음
    assert k["delta_30m"] is None and k["state"] == "insufficient"
    assert [b["start"] for b in k["buckets"]] == ["09:00", "09:05", "09:10", "09:15", "09:20"]
    assert k["buckets"][-1]["partial"] is True
    assert body["series"]["futures"] is None


async def test_after_close_full_day(client, monkeypatch):
    _clock(monkeypatch, TODAY, 16, 0)
    body = (await client.get("/api/markets/foreign-momentum")).json()
    assert body["is_today"] is True and body["as_of"] == "15:30"
    k = body["series"]["kospi"]
    assert k["cum"] == -400000 and k["since_open"] == -400000 - -289300
    assert k["delta_30m"] == -400000 - -195500 and k["state"] == "selling"
    assert k["buckets"][0]["start"] == "09:00" and k["buckets"][-1]["start"] == "15:25"
    assert k["buckets"][-1]["partial"] is False
    assert body["series"]["kosdaq"]["state"] == "selling"


async def test_saturday_uses_friday(client, monkeypatch):
    _clock(monkeypatch, SAT, 12, 0)
    body = (await client.get("/api/markets/foreign-momentum")).json()
    assert body["date"] == FRI.isoformat() and body["is_today"] is False
    assert body["series"]["kospi"]["cum"] == 20
