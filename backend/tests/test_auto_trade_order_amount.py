"""Phase 5.142 1단계 — 자동매매(0167A0) 1회 매수 금액 설정.

실제 캡(주문 100만원·누적예산 100만원)을 그대로 쓴다(test_auto_trade_qty_sizing.py는 캡을 5만원으로
고정하므로 파일을 분리했다). 가짜로 바꾸는 건 키움(외부)과 로그 기록뿐이고, 수량 산출·예산 가드·
엔드포인트는 실제 코드를 돌린다. 킬스위치(`enabled`)는 어떤 테스트도 바꾸지 않는다."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.collectors import auto_trader
from app.collectors.auto_trader import STATE_ID
from app.db import async_session_factory, engine
from app.models import AutoTradeLog, AutoTradeState
from app.routers import auto_trade as router_mod

# 픽스처·가짜 키움 재사용(캡 고정 autouse 픽스처는 가져오지 않는다)
from tests.test_auto_trade_qty_sizing import (  # noqa: F401
    ENTRY_SIG,
    FakeKiwoom,
    FakeSession,
    env,
    make_state,
    manual_api,
)


def test_effective_order_amount_pure():
    f = auto_trader.effective_order_amount
    cap = auto_trader.AUTO_TRADE_TOTAL_BUDGET_KRW
    assert cap == 1_000_000 and auto_trader.ORDER_AMOUNT_MIN_KRW == 10_000
    assert f(None) == cap
    assert f(300_000) == 300_000
    assert f(10_000) == 10_000
    assert f(cap) == cap
    assert f(5_000) == 10_000  # 하한으로 올림
    assert f(0) == 10_000
    assert f(9_999_999) == cap  # 상한으로 내림


async def _enter(state):
    return await auto_trader._handle_idle(
        FakeSession(), state, "0167A0", 13_000.0, ENTRY_SIG, [],
        {"src": "test"}, {"action": "idle"}, dt.time(10, 0), False,
    )


async def test_auto_entry_uses_order_amount_setting(env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    state = make_state(order_amount_krw=300_000)
    res = await _enter(state)
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 23, 13_000)]  # floor(300,000/13,000)
    assert res["action"] == "entry" and state.entry_qty == 23


async def test_auto_entry_default_when_setting_none(env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    state = make_state(order_amount_krw=None)
    await _enter(state)
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 75, 13_000)]  # min(100만, 985,983)/13,000


async def test_manual_buy_uses_order_amount_setting(manual_api, env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    manual_api.state.order_amount_krw = 300_000
    async with manual_api.http() as c:
        r = await c.post("/api/auto-trade/manual-buy", json={})
    assert r.status_code == 200, r.text
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 23, 13_000)]


async def test_manual_buy_default_when_setting_none(manual_api, env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    manual_api.state.order_amount_krw = None
    async with manual_api.http() as c:
        r = await c.post("/api/auto-trade/manual-buy", json={})
    assert r.status_code == 200, r.text
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 75, 13_000)]


# ---------------- PUT /order-amount (임시 DB) ----------------


@pytest.fixture
async def real_state():
    """임시 DB의 싱글턴 행을 만들어 두고(킬스위치 기본 꺼짐), 끝나면 로그·행을 정리한다."""
    async with async_session_factory() as session:
        row = await session.get(AutoTradeState, STATE_ID)
        if row is None:
            session.add(AutoTradeState(id=STATE_ID))
            await session.commit()
        row = await session.get(AutoTradeState, STATE_ID)
        assert row.enabled is False, "킬스위치가 켜진 DB에서는 이 테스트를 돌리지 않는다"
        row.order_amount_krw = None
        await session.commit()
        start = (await session.execute(select(AutoTradeLog.id).order_by(AutoTradeLog.id.desc()).limit(1))).scalar() or 0
    yield start
    async with async_session_factory() as session:
        row = await session.get(AutoTradeState, STATE_ID)
        row.order_amount_krw = None
        await session.execute(AutoTradeLog.__table__.delete().where(AutoTradeLog.id > start))
        await session.commit()
    await engine.dispose()


def _http():
    app = FastAPI()
    app.include_router(router_mod.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.mark.parametrize("amount", [9_999, 0, -1, 1_000_001])
async def test_put_out_of_range_400(real_state, amount):
    async with _http() as c:
        r = await c.put("/api/auto-trade/order-amount", json={"amount": amount})
    assert r.status_code == 400 and "원" in r.json()["detail"]
    async with async_session_factory() as s:
        assert (await s.get(AutoTradeState, STATE_ID)).order_amount_krw is None


async def test_put_sets_resets_and_logs_without_touching_state(real_state):
    async with async_session_factory() as s:
        before = await s.get(AutoTradeState, STATE_ID)
        snap = (before.enabled, before.status, before.entry_qty, before.entry_price)
    async with _http() as c:
        r = await c.put("/api/auto-trade/order-amount", json={"amount": 300_000})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["applies"] == "next_entry" and j["order_amount"] == 300_000
        assert j["target"]["order_amount_effective"] == 300_000
        r2 = await c.put("/api/auto-trade/order-amount", json={"amount": None})
        assert r2.status_code == 200 and r2.json()["order_amount"] is None
        assert r2.json()["target"]["order_amount_effective"] == 1_000_000
        st = (await c.get("/api/auto-trade/state")).json()["target"]
        assert st["order_amount_min"] == 10_000 and st["order_amount_max"] == 1_000_000
    async with async_session_factory() as s:
        after = await s.get(AutoTradeState, STATE_ID)
        assert (after.enabled, after.status, after.entry_qty, after.entry_price) == snap
        logs = (
            await s.execute(
                select(AutoTradeLog).where(AutoTradeLog.id > real_state, AutoTradeLog.event_type == "settings_change")
                .order_by(AutoTradeLog.id)
            )
        ).scalars().all()
    assert [lg.reason for lg in logs] == [
        "1회 매수 금액 변경: 1,000,000원(기본) → 300,000원",
        "1회 매수 금액 변경: 300,000원 → 1,000,000원(기본)",
    ]
