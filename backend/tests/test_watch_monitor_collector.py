"""run_watch_tick 통합 테스트 (Phase 5.141) — 가짜인 것은 키움 클라이언트·텔레그램·시계뿐, DB는 scratch DB의 실제 행."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from sqlalchemy import delete, func, select

from app.collectors import watch_monitor
from app.quant.watch_alerts import telegram_text
from app.db import async_session_factory, engine
from app.models import AlertEvent, Stock, StockOhlcv, WatchItem
from tests.watch_helpers import HOLIDAY, SAT, WED, at, reset_tables


@pytest.fixture(autouse=True)
async def _setup():
    await engine.dispose()
    await reset_tables(("T00001", "테스트전자"), ("T00002", "테스트하이닉스"))
    async with async_session_factory() as s:
        await s.execute(delete(StockOhlcv).where(StockOhlcv.code.like("T%")))
        await s.commit()
    watch_monitor.reset_memory()
    yield
    async with async_session_factory() as s:
        await s.execute(delete(StockOhlcv).where(StockOhlcv.code.like("T%")))
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        await s.commit()
    await engine.dispose()


@pytest.fixture(autouse=True)
def _no_real_bars(monkeypatch):
    """1단계 테스트는 1분봉과 무관 — 실제 키움(ka10080)으로 나가지 않게 빈 봉 소스로 대체(외부 소스 가짜)."""
    async def empty(code):
        return {"bars": []}

    monkeypatch.setattr(watch_monitor, "_default_bars_source", empty)


def quote(code="T00001", price=10000.0, flu=0.0, **kw):
    q = {"code": code, "name": "x", "price": price, "base_price": 10000.0, "change": 0.0, "flu_rt": flu,
         "volume": 1000, "trde_prica": 5000.0, "cntr_str": 100.0, "open": price, "high": price, "low": price,
         "upl": 13000.0, "lst": 7000.0, "cntr_tm": "090000", "date": "20261202"}
    q.update(kw)
    return q


class FakeKiwoom:
    """외부 소스(키움)만 대체. 호출 기록 + 시나리오별 응답/예외."""

    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls: list[list[str]] = []
        self.holdings: list[dict] = []  # 2단계: get_account_holdings 응답
        self.holdings_error: Exception | None = None
        self.holding_calls = 0

    async def get_account_holdings(self):
        self.holding_calls += 1
        if self.holdings_error:
            raise self.holdings_error
        return self.holdings

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_watch_quotes(self, codes):
        self.calls.append(list(codes))
        if self.error:
            raise self.error
        return self.responses.pop(0) if self.responses else []


class Sent:
    def __init__(self):
        self.texts: list[str] = []

    async def __call__(self, text):
        self.texts.append(text)
        return True


async def add_item(code="T00001", name="테스트전자", **kw):
    async with async_session_factory() as s:
        s.add(WatchItem(code=code, name=name, market="KOSPI", sort_order=0, **kw))
        await s.commit()


async def tick(fake, now, sent=None):
    sent = sent or Sent()
    async with async_session_factory() as s:
        r = await watch_monitor.run_watch_tick(s, client_factory=fake, now=now, send=sent)
    await watch_monitor.drain_notifications()
    return r, sent


async def alert_rows():
    async with async_session_factory() as s:
        return (await s.execute(select(AlertEvent).order_by(AlertEvent.id))).scalars().all()


@pytest.mark.parametrize(
    "now,expect_call",
    [
        (at(WED, 8, 59, 59), False),
        (at(WED, 9, 0, 0), True),
        (at(WED, 15, 30, 30), True),  # 동시호가 단일가 반영 구간
        (at(WED, 15, 31, 10), False),
        (at(SAT, 11), False),
        (at(HOLIDAY, 11), False),
    ],
)
async def test_time_gate(now, expect_call):
    await add_item()
    fake = FakeKiwoom([[quote()]])
    r, _ = await tick(fake, now)
    assert bool(fake.calls) is expect_call and r["ran"] is expect_call
    assert fake.calls == ([["T00001"]] if expect_call else [])


async def test_no_items_no_call():
    fake = FakeKiwoom()
    r, _ = await tick(fake, at(WED, 10))
    assert fake.calls == [] and r["reason"] == "no_items"


async def test_cache_filled_with_change_5m_and_fetched_at():
    await add_item()
    fake = FakeKiwoom([[quote(price=10000.0)], [quote(price=10100.0)]])
    await tick(fake, at(WED, 10, 0, 0))
    await tick(fake, at(WED, 10, 2, 0))
    quotes, fetched = watch_monitor.get_cache()
    assert fetched == at(WED, 10, 2, 0)
    assert abs(quotes["T00001"]["change_5m"] - 1.0) < 1e-9
    assert quotes["T00001"]["price"] == 10100.0


async def test_alert_persisted_and_sent():
    await add_item(target_up=10500)
    fake = FakeKiwoom([[quote(price=10400.0)], [quote(price=10500.0)]])
    _, sent = await tick(fake, at(WED, 10, 0, 0))
    assert await alert_rows() == [] and sent.texts == []  # 첫 관측은 교차 아님
    r, sent = await tick(fake, at(WED, 10, 0, 10), sent)
    rows = await alert_rows()
    assert r["alerts"] == 1 and [a.kind for a in rows] == ["target_up"]
    assert rows[0].code == "T00001" and float(rows[0].price) == 10500.0 and rows[0].read is False
    assert "목표가" in rows[0].message and json.loads(rows[0].detail)["key"] == "target_up"
    assert sent.texts == [telegram_text(rows[0].kind, rows[0].message, source="모니터")]


async def test_restart_does_not_refire_once_per_day_alerts():
    await add_item()
    fake = FakeKiwoom([[quote(price=10300.0, flu=3.0)], [quote(price=10300.0, flu=3.0)],
                       [quote(price=10600.0, flu=6.0)]])
    await tick(fake, at(WED, 10, 0, 0))
    assert [a.kind for a in await alert_rows()] == ["surge"]
    watch_monitor.reset_memory()  # 프로세스 재시작
    _, sent = await tick(fake, at(WED, 10, 30, 0))  # 쿨다운(10분)도 지난 시각 — 플래그가 막아야 한다
    assert [a.kind for a in await alert_rows()] == ["surge"] and sent.texts == []
    watch_monitor.reset_memory()
    await tick(fake, at(WED, 10, 31, 0))  # 5% 단계는 아직 안 나갔으므로 나간다
    rows = await alert_rows()
    assert [json.loads(a.detail)["step"] for a in rows] == [3, 5]


async def test_kiwoom_error_is_swallowed():
    await add_item()
    fake = FakeKiwoom(error=RuntimeError("boom"))
    r, sent = await tick(fake, at(WED, 10))
    assert r == {"ran": False, "reason": "kiwoom_error", "alerts": 0}
    assert await alert_rows() == [] and watch_monitor.get_cache()[1] is None


async def _seed_ohlcv(code, days, high, low):
    async with async_session_factory() as s:
        for i in range(days):
            s.add(StockOhlcv(code=code, date=WED - dt.timedelta(days=i + 1), open=1, high=high, low=low, close=1))
        await s.commit()


async def test_52w_new_high_uses_ohlcv_excluding_today():
    await add_item()
    await _seed_ohlcv("T00001", 130, high=10000, low=9000)
    async with async_session_factory() as s:  # 오늘 행은 52주 계산에서 제외돼야 한다
        s.add(StockOhlcv(code="T00001", date=WED, open=1, high=99999, low=1, close=1))
        await s.commit()
    fake = FakeKiwoom([[quote(price=10100.0, high=10100.0, low=10000.0)]])
    await tick(fake, at(WED, 10))
    assert [a.kind for a in await alert_rows()] == ["new_high_52w"]


async def test_52w_skipped_when_fewer_than_120_days():
    await add_item()
    await _seed_ohlcv("T00001", 119, high=10000, low=9000)
    fake = FakeKiwoom([[quote(price=10100.0, high=10100.0, low=8000.0)]])
    await tick(fake, at(WED, 10))
    assert await alert_rows() == []


async def test_deleted_item_not_queried_and_missing_quote_ignored():
    await add_item("T00001", "테스트전자")
    await add_item("T00002", "테스트하이닉스")
    fake = FakeKiwoom([[quote("T00001")]])  # T00002 행이 응답에 없음
    r, _ = await tick(fake, at(WED, 10))
    assert r["ran"] and set(watch_monitor.get_cache()[0]) == {"T00001"}
