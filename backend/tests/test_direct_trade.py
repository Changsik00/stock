"""직접 매매(모니터 종목) 테스트 (Phase 5.142 2단계, 실주문 경로).

가짜로 바꾸는 것은 키움(``World``)·시계(``Clock``)·체결 대기 sleep·텔레그램뿐이다. 매수/매도 서비스, 라우터,
청산 감시(모니터 틱), 한도 계산, DB 기록은 실제 코드를 scratch DB 위에서 돌린다. 어떤 테스트도 실계좌로 주문하지 않으며
자동매매 킬스위치(``AutoTradeState.enabled``)를 바꾸지 않는다(오히려 변하지 않았음을 검증한다).

영향받는 시간대: 주문 시간대 09:00:30 <= t < 15:19:30(거래일), 모니터 틱 세션 09:00:00~15:30:59.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from app.collectors import auto_trader, direct_trader, watch_monitor
from app.db import async_session_factory, engine
from app.models import (
    AlertEvent,
    AutoTradeLog,
    AutoTradeState,
    DirectPosition,
    DirectTradeLog,
    DirectTradeState,
    Stock,
    WatchItem,
)
from app.routers import direct_trade as router_mod
from tests.watch_helpers import HOLIDAY, SAT, WED, at, require_scratch_db

A, B, C = "T00001", "T00002", "T00003"  # A,B는 관심 종목, C는 관심 종목이 아닌 보유 종목


class Clock:
    def __init__(self):
        self.now = at(WED, 10, 0, 0)

    def __call__(self):
        return self.now


class Sent:
    def __init__(self):
        self.texts: list[str] = []

    async def __call__(self, text):
        self.texts.append(text)
        return True


class World:
    """가짜 키움 — 계좌 보유·호가·시세·주문 기록. 객체 자체가 클라이언트 팩토리이자 클라이언트다."""

    def __init__(self):
        self.holdings: dict[str, int] = {}
        self.cash = 2_000_000
        self.asks: dict[str, int] = {A: 10_000, B: 20_000, C: 5_000}
        self.bids: dict[str, int] = {A: 9_990, B: 19_990, C: 4_995}
        self.prices: dict[str, float] = {A: 10_000.0, B: 20_000.0, C: 5_000.0}
        self.orders: list[tuple] = []
        self.quote_calls: list[list[str]] = []
        self.holding_calls = 0
        self.qty_reads = 0
        self.buy_fill = lambda q: q
        self.sell_fill = lambda q: q
        self.fill_after_reads = 0
        self.order_error: Exception | None = None
        self._n = 0
        self._pending: dict | None = None

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    # ---- 조회
    async def get_account_holdings(self):
        self.holding_calls += 1
        return [
            {"code": c, "name": c, "qty": q, "avg_price": 1.0, "cur_price": 1.0, "pnl_pct": 0.0}
            for c, q in self.holdings.items() if q > 0
        ]

    async def get_orderable_cash(self):
        return self.cash

    async def stock_quote(self, code):
        return {"sel_fpr_bid": f"+{self.asks[code]}", "sel_fpr_req": "100", "buy_fpr_bid": f"-{self.bids[code]}", "buy_fpr_req": "100"}

    async def get_watch_quotes(self, codes):
        self.quote_calls.append(list(codes))
        return [
            {"code": c, "name": c, "price": self.prices[c], "base_price": 10_000.0, "change": 0.0, "flu_rt": 0.0,
             "volume": 1, "trde_prica": 1.0, "cntr_str": 100.0, "open": 1.0, "high": 1.0, "low": 1.0,
             "upl": 99_999_999.0, "lst": 1.0, "cntr_tm": "100000", "date": "20261202"}
            for c in codes if c in self.prices
        ]

    async def get_account_holdings_qty(self, code):
        self.qty_reads += 1
        if self._pending is not None:
            self._pending["reads"] -= 1
            if self._pending["reads"] <= 0:
                self._apply()
        return self.holdings.get(code, 0)

    def _apply(self):
        p, self._pending = self._pending, None
        sign = 1 if p["side"] == "buy" else -1
        self.holdings[p["code"]] = self.holdings.get(p["code"], 0) + sign * p["fill"]

    # ---- 주문
    async def place_buy_order(self, code, qty, price, **kw):
        self.orders.append(("buy", code, qty, price))
        if self.order_error:
            raise self.order_error
        self._n += 1
        self._pending = {"side": "buy", "code": code, "fill": self.buy_fill(qty), "reads": self.fill_after_reads}
        if self.fill_after_reads == 0:
            self._apply()
        return {"ord_no": f"O{self._n}"}

    async def place_sell_order(self, code, qty, price, **kw):
        self.orders.append(("sell", code, qty, price))
        if self.order_error:
            raise self.order_error
        self._n += 1
        self._pending = {"side": "sell", "code": code, "fill": self.sell_fill(qty), "reads": self.fill_after_reads}
        if self.fill_after_reads == 0:
            self._apply()
        return {"ord_no": f"O{self._n}"}

    async def cancel_order(self, code, order_no, qty, **kw):
        self.orders.append(("cancel", code, order_no, qty))
        return {}

    def placed(self, side):
        return [o for o in self.orders if o[0] == side]


class Boom:
    """자동매매 포지션 잠금 대역 — 직접 매매가 이 잠금을 건드리면 즉시 실패한다."""

    async def __aenter__(self):
        raise AssertionError("직접 매매가 자동매매 _position_lock을 잡았다")

    async def __aexit__(self, *exc):
        return False

    def locked(self):
        return False


@pytest.fixture
async def env(monkeypatch):
    require_scratch_db()
    await engine.dispose()
    direct_trader.reset_memory()
    watch_monitor.reset_memory()
    await _clean()
    async with async_session_factory() as s:
        for code in (A, B, C):
            s.add(Stock(code=code, name=f"테스트{code[-1]}", market="KOSPI", is_etf=False))
        s.add(WatchItem(code=A, name="테스트1", market="KOSPI", sort_order=0))
        s.add(WatchItem(code=B, name="테스트2", market="KOSPI", sort_order=1))
        row = await s.get(AutoTradeState, 1)
        if row is None:
            s.add(AutoTradeState(id=1))
        await s.commit()
        row = await s.get(AutoTradeState, 1)
        assert row.enabled is False, "킬스위치가 켜진 DB에서는 이 테스트를 돌리지 않는다"
        row.order_amount_krw = None
        await s.commit()
    world, clock, sent = World(), Clock(), Sent()
    sleeps: list[float] = []

    async def fake_sleep(sec):
        sleeps.append(sec)

    monkeypatch.setattr(direct_trader, "KiwoomClient", world)
    monkeypatch.setattr(direct_trader, "_now", clock)
    monkeypatch.setattr(direct_trader, "_sleep", fake_sleep)
    monkeypatch.setattr(direct_trader, "send_telegram", sent)
    monkeypatch.setattr(auto_trader, "_position_lock", Boom())
    e = type("Env", (), {})()
    e.world, e.clock, e.sent, e.sleeps = world, clock, sent, sleeps
    yield e
    await direct_trader.drain()
    await _clean()
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, 1)
        row.order_amount_krw = None
        await s.commit()
    await engine.dispose()


async def _clean():
    async with async_session_factory() as s:
        await s.execute(delete(DirectPosition))
        await s.execute(delete(DirectTradeLog))
        await s.execute(delete(DirectTradeState))
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        await s.commit()


def http():
    app = FastAPI()
    app.include_router(router_mod.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def switch(on=True):
    async with async_session_factory() as s:
        await direct_trader.set_enabled(s, on, at(WED, 9, 0, 0))


async def post_buy(**kw):
    body = {"code": A, "qty": 10, "price_mode": "best", "acknowledge": True}
    body.update(kw)
    async with http() as c:
        return await c.post("/api/direct-trade/buy", json=body)


async def positions():
    async with async_session_factory() as s:
        return (await s.execute(select(DirectPosition).order_by(DirectPosition.id))).scalars().all()


async def logs(event_type=None):
    async with async_session_factory() as s:
        q = select(DirectTradeLog).order_by(DirectTradeLog.id)
        if event_type:
            q = q.where(DirectTradeLog.event_type == event_type)
        return (await s.execute(q)).scalars().all()


async def alerts(kind=None):
    async with async_session_factory() as s:
        q = select(AlertEvent).order_by(AlertEvent.id)
        if kind:
            q = q.where(AlertEvent.kind == kind)
        return (await s.execute(q)).scalars().all()


async def add_position(code=A, qty=10, avg=10_000.0, rules=None, status="open", entry_at=None, exit_at=None, peak=None):
    async with async_session_factory() as s:
        p = DirectPosition(
            code=code, name=f"테스트{code[-1]}", qty=qty, avg_price=avg, entry_at=entry_at or at(WED, 9, 30),
            rules=json.dumps(rules if rules is not None else [{"kind": "stop_loss_pct", "value": 2.0}]),
            status=status, exit_at=exit_at, peak_price=peak,
        )
        s.add(p)
        await s.commit()
        return p.id


async def auto_snapshot():
    async with async_session_factory() as s:
        r = await s.get(AutoTradeState, 1)
        n = (await s.execute(select(func.count()).select_from(AutoTradeLog))).scalar_one()
        return (r.enabled, r.status, r.entry_price, r.entry_qty, r.order_amount_krw, n)


# ============================================================ 순수: 주문 시간대


@pytest.mark.parametrize(
    "day,h,m,s,ok",
    [
        (WED, 9, 0, 29, False), (WED, 9, 0, 30, True), (WED, 12, 0, 0, True),
        (WED, 15, 19, 29, True), (WED, 15, 19, 30, False), (WED, 15, 25, 0, False),
        (SAT, 10, 0, 0, False), (HOLIDAY, 10, 0, 0, False),
    ],
)
def test_window_open(day, h, m, s, ok):
    assert direct_trader.window_open(at(day, h, m, s)) is ok


# ============================================================ 매수 체결 처리


async def test_buy_full_fill(env):
    await switch()
    r = await post_buy(rules=[{"kind": "stop_loss_pct", "value": 2}, {"kind": "take_profit_pct", "value": 3}])
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["outcome"] == "full" and j["filled_qty"] == 10
    assert env.world.orders == [("buy", A, 10, 10_000)]
    (p,) = await positions()
    assert (p.status, p.qty, float(p.avg_price), p.code) == ("open", 10, 10_000.0, A)
    assert p.entry_order_no == "O1"
    assert [x["kind"] for x in json.loads(p.rules)] == ["stop_loss_pct", "take_profit_pct"]
    assert [x.event_type for x in await logs()] == ["switch", "buy_order", "buy_filled"]
    (al,) = await alerts("direct_buy")
    assert al.code == A and "10주 매수 체결" in al.message
    await direct_trader.drain()
    assert any(("직접매매" in t.split("\n")[0]) and "10주 매수 체결" in t for t in env.sent.texts)
    assert env.sleeps == []  # 첫 조회에서 바로 확인 — 대기 없음


async def test_buy_waits_for_delayed_fill(env):
    await switch()
    env.world.fill_after_reads = 3  # 세 번째 조회에서 보유가 반영된다
    r = await post_buy()
    assert r.json()["outcome"] == "full"
    assert env.sleeps == [3.0, 3.0]  # 두 번 기다린 뒤 확인
    assert not any(o[0] == "cancel" for o in env.world.orders)


async def test_buy_partial_fill_cancels_remainder(env):
    await switch()
    env.world.buy_fill = lambda q: 4
    r = await post_buy()
    j = r.json()
    assert r.status_code == 200 and j["outcome"] == "partial" and j["filled_qty"] == 4
    assert ("cancel", A, "O1", 6) in env.world.orders
    (p,) = await positions()
    assert (p.status, p.qty) == (("open"), 4)
    assert float(sum(float(x.qty * x.price) for x in await logs("buy_filled"))) == 40_000.0  # 체결분만 한도에 반영
    assert len(await alerts("direct_buy")) == 1
    assert sum(env.sleeps) == 30.0  # 30초 기다린 뒤 취소


async def test_buy_zero_fill_cancels_and_records_failed(env):
    await switch()
    env.world.buy_fill = lambda q: 0
    r = await post_buy()
    j = r.json()
    assert r.status_code == 200 and j["outcome"] == "failed"
    assert ("cancel", A, "O1", 10) in env.world.orders
    (p,) = await positions()
    assert (p.status, p.qty) == ("failed", 0)
    assert env.world.holdings.get(A, 0) == 0
    assert len(await alerts("direct_fail")) == 1 and await alerts("direct_buy") == []
    assert [x.event_type for x in await logs()][-1] == "buy_failed"


async def test_buy_order_error_is_502_and_no_position(env):
    await switch()
    env.world.order_error = RuntimeError("거부")
    r = await post_buy()
    assert r.status_code == 502
    (p,) = await positions()
    assert p.status == "failed"
    assert (await logs("buy_error")) and (await alerts("direct_fail"))


async def test_buy_amount_sizing_and_limit_price(env):
    await switch()
    r = await post_buy(qty=None, amount=95_000, price_mode="limit", limit_price=10_000)
    assert r.json()["ordered_qty"] == 9  # floor(95,000/10,000)
    assert env.world.orders[0] == ("buy", A, 9, 10_000)


# ============================================================ 미리보기는 주문하지 않는다


async def test_preview_places_no_order(env):
    await switch()
    r = await post_buy(acknowledge=False, rules=[{"kind": "stop_loss_pct", "value": 2}, {"kind": "take_profit_pct", "value": 3}])
    assert r.status_code == 200, r.text
    pv = r.json()["preview"]
    assert (pv["qty"], pv["price"], pv["notional"]) == (10, 10_000, 100_000)
    assert pv["remaining_today"] == 1_000_000 and pv["remaining_after"] == 900_000
    assert pv["usable_cash"] == 1_000_000 and pv["auto_reserve"] == 1_000_000 and pv["orderable_cash"] == 2_000_000
    assert pv["rules_text"] == "손절 -2% / 익절 +3%"
    assert env.world.orders == []
    assert await positions() == []
    assert [x.event_type for x in await logs()] == ["switch"]
    assert await alerts() == []


async def test_preview_warns_when_no_stop(env):
    await switch()
    r = await post_buy(acknowledge=False, rules=[{"kind": "take_profit_pct", "value": 3}])
    ws = r.json()["preview"]["warnings"]
    assert any("손절 조건이 없습니다" in w and "자동으로 팔리지 않으며" in w for w in ws)
    assert not any("15:10" in w for w in ws)  # 자동매매 엔진 전용 문구가 섞이지 않는다


# ============================================================ 거부 사유 (모두 주문 0건)


async def assert_rejected(env, r, status, text):
    assert r.status_code == status, r.text
    assert text in r.json()["detail"], r.json()
    assert env.world.orders == []


async def test_reject_switch_off(env):
    r = await post_buy()
    await assert_rejected(env, r, 409, "스위치가 꺼져")
    assert await positions() == []


async def test_reject_target_code(env):
    await switch()
    async with async_session_factory() as s:  # 관심 종목에 있어도 거부돼야 한다
        s.add(WatchItem(code="0167A0", name="자동매매대상", market="KOSPI", sort_order=9))
        await s.commit()
    r = await post_buy(code="0167A0")
    await assert_rejected(env, r, 400, "자동매매 전용")


async def test_reject_not_in_watchlist(env):
    await switch()
    r = await post_buy(code=C)
    await assert_rejected(env, r, 400, "관심 종목")


@pytest.mark.parametrize(
    "when",
    [at(WED, 9, 0, 10), at(WED, 15, 19, 40), at(SAT, 10, 0, 0), at(HOLIDAY, 10, 0, 0)],
    ids=["09:00:10", "15:19:40", "토요일", "휴장일"],
)
async def test_reject_outside_window(env, when):
    await switch()
    env.clock.now = when
    r = await post_buy()
    await assert_rejected(env, r, 409, "주문 시간")
    assert await positions() == []


@pytest.mark.parametrize("when", [at(WED, 9, 0, 30), at(WED, 15, 19, 29)], ids=["09:00:30", "15:19:29"])
async def test_window_boundaries_accept(env, when):
    await switch()
    env.clock.now = when
    r = await post_buy(acknowledge=False)
    assert r.status_code == 200 and "preview" in r.json()


async def test_over_per_order_limit_is_adjusted_not_rejected(env):
    """Phase 5.151: 1건 한도 초과는 거부하지 않고 허용 최대 수량으로 맞춘다."""
    await switch()
    r = await post_buy(qty=31, acknowledge=False)  # 310,000원 -> 30주
    pv = r.json()["preview"]
    assert pv["qty"] == 30 and pv["adjusted"]["limited_by"] == "per_order" and pv["adjusted"]["requested_qty"] == 31
    assert "1건 한도 30만원" in pv["adjusted"]["text"]
    r2 = await post_buy(qty=31)
    assert r2.status_code == 200 and r2.json()["outcome"] == "full" and env.world.placed("buy")[0][2] == 30
    r3 = await post_buy(code=B, qty=15, acknowledge=False)  # 정확히 30만원은 맞춤 없음
    assert r3.json()["preview"]["adjusted"] is None


async def test_amount_over_limit_is_adjusted(env):
    await switch()
    r = await post_buy(qty=None, amount=500_000, acknowledge=False)
    pv = r.json()["preview"]
    assert pv["qty"] == 30 and pv["adjusted"]["requested_notional"] == 500_000 and pv["adjusted"]["notional"] == 300_000
    assert "입력 50만원" in pv["adjusted"]["text"]


async def test_daily_total_exceeded_is_adjusted_to_remaining(env):
    await switch()
    async with async_session_factory() as s:  # 오늘 이미 80만원 매수 체결
        s.add(DirectTradeLog(ts=at(WED, 9, 40), code=B, event_type="buy_filled", qty=40, price=20_000, reason="x"))
        await s.commit()
    r = await post_buy(qty=30, acknowledge=False)  # 30만원 > 남은 20만원 -> 20주
    pv = r.json()["preview"]
    assert pv["qty"] == 20 and pv["adjusted"]["limited_by"] == "daily"
    r2 = await post_buy(qty=30)
    assert r2.status_code == 200 and env.world.placed("buy")[0][2] == 20


async def test_reject_when_daily_limit_exhausted_zero_shares(env):
    await switch()
    async with async_session_factory() as s:
        s.add(DirectTradeLog(ts=at(WED, 9, 40), code=B, event_type="buy_filled", qty=50, price=20_000, reason="x"))
        await s.commit()
    r = await post_buy(qty=1)
    await assert_rejected(env, r, 400, "오늘 남은 한도 0원")


async def test_cash_limit_adjusts_and_reports_cash(env):
    await switch()
    env.world.cash = 1_200_000  # 쓸 수 있는 돈 20만원
    r = await post_buy(qty=25, acknowledge=False)
    pv = r.json()["preview"]
    assert pv["qty"] == 20 and pv["adjusted"]["limited_by"] == "cash"


# ---- 최대 매수: 세 한도(쓸 수 있는 돈·1건·오늘 남은 한도) 중 가장 작은 값


async def test_max_buy_bound_by_per_order(env):
    await switch()
    r = await post_buy(qty=None, max=True)
    assert r.status_code == 200 and env.world.placed("buy")[0][2] == 30  # 30만원 / 1만원


async def test_max_buy_bound_by_daily_remaining(env):
    await switch()
    async with async_session_factory() as s:
        s.add(DirectTradeLog(ts=at(WED, 9, 40), code=B, event_type="buy_filled", qty=40, price=20_000, reason="x"))
        await s.commit()
    pv = (await post_buy(qty=None, max=True, acknowledge=False)).json()["preview"]
    assert pv["qty"] == 20 and pv["max_buy"]["limited_by"] == "daily"


async def test_max_buy_bound_by_cash(env):
    await switch()
    env.world.cash = 1_150_000  # 쓸 수 있는 돈 15만원
    pv = (await post_buy(qty=None, max=True, acknowledge=False)).json()["preview"]
    assert pv["qty"] == 15 and pv["max_buy"]["limited_by"] == "cash"


async def test_max_buy_exclusive_with_qty_and_amount(env):
    await switch()
    await assert_rejected(env, await post_buy(max=True, qty=5), 400, "하나만")
    await assert_rejected(env, await post_buy(qty=None, amount=50_000, max=True), 400, "하나만")


async def test_max_buy_zero_shares_rejected_with_reason(env):
    await switch()
    env.world.cash = 1_005_000  # 쓸 수 있는 돈 5천원 < 1주
    r = await post_buy(qty=None, max=True)
    await assert_rejected(env, r, 400, "쓸 수 있는 돈이 5,000원")


# ---- 사용자 설정 한도·하드캡


async def put_limits(per, daily):
    async with http() as c:
        return await c.put("/api/direct-trade/limits", json={"max_order_krw": per, "daily_buy_krw": daily})


async def test_limits_setting_is_applied_and_logged(env):
    await switch()
    r = await put_limits(500_000, 800_000)
    assert r.status_code == 200 and r.json()["per_order"] == 500_000
    pv = (await post_buy(qty=60, acknowledge=False)).json()["preview"]
    assert pv["qty"] == 50 and pv["adjusted"]["limited_by"] == "per_order"
    async with http() as c:
        j = (await c.get("/api/direct-trade/state")).json()
    assert j["limits"]["per_order"] == 500_000 and j["limits"]["daily"] == 800_000
    assert j["limits"]["remaining_today"] == 800_000 and j["limits"]["hard_cap"] == 1_000_000
    assert j["limits"]["max_buy_krw"] == 500_000
    assert (await logs("limits"))[0].reason.startswith("직접 매매 한도 변경")
    assert j["enabled"] is True  # 스위치는 그대로


@pytest.mark.parametrize(
    "per,daily",
    [(1_000_001, 1_000_001), (300_000, 1_000_001), (400_000, 300_000), (-1, 500_000), (5_000, 500_000), (0, 0)],
)
async def test_limits_validation_rejects(env, per, daily):
    await switch()
    r = await put_limits(per, daily)
    assert r.status_code == 400
    async with http() as c:
        assert (await c.get("/api/direct-trade/state")).json()["limits"]["per_order"] == 300_000


async def test_limits_non_integer_rejected(env):
    async with http() as c:
        r = await c.put("/api/direct-trade/limits", json={"max_order_krw": "abc", "daily_buy_krw": 500_000})
    assert r.status_code == 422


async def test_limits_null_falls_back_to_defaults(env):
    async with async_session_factory() as s:
        s.add(DirectTradeState(id=1, enabled=True))  # 컬럼 NULL
        await s.commit()
    async with async_session_factory() as s:
        assert await direct_trader.get_limits(s) == (300_000, 1_000_000)


async def test_hard_cap_double_defence_even_if_db_exceeds(env):
    """DB에 직접 100만 초과를 써 넣어도(검증 우회) 판정은 하드캡 이하."""
    await switch()
    async with async_session_factory() as s:
        row = await s.get(DirectTradeState, 1)
        row.max_order_krw, row.daily_buy_krw = 5_000_000, 5_000_000
        await s.commit()
    env.world.cash = 9_000_000
    pv = (await post_buy(code=B, qty=1000, acknowledge=False)).json()["preview"]
    assert pv["notional"] <= 1_000_000 and pv["adjusted"]["limited_by"] == "hard_cap"
    r = await post_buy(qty=None, max=True)
    assert r.status_code == 200
    assert env.world.placed("buy")[0][2] * env.world.asks[A] <= 1_000_000


async def test_daily_total_ignores_yesterday(env):
    await switch()
    async with async_session_factory() as s:
        s.add(DirectTradeLog(ts=at(dt.date(2026, 12, 1), 14, 0), code=B, event_type="buy_filled", qty=50, price=20_000, reason="x"))
        await s.commit()
    r = await post_buy(qty=30)
    assert r.status_code == 200 and r.json()["outcome"] == "full"


async def test_reject_cash_minus_auto_reserve_is_zero(env):
    await switch()
    env.world.cash = 985_983  # 자동매매 몫 100만원보다 적다 -> 쓸 수 있는 돈 0원
    r = await post_buy()
    await assert_rejected(env, r, 400, "자동매매 1회 매수 금액 100만원을 비워 두어 직접 매매에 쓸 수 있는 돈이 0원")


async def test_reject_cash_below_one_share(env):
    await switch()
    env.world.cash = 1_005_000  # 쓸 수 있는 돈 5,000원 < 1주(10,000원)
    r = await post_buy(qty=25)
    await assert_rejected(env, r, 400, "쓸 수 있는 돈이 5,000원")


async def test_reserve_follows_auto_trade_order_amount_setting(env):
    await switch()
    async with async_session_factory() as s:
        (await s.get(AutoTradeState, 1)).order_amount_krw = 300_000  # 자동매매 몫 30만원
        await s.commit()
    env.world.cash = 500_000  # 쓸 수 있는 돈 20만원
    r = await post_buy(qty=20)
    assert r.status_code == 200 and r.json()["outcome"] == "full"
    r2 = await post_buy(code=B, qty=11, acknowledge=False)  # 22만원 -> 쓸 수 있는 돈 20만원에 맞춰 10주
    pv = r2.json()["preview"]
    assert pv["qty"] == 10 and pv["adjusted"]["limited_by"] == "cash"


async def test_reject_duplicate_open_position(env):
    await switch()
    await add_position(A)
    r = await post_buy()
    await assert_rejected(env, r, 409, "이미")


async def test_reject_when_account_already_holds_code(env):
    await switch()
    env.world.holdings[A] = 3
    r = await post_buy()
    await assert_rejected(env, r, 409, "계좌가 이미")
    assert await positions() == []


@pytest.mark.parametrize(
    "limit,status,text",
    [(11_100, 400, "±10%"), (8_900, 400, "±10%"), (10_005, 400, "호가 단위"), (11_000, 200, None), (9_000, 200, None)],
)
async def test_limit_price_band_and_tick(env, limit, status, text):
    await switch()
    r = await post_buy(price_mode="limit", limit_price=limit, acknowledge=False)
    assert r.status_code == status, r.text
    if text:
        assert text in r.json()["detail"]
        assert env.world.orders == []
    else:
        assert "preview" in r.json()


async def test_limit_below_ask_warns_and_unfilled_is_cancelled(env):
    await switch()
    env.world.buy_fill = lambda q: 0
    r = await post_buy(price_mode="limit", limit_price=9_900, acknowledge=False)
    assert any("바로 체결되지 않습니다" in w for w in r.json()["preview"]["warnings"])
    r2 = await post_buy(price_mode="limit", limit_price=9_900)
    assert r2.json()["outcome"] == "failed" and ("cancel", A, "O1", 10) in env.world.orders


@pytest.mark.parametrize(
    "kw,text",
    [({"qty": 5, "amount": 50_000}, "하나만"), ({"qty": None}, "하나만"), ({"qty": None, "amount": 5_000}, "1주도 살 수 없습니다"),
     ({"qty": 0}, "수량"), ({"rules": [{"kind": "stop_loss_pct", "value": 50}]}, "손절")],
)
async def test_reject_bad_input(env, kw, text):
    await switch()
    r = await post_buy(**kw)
    await assert_rejected(env, r, 400, text)


# ============================================================ 청산 감시 (모니터 10초 틱)


async def no_bars(code):
    return {"bars": [], "cached_at": "x"}


async def tick(env, now):
    sent = Sent()
    async with async_session_factory() as s:
        r = await watch_monitor.run_watch_tick(s, client_factory=env.world, now=now, send=sent, bars_source=no_bars)
    await watch_monitor.drain_notifications()
    await direct_trader.drain()
    env.tick_sent = sent
    return r


async def test_stop_loss_triggers_one_sell_at_best_bid(env):
    await switch()
    pid = await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_790.0  # -2.1%
    env.world.bids[A] = 9_780
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.placed("sell") == [("sell", A, 10, 9_780)]
    (p,) = await positions()
    assert p.status == "closed" and float(p.exit_price) == 9_780.0 and float(p.pnl) == (9_780 - 10_000) * 10
    assert "손절 -2%" in p.exit_reason
    (e,) = await logs("sell_filled")
    assert e.qty == 10
    (al,) = await alerts("direct_sell")
    assert "매도 체결" in al.message and "-2,200원" in al.message
    assert env.world.holdings[A] == 0


async def test_no_double_sell_across_ticks(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_700.0
    await tick(env, at(WED, 10, 0, 0))
    await tick(env, at(WED, 10, 0, 10))
    await tick(env, at(WED, 10, 0, 20))
    assert len(env.world.placed("sell")) == 1  # 청산 완료 후 다시 팔지 않는다


async def test_unconfirmed_sell_retries_only_after_gap(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_700.0
    env.world.sell_fill = lambda q: 0  # 체결 안 됨
    await tick(env, at(WED, 10, 0, 0))
    assert len(env.world.placed("sell")) == 1
    (p,) = await positions()
    assert p.status == "open" and p.qty == 10  # 포지션 유지
    assert len(await alerts("direct_fail")) == 1
    await tick(env, at(WED, 10, 0, 10))
    await tick(env, at(WED, 10, 0, 50))
    assert len(env.world.placed("sell")) == 1  # 60초 안에는 재시도 없음
    await tick(env, at(WED, 10, 1, 1))
    assert len(env.world.placed("sell")) == 2


async def test_partial_sell_keeps_remainder(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_700.0
    env.world.sell_fill = lambda q: 6
    await tick(env, at(WED, 10, 0, 0))
    (p,) = await positions()
    assert (p.status, p.qty) == ("open", 4)
    assert ("cancel", A, "O1", 4) in env.world.orders


async def test_switch_off_means_no_sell(env):
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])  # 스위치 꺼짐(기본)
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_000.0
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.orders == []
    (p,) = await positions()
    assert p.status == "open"


@pytest.mark.parametrize("when", [at(WED, 9, 0, 10), at(WED, 15, 20, 0)], ids=["09:00:10", "15:20:00"])
async def test_outside_window_no_sell_but_alert_once(env, when):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_700.0
    await tick(env, when)
    await tick(env, when + dt.timedelta(seconds=10))
    assert env.world.orders == []
    (al,) = await alerts("direct_fail")  # 하루 한 번만 알린다
    assert "장 시간이 아닙니다" in al.message and "다음 장" in al.message
    (p,) = await positions()
    assert p.status == "open"
    assert len(await logs("exit_deferred")) == 1
    # 같은 포지션이 주문 시간대에 들어오면 그때 판다
    await tick(env, at(WED, 10, 0, 0))
    assert len(env.world.placed("sell")) == 1


async def test_held_direct_code_added_to_single_quote_call(env):
    await switch()
    await add_position(C, 10, 5_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])  # 관심 종목이 아님
    env.world.holdings[C] = 10
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.quote_calls == [[A, B, C]]  # 호출 한 번, 보유 종목 포함
    assert watch_monitor.get_quote(C)["price"] == 5_000.0
    assert C not in watch_monitor._QUOTES  # 관심 종목 시세 캐시와 섞이지 않는다
    env.world.prices[C] = 4_800.0  # -4%
    env.world.bids[C] = 4_795
    await tick(env, at(WED, 10, 0, 10))
    assert env.world.placed("sell") == [("sell", C, 10, 4_795)]


async def test_trailing_peak_is_persisted_then_triggers(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "trail_pct", "value": 1.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 10_300.0
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.orders == []
    (p,) = await positions()
    assert float(p.peak_price) == 10_300.0
    env.world.prices[A] = 10_190.0  # 고점 대비 -1.07%
    await tick(env, at(WED, 10, 0, 10))
    assert len(env.world.placed("sell")) == 1


async def test_closing_position_not_resold_inflight_or_recent(env):
    await switch()
    pid = await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}], status="closing", exit_at=at(WED, 9, 59, 55))
    env.world.holdings[A] = 10
    env.world.prices[A] = 9_700.0
    direct_trader._INFLIGHT.add(pid)  # 이 프로세스에서 매도 진행 중
    await tick(env, at(WED, 10, 0, 0))
    await tick(env, at(WED, 10, 0, 10))
    assert env.world.orders == []
    direct_trader._INFLIGHT.discard(pid)  # 재시작 직후 — 아직 오래되지 않은 closing도 건드리지 않는다
    await tick(env, at(WED, 10, 0, 20))
    assert env.world.orders == []
    (p,) = await positions()
    assert p.status == "closing"


async def test_restart_stuck_closing_zero_holdings_is_closed_without_selling(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}], status="closing", exit_at=at(WED, 9, 50, 0))
    env.world.holdings[A] = 0  # 이미 팔렸다
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.orders == []
    (p,) = await positions()
    assert p.status == "closed" and "계좌 0주 확인" in p.exit_reason
    assert await logs("reconcile_closed")


async def test_restart_stuck_closing_with_holdings_reopens_without_immediate_sell(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}], status="closing", exit_at=at(WED, 9, 50, 0))
    env.world.holdings[A] = 7
    await tick(env, at(WED, 10, 0, 0))  # 시세는 정상(손절 아님)
    (p,) = await positions()
    assert (p.status, p.qty) == ("open", 7)
    assert env.world.orders == []


async def test_restart_stuck_opening_is_reconciled(env):
    await switch()
    await add_position(A, 10, 10_000.0, [], status="opening", entry_at=at(WED, 9, 50, 0))
    env.world.holdings[A] = 10
    await add_position(B, 5, 20_000.0, [], status="opening", entry_at=at(WED, 9, 50, 0))
    await tick(env, at(WED, 10, 0, 0))
    ps = {p.code: p for p in await positions()}
    assert (ps[A].status, ps[A].qty) == ("open", 10)
    assert (ps[B].status, ps[B].qty) == ("failed", 0)


async def test_opening_counts_toward_daily_limit_and_blocks_duplicate(env):
    await switch()
    await add_position(B, 20, 20_000.0, [], status="opening", entry_at=at(WED, 9, 59, 0))  # 40만원 진행 중
    async with async_session_factory() as s:
        assert await direct_trader.used_today(s, at(WED, 10, 0, 0)) == 400_000
    r = await post_buy(code=B)
    assert r.status_code == 409  # 같은 종목 중복


# ============================================================ 수동 매도 / 규칙 수정 / 상태 / 스위치


async def test_manual_sell_preview_then_execute(env):
    pid = await add_position(A, 10, 10_000.0)
    env.world.holdings[A] = 10  # 스위치는 꺼져 있어도 팔 수 있다
    async with http() as c:
        r = await c.post("/api/direct-trade/sell", json={"position_id": pid})
        assert r.status_code == 200 and r.json()["preview"]["price"] == 9_990
        assert r.json()["preview"]["est_pnl_krw"] == (9_990 - 10_000) * 10
        assert env.world.orders == []
        r2 = await c.post("/api/direct-trade/sell", json={"position_id": pid, "acknowledge": True})
    assert r2.status_code == 200 and r2.json()["outcome"] == "full"
    assert env.world.placed("sell") == [("sell", A, 10, 9_990)]
    (p,) = await positions()
    assert p.status == "closed" and float(p.pnl) == -100.0


async def test_manual_sell_rejected_outside_window_and_for_target_code(env):
    pid = await add_position(A, 10, 10_000.0)
    env.clock.now = at(WED, 15, 25, 0)
    async with http() as c:
        r = await c.post("/api/direct-trade/sell", json={"position_id": pid, "acknowledge": True})
        assert r.status_code == 409 and "주문 시간" in r.json()["detail"]
        env.clock.now = at(WED, 10, 0, 0)
        tid = await add_position("0167A0", 1, 13_000.0)
        r2 = await c.post("/api/direct-trade/sell", json={"position_id": tid, "acknowledge": True})
        assert r2.status_code == 400 and "자동매매 전용" in r2.json()["detail"]
        r3 = await c.post("/api/direct-trade/sell", json={"position_id": 999999, "acknowledge": True})
        assert r3.status_code == 404
    assert env.world.orders == []


async def test_put_rules(env):
    pid = await add_position(A, 10, 10_000.0)
    async with http() as c:
        bad = await c.put(f"/api/direct-trade/positions/{pid}/rules", json={"rules": [{"kind": "stop_loss_pct", "value": 99}]})
        assert bad.status_code == 400
        warn = await c.put(f"/api/direct-trade/positions/{pid}/rules", json={"rules": [{"kind": "take_profit_pct", "value": 3}]})
        assert warn.status_code == 409 and "손절 조건이 없습니다" in warn.json()["detail"]
        ok = await c.put(
            f"/api/direct-trade/positions/{pid}/rules",
            json={"rules": [{"kind": "take_profit_pct", "value": 3}, {"kind": "stop_loss_pct", "value": 1.5}]},
        )
    assert ok.status_code == 200
    (p,) = await positions()
    assert [r["kind"] for r in json.loads(p.rules)] == ["take_profit_pct", "stop_loss_pct"]
    assert await logs("rules_update")


async def test_state_endpoint_shape_and_pnl(env):
    await switch()
    await add_position(A, 10, 10_000.0, [{"kind": "stop_loss_pct", "value": 2.0}])
    env.world.holdings[A] = 10
    env.world.prices[A] = 10_100.0
    await tick(env, at(WED, 10, 0, 0))  # 시세 캐시 채우기
    async with http() as c:
        j = (await c.get("/api/direct-trade/state")).json()
    assert j["enabled"] is True and j["window_open"] is True
    assert j["limits"] == {
        "per_order": 300_000, "daily": 1_000_000, "used_today": 0, "remaining_today": 1_000_000,
        "hard_cap": 1_000_000, "min_order": 10_000, "max_buy_krw": 300_000, "max_buy_auto_krw": 300_000,
    }
    assert j["cash"] == {"orderable": 2_000_000, "auto_reserve": 1_000_000, "usable": 1_000_000, "error": None}
    (pos,) = j["positions"]
    assert pos["current_price"] == 10_100.0 and pos["pnl_pct"] == 1.0 and pos["pnl_krw"] == 1_000
    assert pos["rules_text"] == "손절 -2%"
    assert j["log"][0]["event_type"] == "switch"


async def test_state_default_switch_off_and_toggle(env):
    async with http() as c:
        assert (await c.get("/api/direct-trade/state")).json()["enabled"] is False
        assert (await c.post("/api/direct-trade/toggle", json={"enabled": True})).json() == {"enabled": True}
        assert (await c.get("/api/direct-trade/state")).json()["enabled"] is True
        assert (await c.post("/api/direct-trade/toggle", json={"enabled": False})).json() == {"enabled": False}
    assert [x.event_type for x in await logs()] == ["switch", "switch"]


async def test_analyze_endpoint_has_no_engine_scenarios(env):
    async with http() as c:
        r = await c.post("/api/direct-trade/rules/analyze", json={"code": A, "rules": [{"kind": "take_profit_pct", "value": 3}]})
    j = r.json()
    assert j["scenarios"] == [] and j["errors"] == []
    assert any("손절 조건이 없습니다" in w for w in j["warnings"])
    assert env.world.orders == [] and env.world.quote_calls == []  # 키움을 부르지 않는다


# ============================================================ 자동매매는 건드리지 않는다


async def test_auto_trade_state_untouched_by_direct_buy_and_sell(env):
    await switch()
    before = await auto_snapshot()
    r = await post_buy(rules=[{"kind": "stop_loss_pct", "value": 2}])
    assert r.json()["outcome"] == "full"  # Boom 잠금이 잡히지 않았다는 뜻이기도 하다
    env.world.prices[A] = 9_700.0
    await tick(env, at(WED, 10, 0, 0))
    assert env.world.placed("sell") != []
    assert await auto_snapshot() == before  # enabled/status/entry/order_amount/auto_trade_log 개수 모두 그대로
    assert before[0] is False
