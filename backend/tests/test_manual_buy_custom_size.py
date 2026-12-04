"""Phase 5.152 — 수동매매에서 0167A0도 수량/금액/최대를 정해서 산다(자동매매 진입은 엔진 설정 그대로).

가짜로 바꾸는 것은 키움(``FakeKiwoom``)·시계(``_now_kst``)·로그 기록(``_log``)·분봉 조회뿐이다. 수량 맞춤 함수,
한도 조회(``get_limits``), 오늘 수동 합계(``used_today``), 엔드포인트는 실제 코드를 scratch DB 위에서 돌린다.
한도 행(``direct_trade_state``)·``direct_trade_log``·``auto_trade_log``는 실제 행으로 넣는다.
자동매매 상태(``AutoTradeState``)만은 킬스위치를 건드리지 않으려고 메모리 객체로 대신한다(운영 행 미접촉).

영향받는 시간대: 가짜 시계 거래일(수) 10:00 KST — 오늘 수동 합계는 그날 KST 00:00 이후 로그만 센다.
scratch DB가 아니면 건너뛴다.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.collectors import auto_trader, direct_trader
from app.db import async_session_factory, engine, get_session
from app.models import AutoTradeLog, AutoTradeState, DirectTradeLog, DirectTradeState
from app.routers import auto_trade as router_mod
from tests.test_auto_trade_qty_sizing import FakeKiwoom, FakeSession, env, make_state  # noqa: F401
from tests.watch_helpers import WED, at, require_scratch_db

NOW = at(WED, 10, 0, 0)
PRICE = 13_000


class HybridSession(FakeSession):
    """AutoTradeState만 메모리 객체로 대신하고 나머지(한도·로그 조회)는 실제 DB 세션으로 보낸다."""

    def __init__(self, state, real):
        super().__init__()
        self.state, self.real = state, real

    async def get(self, model, pk):
        if model is AutoTradeState:
            return self.state
        return await self.real.get(model, pk)

    async def execute(self, *a, **kw):
        return await self.real.execute(*a, **kw)


async def _clean():
    async with async_session_factory() as s:
        day = dt.datetime(WED.year, WED.month, WED.day, tzinfo=NOW.tzinfo)
        await s.execute(delete(DirectTradeLog).where(DirectTradeLog.ts >= day, DirectTradeLog.ts < day + dt.timedelta(days=1)))
        await s.execute(delete(AutoTradeLog).where(AutoTradeLog.ts >= day, AutoTradeLog.ts < day + dt.timedelta(days=1)))
        await s.commit()


async def _set_limits(per_order, daily):
    async with async_session_factory() as s:
        row = await s.get(DirectTradeState, direct_trader.SWITCH_ID)
        if row is None:
            s.add(DirectTradeState(id=direct_trader.SWITCH_ID, enabled=False, max_order_krw=per_order, daily_buy_krw=daily))
        else:
            row.max_order_krw, row.daily_buy_krw = per_order, daily
        await s.commit()


@pytest.fixture
async def api(env, monkeypatch):  # noqa: F811
    require_scratch_db()
    from app.main import app

    await engine.dispose()  # 앞 테스트가 닫힌 이벤트 루프에 남긴 풀 연결을 버린다
    await _clean()
    await _set_limits(300_000, 1_000_000)
    FakeKiwoom.cash = 985_983
    env.price["buy"] = PRICE
    state = make_state(order_amount_krw=None, order_fixed_qty=None)
    real = async_session_factory()
    real_s = await real.__aenter__()

    async def override():
        yield HybridSession(state, real_s)

    async def intraday(code, interval):
        return {"bars": [{"close": PRICE}]}

    async def series(session, days=1):
        return {"spot": [{"value": 5.0}]}

    async def fake_log(session, **kw):
        env.logs.append(kw)

    app.dependency_overrides[get_session] = override
    monkeypatch.setattr(router_mod, "_warm_stock_intraday", intraday)
    monkeypatch.setattr(router_mod, "KiwoomClient", FakeKiwoom)
    monkeypatch.setattr(router_mod, "_best_fill_price", auto_trader._best_fill_price)
    monkeypatch.setattr(router_mod, "_log", fake_log)
    monkeypatch.setattr(router_mod, "_now_kst", lambda: NOW)
    monkeypatch.setattr(router_mod.intraday_snapshot, "get_foreign_position_series", series)
    yield type("Api", (), {
        "state": state,
        "http": staticmethod(lambda: AsyncClient(transport=ASGITransport(app=app), base_url="http://t")),
    })
    app.dependency_overrides.pop(get_session, None)
    await real.__aexit__(None, None, None)
    await _clean()
    await _set_limits(300_000, 1_000_000)
    await engine.dispose()


async def _post(api, body):
    async with api.http() as c:
        return await c.post("/api/auto-trade/manual-buy", json=body)


def _buys():
    return [b for f in FakeKiwoom.instances for b in f.buys]


# ---------------- 순수 함수 ----------------


def test_fit_buy_qty_pure_each_limit():
    f = direct_trader.fit_buy_qty
    caps = [("hard_cap", 1_000_000), ("per_order", 300_000), ("daily", 200_000), ("cash", 500_000)]
    r = f(13_000, qty=100, amount=None, max_buy=False, caps=caps)
    assert (r["qty"], r["limited_by"], r["requested_qty"]) == (15, "daily", 100)
    r = f(13_000, qty=None, amount=None, max_buy=True, caps=caps)
    assert (r["qty"], r["limited_by"]) == (15, "daily")
    r = f(13_000, qty=3, amount=None, max_buy=False, caps=caps)
    assert (r["qty"], r["limited_by"]) == (3, None)
    r = f(13_000, qty=None, amount=100_000, max_buy=False, caps=caps)
    assert (r["qty"], r["requested_qty"], r["requested_notional"]) == (7, 7, 100_000)
    with pytest.raises(direct_trader.DirectTradeError):
        f(13_000, qty=None, amount=5_000, max_buy=False, caps=caps)  # 1주도 못 사는 금액


def test_validate_size_choice():
    v = direct_trader.validate_size_choice
    v(1, None, False)
    for bad in [(None, None, False), (1, 1000, False), (1, None, True)]:
        with pytest.raises(direct_trader.DirectTradeError):
            v(*bad)


# ---------------- 수량 / 금액 / 최대 ----------------


async def test_qty_buys_exactly_that_many(api, env):
    r = await _post(api, {"qty": 10})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 10, PRICE)]
    assert api.state.entry_qty == 10 and api.state.status == "holding"
    assert "수량 직접 지정" in env.logs[-1]["reason"] and env.logs[-1]["signal_snapshot"]["qty"] == 10


async def test_amount_floors_to_shares(api):
    r = await _post(api, {"amount": 100_000})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 7, PRICE)]  # floor(100,000 / 13,000)


async def test_max_uses_per_order_limit(api):
    r = await _post(api, {"max": True})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 23, PRICE)]  # 1건 한도 30만 / 13,000


async def test_custom_ignores_engine_setting(api):
    api.state.order_fixed_qty = 1  # 엔진은 1주 고정이어도 수동 지정은 따르지 않는다
    api.state.order_amount_krw = 20_000
    r = await _post(api, {"qty": 5})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 5, PRICE)]


async def test_partial_fill_holds_actual_qty(api):
    FakeKiwoom.holdings_after_buy = 4
    r = await _post(api, {"qty": 10})
    assert r.status_code == 200, r.text
    assert _buys()[0][1] == 10 and api.state.entry_qty == 4  # 엔진은 실제 체결 수량을 쓴다


# ---------------- 하위호환 ----------------


async def test_no_fields_follows_engine_amount_setting(api):
    api.state.order_amount_krw = 300_000
    r = await _post(api, {})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 23, PRICE)]


async def test_no_fields_follows_engine_fixed_qty(api):
    api.state.order_fixed_qty = 1
    r = await _post(api, {})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 1, PRICE)]


# ---------------- 한도 맞춤 ----------------


async def test_over_per_order_limit_is_reduced_not_rejected(api, env):
    r = await _post(api, {"qty": 100})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 23, PRICE)]
    assert "입력 100주 → 1건 한도 30만원에 맞춰 23주(299,000원)로 줄였습니다." in env.logs[-1]["reason"]


async def test_limited_by_daily_remaining_sums_both_paths(api):
    async with async_session_factory() as s:  # 직접 매매 30만 + 0167A0 수동 26만(20주) = 56만 사용 -> 남은 44만
        s.add(DirectTradeLog(ts=NOW, code="T00001", event_type="buy_filled", qty=30, price=10_000, reason="x"))
        s.add(AutoTradeLog(ts=NOW, event_type="manual_entry", code="0167A0", price=13_000, reason="x",
                           signal_snapshot=json.dumps({"qty": 20, "source": "manual"})))
        await s.commit()
    await _set_limits(1_000_000, 1_000_000)
    r = await _post(api, {"qty": 100})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 33, PRICE)]  # floor(440,000 / 13,000)


async def test_limited_by_cash_without_subtracting_auto_reserve(api):
    api.state.order_amount_krw = 300_000  # 자동매매 몫(직접 매매라면 빼는 돈) — 0167A0 수동은 엔진 슬롯이라 안 뺀다
    FakeKiwoom.cash = 50_000
    r = await _post(api, {"qty": 100})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 3, PRICE)]  # floor(50,000 / 13,000), 몫을 빼면 0주였을 것


async def test_limited_by_hard_cap(api):
    await _set_limits(1_000_000, 1_000_000)
    FakeKiwoom.cash = 5_000_000
    r = await _post(api, {"preview": True, "qty": 500})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert pv["qty"] == 76 and pv["notional"] == 988_000 <= direct_trader.DIRECT_HARD_CAP_KRW
    assert pv["adjusted"]["limited_by"] == "hard_cap"


async def test_limited_by_kiwoom_cap(api, monkeypatch):
    await _set_limits(1_000_000, 1_000_000)
    FakeKiwoom.cash = 5_000_000
    monkeypatch.setattr(router_mod, "MAX_ORDER_NOTIONAL_KRW", 500_000)
    r = await _post(api, {"preview": True, "max": True})
    assert r.json()["qty"] == 38  # floor(500,000 / 13,000)


async def test_zero_qty_rejected_with_reason(api):
    FakeKiwoom.cash = 10_000
    r = await _post(api, {"qty": 3})
    assert r.status_code == 400 and "주문가능금액" in r.json()["detail"]
    assert _buys() == [] and api.state.status == "idle"


async def test_zero_qty_daily_exhausted_reason(api):
    async with async_session_factory() as s:
        s.add(DirectTradeLog(ts=NOW, code="T00001", event_type="buy_filled", qty=100, price=10_000, reason="x"))
        await s.commit()
    r = await _post(api, {"max": True})
    assert r.status_code == 400 and "오늘 남은 한도" in r.json()["detail"]
    assert _buys() == []


async def test_one_share_price_above_per_order_limit_rejected(api):
    await _set_limits(10_000, 1_000_000)  # 1건 한도 1만원 < 1주 13,000원
    r = await _post(api, {"qty": 1})
    assert r.status_code == 400 and "1건 한도" in r.json()["detail"]
    assert _buys() == []


@pytest.mark.parametrize("body", [{"qty": 1, "amount": 20_000}, {"qty": 1, "max": True}, {"qty": 0}, {"amount": -5}])
async def test_invalid_size_choice_400(api, body):
    r = await _post(api, body)
    assert r.status_code == 400
    assert _buys() == []


# ---------------- 미리보기 ----------------


async def test_preview_places_no_order_and_leaves_state(api):
    r = await _post(api, {"preview": True, "qty": 100})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert (pv["qty"], pv["price"], pv["notional"]) == (23, PRICE, 299_000)
    assert pv["adjusted"]["limited_by"] == "per_order" and pv["adjusted"]["requested_qty"] == 100
    assert pv["limits"]["per_order"] == 300_000 and pv["limits"]["remaining_today"] == 1_000_000
    assert pv["remaining_after"] == 1_000_000 - 299_000
    assert all(f.buys == [] for f in FakeKiwoom.instances)  # place_buy_order 호출 0
    assert api.state.status == "idle" and api.state.entry_qty is None


async def test_preview_without_size_shows_engine_sizing(api):
    api.state.order_fixed_qty = 2
    r = await _post(api, {"preview": True})
    assert r.status_code == 200, r.text
    assert r.json()["qty"] == 2 and r.json()["sizing"] == "engine"
    assert _buys() == []


async def test_preview_returns_rule_warnings_instead_of_409_then_confirm_uses_preview_qty(api):
    rules = [{"kind": "take_profit_pct", "value": 3}]  # 손절 없음 -> 주의
    pv = (await _post(api, {"preview": True, "qty": 100, "rules": rules})).json()
    assert pv["warnings"] or pv["infos"] or pv["rules_text"]
    r = await _post(api, {"qty": pv["qty"], "rules": rules, "acknowledge_warnings": True})
    assert r.status_code == 200, r.text
    assert _buys() == [("0167A0", 23, PRICE)]  # 확정은 미리보기 수량 그대로


async def test_preview_blocked_when_killswitch_off(api):
    api.state.enabled = False
    r = await _post(api, {"preview": True, "qty": 1})
    assert r.status_code == 409 and _buys() == []


# ---------------- 오늘 수동 합계 ----------------


async def test_used_today_combines_direct_and_auto_manual_only_today(api):
    prev = NOW - dt.timedelta(days=1)
    async with async_session_factory() as s:
        s.add(DirectTradeLog(ts=NOW, code="T00001", event_type="buy_filled", qty=10, price=10_000, reason="x"))  # 100,000
        s.add(AutoTradeLog(ts=NOW, event_type="manual_entry", code="0167A0", price=13_000, reason="x",
                           signal_snapshot=json.dumps({"qty": 4})))  # 52,000
        s.add(AutoTradeLog(ts=NOW, event_type="entry", code="0167A0", price=13_000, reason="auto",
                           signal_snapshot=json.dumps({"qty": 50})))  # 자동 진입은 제외
        s.add(AutoTradeLog(ts=prev, event_type="manual_entry", code="0167A0", price=13_000, reason="어제",
                           signal_snapshot=json.dumps({"qty": 50})))  # 어제는 제외
        await s.commit()
    async with async_session_factory() as s:
        assert await direct_trader.used_today(s, NOW) == 152_000
