"""Phase 5.146 — 자동매매(0167A0) 수량 고정 모드(검증 기간 1주 매수).

order_fixed_qty가 설정되면 금액 설정은 무시하고 N주만 산다(현금·하드 캡은 그대로 적용).
가짜로 바꾸는 건 키움(외부)·로그 기록뿐이고 수량 산출·예산 가드·엔드포인트는 실제 코드를 돌린다.
킬스위치(`enabled`)는 어떤 테스트도 바꾸지 않는다. DB 테스트는 임시 DB에서만 돈다."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.collectors import auto_trader, direct_trader
from app.collectors.auto_trader import STATE_ID
from app.db import async_session_factory
from app.models import AutoTradeLog, AutoTradeState

# 픽스처·가짜 키움 재사용
from tests.test_auto_trade_order_amount import (  # noqa: F401
    _http,
    real_state,
)
from tests.test_auto_trade_qty_sizing import (  # noqa: F401
    ENTRY_SIG,
    FakeKiwoom,
    FakeSession,
    env,
    make_state,
    manual_api,
)


async def _enter(state):
    return await auto_trader._handle_idle(
        FakeSession(), state, "0167A0", 13_000.0, ENTRY_SIG, [],
        {"src": "test"}, {"action": "idle"}, dt.time(10, 0), False,
    )


# ---------------- 매수 경로(수정 전 코드에서 실패해야 하는 재현 테스트) ----------------


async def test_auto_entry_fixed_qty_one_share(env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    state = make_state(order_amount_krw=None, order_fixed_qty=1)
    res = await _enter(state)
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 1, 13_000)]
    assert res["action"] == "entry" and state.entry_qty == 1


async def test_auto_entry_fixed_qty_ignores_amount_setting(env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    state = make_state(order_amount_krw=300_000, order_fixed_qty=2)
    await _enter(state)
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 2, 13_000)]


async def test_manual_buy_fixed_qty_one_share(manual_api, env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 985_983
    manual_api.state.order_amount_krw = None
    manual_api.state.order_fixed_qty = 1
    async with manual_api.http() as c:
        r = await c.post("/api/auto-trade/manual-buy", json={})
    assert r.status_code == 200, r.text
    assert FakeKiwoom.instances[-1].buys == [("0167A0", 1, 13_000)]


async def test_auto_entry_fixed_qty_capped_by_cash_blocks(env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 12_000  # 1주도 못 산다
    state = make_state(order_fixed_qty=1)
    res = await _enter(state)
    assert FakeKiwoom.instances[-1].buys == []
    assert res["action"] == "budget_blocked" and state.status == "idle"
    assert "1주 고정" in env.logs[-1]["reason"] and "주문 수량 0주" in env.logs[-1]["reason"]


async def test_manual_buy_fixed_qty_blocked_by_cash_400(manual_api, env):
    env.price["buy"] = 13_000
    FakeKiwoom.cash = 12_000
    manual_api.state.order_fixed_qty = 1
    async with manual_api.http() as c:
        r = await c.post("/api/auto-trade/manual-buy", json={})
    assert r.status_code == 400 and "1주 고정" in r.json()["detail"]
    assert FakeKiwoom.instances[-1].buys == []


async def test_fixed_qty_capped_by_hard_cap_pure():
    # 주문캡/현금이 고정 수량보다 작으면 더 작은 쪽
    f = auto_trader.size_auto_order
    assert f(13_000, None, 1, 985_983) == (1, 1_000_000)
    assert f(13_000, 300_000, 1000, 985_983)[0] == 75  # 금액 설정 무시, 캡·현금으로만 제한
    assert f(13_000, None, 1, 12_000)[0] == 0
    assert f(13_000, None, 1, None)[0] == 0  # 현금 모름 -> 보류(기존 규칙)


async def test_size_auto_order_amount_mode_unchanged():
    f = auto_trader.size_auto_order
    assert f(13_000, 300_000, None, 985_983) == (23, 300_000)
    assert f(13_000, None, None, 985_983) == (75, 1_000_000)


# ---------------- PUT /order-amount (임시 DB) ----------------


@pytest.fixture
async def fixed_state(real_state):
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        row.order_fixed_qty = None
        await s.commit()
    yield real_state
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        row.order_fixed_qty = None
        await s.commit()


@pytest.mark.parametrize("q", [0, 1001, -1])
async def test_put_fixed_qty_out_of_range_400(fixed_state, q):
    async with _http() as c:
        r = await c.put("/api/auto-trade/order-amount", json={"fixed_qty": q})
    assert r.status_code == 400 and "주" in r.json()["detail"]
    async with async_session_factory() as s:
        assert (await s.get(AutoTradeState, STATE_ID)).order_fixed_qty is None


async def test_put_missing_vs_null_semantics_logs_and_state(fixed_state):
    async with async_session_factory() as s:
        b = await s.get(AutoTradeState, STATE_ID)
        snap = (b.enabled, b.status, b.entry_qty, b.entry_price)
    async with _http() as c:
        r = await c.put("/api/auto-trade/order-amount", json={"fixed_qty": 1})
        assert r.status_code == 200, r.text
        t = r.json()["target"]
        assert t["order_fixed_qty"] == 1 and t["order_mode"] == "fixed_qty"
        assert r.json()["order_amount"] is None  # 금액은 그대로
        # fixed_qty 키 없이 금액만 -> 고정 모드 유지
        r = await c.put("/api/auto-trade/order-amount", json={"amount": 300_000})
        t = r.json()["target"]
        assert t["order_fixed_qty"] == 1 and t["order_mode"] == "fixed_qty" and r.json()["order_amount"] == 300_000
        # 명시적 null + 금액 -> 금액 모드 복귀
        r = await c.put("/api/auto-trade/order-amount", json={"fixed_qty": None, "amount": 1_000_000})
        t = r.json()["target"]
        assert t["order_fixed_qty"] is None and t["order_mode"] == "amount" and t["order_amount_effective"] == 1_000_000
        st = (await c.get("/api/auto-trade/state")).json()["target"]
        assert st["order_mode"] == "amount"
    async with async_session_factory() as s:
        a = await s.get(AutoTradeState, STATE_ID)
        assert (a.enabled, a.status, a.entry_qty, a.entry_price) == snap
        logs = (
            await s.execute(
                select(AutoTradeLog).where(AutoTradeLog.id > fixed_state, AutoTradeLog.event_type == "settings_change")
                .order_by(AutoTradeLog.id)
            )
        ).scalars().all()
    assert [lg.reason for lg in logs] == [
        "매수 수량 모드 변경: 금액 1,000,000원 → 1주 고정",
        "1회 매수 금액 변경: 1,000,000원(기본) → 300,000원",
        "1회 매수 금액 변경: 300,000원 → 1,000,000원",
        "매수 수량 모드 변경: 1주 고정 → 금액 1,000,000원",
    ]


async def test_put_clear_fixed_without_amount_keeps_amount(fixed_state):
    async with _http() as c:
        await c.put("/api/auto-trade/order-amount", json={"fixed_qty": 1})
        r = await c.put("/api/auto-trade/order-amount", json={"fixed_qty": None})
    assert r.status_code == 200 and r.json()["target"]["order_mode"] == "amount"


# ---------------- 직접 매매 예약금(고정 모드) ----------------


async def test_direct_reserve_in_fixed_mode_uses_price(fixed_state, monkeypatch):
    async def intraday(code, interval):
        assert code == "0167A0" and interval == 1
        return {"bars": [{"close": 13_050}]}

    monkeypatch.setattr(direct_trader, "_warm_stock_intraday", intraday)
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        row.order_fixed_qty = 1
        await s.commit()
    async with async_session_factory() as s:
        assert await direct_trader.auto_reserve_krw(s) == 13_050
        row = await s.get(AutoTradeState, STATE_ID)
        row.order_fixed_qty = 3
        await s.commit()
    async with async_session_factory() as s:
        assert await direct_trader.auto_reserve_krw(s) == 3 * 13_050


async def test_direct_reserve_fixed_mode_falls_back_on_price_failure(fixed_state, monkeypatch):
    async def boom(code, interval):
        raise RuntimeError("시세 실패")

    monkeypatch.setattr(direct_trader, "_warm_stock_intraday", boom)
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        row.order_fixed_qty = 1
        await s.commit()
    async with async_session_factory() as s:
        assert await direct_trader.auto_reserve_krw(s) == auto_trader.effective_order_amount(None)


async def test_direct_reserve_amount_mode_unchanged(fixed_state):
    async with async_session_factory() as s:
        assert await direct_trader.auto_reserve_krw(s) == 1_000_000
