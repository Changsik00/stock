"""매수 환경 체크리스트 라우터·주문 시점 기록 테스트 (Phase 5.149B).

가짜로 바꾸는 것은 키움(직접 매매 ``World``)·네이버 등락 종목수·종목 1분봉 소스·시계뿐이다. 시장 수급(intraday_sample)과
지수 분봉(index_intraday_bar)은 scratch DB의 실제 행이고, 체크리스트 조립·라우터·기록은 실제 코드다.
어떤 테스트도 자동매매 킬스위치를 바꾸지 않는다(자동매매 manual-buy는 킬스위치가 꺼져 있으면 거부되므로 그 경로는
``record_snapshot('auto_manual')`` 직접 호출로만 검증한다).

영향받는 시간대: 거래일(수) 10:00 장중 — 시계는 이 시각으로 고정.
"""

from __future__ import annotations

import datetime as dt

import pytest
from httpx import ASGITransport, AsyncClient
from fastapi import FastAPI
from sqlalchemy import delete, func, select

from app.collectors import intraday_snapshot
from app.db import async_session_factory
from app.models import BuyChecklistSnapshot, IndexIntradayBar, IntradaySample, Stock
from app.routers import markets as markets_router
from app.routers import stocks as stocks_router
from app.routers import trade_checklist as tc
from tests.test_direct_trade import A, env, http, positions, switch  # noqa: F401  (env는 pytest 픽스처)
from tests.test_direct_trade import post_buy as _post_buy
from tests.watch_helpers import WED, at

KQ = "T00009"  # 코스닥 종목


def _bars():
    out = []
    for i in range(25):  # 09:00 ~ 09:24, 10:00 시계 기준 마지막 봉은 오래됐지만 completed_bars는 날짜·시각만 본다
        c = 10_000 + 10 * i
        out.append({"date": WED.strftime("%Y%m%d"), "time": f"09{i:02d}", "open": c, "high": c, "low": c, "close": c, "volume": 1000})
    return out


@pytest.fixture
async def world_data(env, monkeypatch):  # noqa: F811
    clock = at(WED, 10, 0, 30)
    monkeypatch.setattr(tc, "_now", lambda: clock)
    monkeypatch.setattr(intraday_snapshot, "_now_kst", lambda: clock)

    async def breadth(session=None):
        return {"kospi": {"adv": 700, "dec": 200, "flat": 50}, "kosdaq": {"adv": 400, "dec": 900, "flat": 50}}

    async def intraday(code, interval):
        return {"code": code, "bars": _bars(), "cached_at": at(WED, 10, 0, 10).isoformat()}

    monkeypatch.setattr(markets_router, "_warm_breadth_live", breadth)
    monkeypatch.setattr(stocks_router, "_warm_stock_intraday", intraday)
    async with async_session_factory() as s:
        s.add(Stock(code=KQ, name="테스트코스닥", market="KOSDAQ", is_etf=False))
        base = at(WED, 9, 0)
        for m, up in (("kospi", 1), ("kosdaq", -1)):
            for inv, scale in (("외국인", 1), ("기관계", 1), ("개인", -1)):
                for k, minute in enumerate((0, 30, 60)):
                    s.add(IntradaySample(series_key=f"flow_{m}_{inv}", time=base + dt.timedelta(minutes=minute),
                                         value=up * scale * 100_000 * (k + 1), resolution_seconds=0))
        for code, drift in (("001", 0.4), ("101", -0.4)):
            for i in range(12):  # 09:00 ~ 09:55 5분 간격
                mm = 9 * 60 + 5 * i
                price = 100 * (1 + drift / 100 * i / 11)
                s.add(IndexIntradayBar(code=code, date=WED, time=f"{mm // 60:02d}{mm % 60:02d}", open=100, high=price, low=price, close=price, volume=1))
        await s.commit()
    yield env
    async with async_session_factory() as s:
        await s.execute(delete(BuyChecklistSnapshot))
        await s.execute(delete(IntradaySample))
        await s.execute(delete(IndexIntradayBar))
        await s.execute(delete(Stock).where(Stock.code == KQ))
        await s.commit()


async def snapshots():
    async with async_session_factory() as s:
        return (await s.execute(select(BuyChecklistSnapshot).order_by(BuyChecklistSnapshot.id))).scalars().all()


def checklist_client():
    app = FastAPI()
    app.include_router(tc.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")



async def post_buy(**kw):
    """직접매매 매수 후 백그라운드 체크리스트 기록이 끝날 때까지 기다린다(기록은 주문 응답과 분리됨)."""
    r = await _post_buy(**kw)
    await tc.drain()
    return r

async def test_get_uses_own_market_data(world_data):
    async with checklist_client() as c:
        kp = (await c.get(f"/api/trade-checklist/{A}")).json()
        kq = (await c.get(f"/api/trade-checklist/{KQ}")).json()
    assert kp["market"] == "KOSPI" and kq["market"] == "KOSDAQ"
    k1 = {i["key"]: i for i in kp["items"]}
    k2 = {i["key"]: i for i in kq["items"]}
    assert (k1["market"]["light"], k1["index"]["light"]) == ("green", "green")  # 코스피: 등락 78%, 수급 +, 지수 +
    assert (k2["market"]["light"], k2["index"]["light"]) == ("red", "red")  # 코스닥: 등락 31%, 수급 -, 지수 -
    assert "코스피" in k1["market"]["label"] and "코스닥" in k2["market"]["label"]
    assert len(kp["items"]) == 7 and "검증 안 됨" in kp["note"] and kp["asof"].startswith("2026-12-02T10:00")
    assert k1["time"]["light"] == "green"
    assert k1["trend"]["light"] != "na" and k1["vwap"]["light"] != "na"  # 1분봉 항목은 판정됨


async def test_get_404_and_source_failure_is_na(world_data, monkeypatch):
    async with checklist_client() as c:
        assert (await c.get("/api/trade-checklist/NOPE00")).status_code == 404

        async def boom(*a, **k):
            raise RuntimeError("naver down")

        monkeypatch.setattr(markets_router, "_warm_breadth_live", boom)
        monkeypatch.setattr(stocks_router, "_warm_stock_intraday", boom)
        r = await c.get(f"/api/trade-checklist/{A}")
    assert r.status_code == 200
    k = {i["key"]: i for i in r.json()["items"]}
    assert k["trend"]["light"] == "na" and k["vwap"]["light"] == "na"
    assert k["market"]["light"] != "na"  # 등락은 실패했어도 수급은 살아 있음
    assert len(r.json()["source_errors"]) == 2


async def test_direct_buy_records_snapshot(world_data):
    await switch()
    r = await post_buy()
    assert r.status_code == 200 and r.json()["outcome"] == "full"
    (snap,) = await snapshots()
    (p,) = await positions()
    assert (snap.code, snap.source, snap.ref_id) == (A, "direct", p.id)
    assert [i["key"] for i in snap.items] == ["market", "index", "trend", "vwap", "volume", "high", "time"]
    assert snap.items[0]["light"] == "green"


async def test_preview_and_failed_fill_record_nothing(world_data):
    await switch()
    assert (await post_buy(acknowledge=False)).status_code == 200
    assert await snapshots() == []
    world_data.world.buy_fill = lambda q: 0  # 체결 0 -> outcome failed
    r = await post_buy()
    assert r.status_code == 200 and r.json()["outcome"] == "failed"
    assert await snapshots() == []


async def test_snapshot_failure_never_breaks_order(world_data, monkeypatch):
    await switch()

    async def boom(*a, **k):
        raise RuntimeError("체크리스트 계산 폭발")

    monkeypatch.setattr(tc, "build_payload", boom)
    r = await post_buy()
    assert r.status_code == 200 and r.json()["outcome"] == "full"
    assert world_data.world.placed("buy") and len(await positions()) == 1
    assert await snapshots() == []


async def test_snapshot_timeout_never_breaks_order(world_data, monkeypatch):
    import asyncio

    await switch()

    async def slow(*a, **k):
        await asyncio.sleep(5)

    monkeypatch.setattr(tc, "build_payload", slow)
    monkeypatch.setattr(tc, "SNAPSHOT_TIMEOUT_SEC", 0.05)
    r = await post_buy()
    assert r.status_code == 200 and r.json()["outcome"] == "full"
    assert await snapshots() == []


async def test_auto_manual_source_row(world_data):
    tc.schedule_snapshot(A, "auto_manual", None)
    await tc.drain()
    (snap,) = await snapshots()
    assert (snap.source, snap.ref_id, snap.code) == ("auto_manual", None, A)
    async with async_session_factory() as s:
        assert (await s.execute(select(func.count()).select_from(BuyChecklistSnapshot))).scalar_one() == 1


async def test_market_closed_breadth_is_excluded(world_data, monkeypatch):
    """개장 전·마감 후 등락 캐시는 전 거래일 값 — '지금' 시장 판단에 섞지 않는다(2026-12-04 03:20 실측: 전일 732/147이 그대로 표시됨)."""

    async def closed_breadth(session=None):
        return {"kospi": {"adv": 732, "dec": 147}, "kosdaq": {"adv": 1407, "dec": 275}, "market_closed": True}

    monkeypatch.setattr(markets_router, "_warm_breadth_live", closed_breadth)
    async with checklist_client() as c:
        body = (await c.get(f"/api/trade-checklist/{A}")).json()
    m = next(i for i in body["items"] if i["key"] == "market")
    assert "732" not in m["reason"]
