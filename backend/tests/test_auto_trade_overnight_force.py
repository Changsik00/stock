"""Phase 5.147 — 자동매매(0167A0) '오늘 무조건 오버나잇' 옵션(15:10 EOD 강제청산만 그날 한정 생략).

가짜로 바꾸는 건 키움(외부)·시계(now_kst 주입 / 라우터 `_now_kst`)·시장 조회뿐이고, 엔진·DB 행·로그는 실제 값으로 검증한다.
킬스위치(`enabled`)는 어떤 테스트도 켜지/끄지 않는다(엔진 테스트는 `_set_state(enabled=True)`를 임시 DB에서만 쓴다).
영향 시간대: 장중 10:00·14:00(옵션 무관), EOD 15:10~15:30(옵션 적용), 15:30 이후(설정 불가)."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.collectors import auto_trader
from app.db import async_session_factory
from app.models import AutoTradeLog, AutoTradeState
from app.routers import auto_trade as router_mod

# 기존 EOD 테스트의 픽스처·헬퍼 재사용(autouse 픽스처도 가져와 이 파일에 적용된다)
from tests.test_auto_trader_collector import (  # noqa: F401
    STATE_ID,
    _FakeKiwoomClient,
    _get_state,
    _log_rows,
    _patch_kiwoom_client,
    _patch_regime,
    _patch_risk_alert,
    _patch_signals,
    _patch_risk_and_regime_default,
    _reset_log_dedup_memory,
    _set_state,
    _snapshot_and_restore_state,
)

TODAY = dt.datetime.now(auto_trader.KST).date()


@pytest.fixture(autouse=True)
async def _clear_force_column(_snapshot_and_restore_state):
    # 스냅샷 픽스처에 의존시켜 정리 순서를 고정한다(엔진 dispose는 그쪽 teardown이 마지막에 수행).
    yield
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        if row is not None:
            row.overnight_force_date = None
            await s.commit()


async def _set_force(d: dt.date | None) -> None:
    async with async_session_factory() as s:
        row = await s.get(AutoTradeState, STATE_ID)
        row.overnight_force_date = d
        await s.commit()


async def _run(t: dt.time) -> dict:
    async with async_session_factory() as s:
        return await auto_trader.run_auto_trade(s, now_kst=t)


async def _holding_losing(monkeypatch, status="holding", price=16050.0):
    """평가손익<0(손절 -1.5%에는 안 걸림) -> 옵션이 없으면 15:12에 EOD 강제청산되는 포지션."""
    await _set_state(enabled=True, status=status, entry_price=16100.0, entry_qty=1,
                     peak_price=16100.0 if status == "trailing" else None)
    _patch_signals(monkeypatch, ma_state="none", is_spike=False, bars_close=price)
    return _patch_kiwoom_client(monkeypatch)


def test_force_overnight_active_pure():
    f = auto_trader.force_overnight_active
    now = dt.datetime(2026, 12, 3, 15, 12, tzinfo=auto_trader.KST)
    assert f(dt.date(2026, 12, 3), now) is True
    assert f(dt.date(2026, 12, 2), now) is False
    assert f(dt.date(2026, 12, 4), now) is False
    assert f(None, now) is False


async def test_force_skips_eod_exit_and_logs(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch)
    await _set_force(TODAY)
    r = await _run(dt.time(15, 12))
    assert r["action"] != "exit_eod_forced"
    assert fake_cls.instances == [] or all(not i.sell_calls for i in fake_cls.instances)
    st = await _get_state()
    assert st.status == "holding" and st.entry_qty == 1 and st.pending_sell_at is None
    logs = await _log_rows()
    held = [l for l in logs if l.event_type == "eod_hold_forced"]
    assert len(held) == 1
    assert "무조건 오버나잇" in held[0].reason and "원래 판정" in held[0].reason
    assert not [l for l in logs if l.event_type.startswith("exit_")]


async def test_force_skips_eod_exit_when_trailing_too(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch, status="trailing", price=16050.0)
    await _set_force(TODAY)
    await _run(dt.time(15, 15))
    assert all(not i.sell_calls for i in fake_cls.instances)
    assert (await _get_state()).status == "trailing"


async def test_force_log_once_per_day_across_polls(monkeypatch):
    await _holding_losing(monkeypatch)
    await _set_force(TODAY)
    for t in (dt.time(15, 10), dt.time(15, 11), dt.time(15, 19), dt.time(15, 25), dt.time(15, 30)):
        await _run(t)
    auto_trader._last_log_by_code.clear()  # in-process 5분 억제에 기대지 않고 DB 기준 하루 1회를 검증
    await _run(dt.time(15, 29))
    held = [l for l in await _log_rows() if l.event_type == "eod_hold_forced"]
    assert len(held) == 1


async def test_force_no_auction_pending_sell(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch)
    await _set_force(TODAY)
    await _run(dt.time(15, 22))  # 동시호가 구간(15:20~15:30)
    st = await _get_state()
    assert st.pending_sell_at is None and st.pending_sell_order_no is None
    assert all(not i.sell_calls for i in fake_cls.instances)
    assert not [l for l in await _log_rows() if l.event_type == "sell_pending_auction"]


async def test_force_yesterday_exits_normally_and_clears(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch)
    await _set_force(TODAY - dt.timedelta(days=1))
    r = await _run(dt.time(15, 12))
    assert r["action"] == "exit_eod_forced"
    assert fake_cls.instances[-1].sell_calls
    assert (await _get_state()).overnight_force_date is None
    logs = await _log_rows()
    assert any(l.event_type == "settings_change" and "자동 해제" in l.reason for l in logs)
    assert not [l for l in logs if l.event_type == "eod_hold_forced"]


async def test_force_yesterday_cleared_on_first_eval_even_midday(monkeypatch):
    await _holding_losing(monkeypatch, price=16100.0)
    await _set_force(TODAY - dt.timedelta(days=1))
    await _run(dt.time(10, 0))
    assert (await _get_state()).overnight_force_date is None
    assert len([l for l in await _log_rows() if l.event_type == "settings_change"]) == 1
    await _run(dt.time(10, 1))  # 두 번째 폴링은 추가 로그 없음
    assert len([l for l in await _log_rows() if l.event_type == "settings_change"]) == 1


async def test_force_does_not_block_stop_loss_at_1400(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch, price=16100.0 * 0.98)  # -2% -> 손절
    await _set_force(TODAY)
    r = await _run(dt.time(14, 0))
    assert r["action"] == "stop_loss"
    assert fake_cls.instances[-1].sell_calls
    assert (await _get_state()).status == "idle"


async def test_force_does_not_block_realtime_stop_watcher(monkeypatch):
    fake_cls = await _holding_losing(monkeypatch)
    # 30초 감시는 실시간 매수1호가로 판정한다 — 손절선(-1.5%) 아래 호가를 가짜 키움에 심는다.
    orig_init = _FakeKiwoomClient.__init__

    def _init(self, *a, **k):
        orig_init(self, *a, **k)
        self.quote_data["buy_fpr_bid"] = "-15700"

    monkeypatch.setattr(_FakeKiwoomClient, "__init__", _init)
    await _set_force(TODAY)
    async with async_session_factory() as s:
        await auto_trader.watch_stop_loss(s, now_kst=dt.time(15, 12))
    assert fake_cls.instances and fake_cls.instances[-1].sell_calls


# ---------------- 엔드포인트 ----------------


def _http():
    app = FastAPI()
    app.include_router(router_mod.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _clock(monkeypatch, y, m, d, hh, mm):
    monkeypatch.setattr(router_mod, "_now_kst", lambda: dt.datetime(y, m, d, hh, mm, tzinfo=auto_trader.KST))


async def _ensure_row():
    await _set_state(enabled=False, status="idle")


async def test_endpoint_on_off_trading_day_morning(monkeypatch):
    await _ensure_row()
    _clock(monkeypatch, 2026, 12, 3, 10, 0)  # 목요일
    async with _http() as c:
        r = await c.put("/api/auto-trade/overnight-force", json={"enabled": True})
        assert r.status_code == 200, r.text
        assert r.json()["overnight_force"] == {"active": True, "date": "2026-12-03"}
        s = (await c.get("/api/auto-trade/state")).json()
        assert s["overnight_force"]["date"] == "2026-12-03"
        r = await c.put("/api/auto-trade/overnight-force", json={"enabled": False})
        assert r.status_code == 200
        assert r.json()["overnight_force"] == {"active": False, "date": None}
    st = await _get_state()
    assert st.overnight_force_date is None and st.enabled is False and st.status == "idle"
    msgs = [l.reason for l in await _log_rows() if l.event_type == "settings_change"]
    assert any("켬(2026-12-03)" in m for m in msgs) and any("끔" in m for m in msgs)


async def test_endpoint_does_not_touch_position_while_holding(monkeypatch):
    await _set_state(enabled=False, status="trailing", entry_price=16100.0, entry_qty=3, peak_price=16300.0)
    _clock(monkeypatch, 2026, 12, 3, 11, 0)
    async with _http() as c:
        assert (await c.put("/api/auto-trade/overnight-force", json={"enabled": True})).status_code == 200
    st = await _get_state()
    assert (st.enabled, st.status, st.entry_qty, float(st.entry_price), float(st.peak_price)) == (False, "trailing", 3, 16100.0, 16300.0)


@pytest.mark.parametrize("args", [(2026, 12, 3, 15, 30), (2026, 12, 3, 16, 0), (2026, 12, 5, 10, 0), (2026, 12, 6, 10, 0)])
async def test_endpoint_409_after_close_or_non_trading_day(monkeypatch, args):
    await _ensure_row()
    _clock(monkeypatch, *args)
    async with _http() as c:
        r = await c.put("/api/auto-trade/overnight-force", json={"enabled": True})
    assert r.status_code == 409 and r.json()["detail"]
    st = await _get_state()
    assert st.overnight_force_date is None and st.enabled is False


async def test_endpoint_off_allowed_after_close(monkeypatch):
    await _ensure_row()
    await _set_force(dt.date(2026, 12, 3))
    _clock(monkeypatch, 2026, 12, 3, 16, 0)
    async with _http() as c:
        r = await c.put("/api/auto-trade/overnight-force", json={"enabled": False})
    assert r.status_code == 200
    assert (await _get_state()).overnight_force_date is None


async def test_state_inactive_when_stale_date(monkeypatch):
    await _ensure_row()
    await _set_force(dt.date(2026, 12, 2))
    _clock(monkeypatch, 2026, 12, 3, 10, 0)
    async with _http() as c:
        s = (await c.get("/api/auto-trade/state")).json()
    assert s["overnight_force"] == {"active": False, "date": None}
