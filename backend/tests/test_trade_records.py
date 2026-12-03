"""Phase 5.149 — 매매 기록·성적 통합 집계. 순수 함수 + 라우터(DB 실제 행, 테스트 전용 행은 끝에 정리).
외부 소스·시계는 쓰지 않는다(읽기 전용 집계)."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.db import async_session_factory, engine
from app.models import AutoTradeLog, DirectPosition
from app.quant.trade_records import SMALL_SAMPLE_N, build_trade_records
from app.routers import trade_records as router_mod

UTC = dt.timezone.utc


def _log(id_, h, ev, price, qty=None, reason="", code="0167A0"):
    snap = json.dumps({"qty": qty}) if qty else None
    return {"id": id_, "ts": dt.datetime(2026, 1, 5, h, tzinfo=UTC).isoformat(), "event_type": ev,
            "price": price, "code": code, "signal_snapshot": snap, "reason": reason}


def _pos(id_, status="closed", avg=1000.0, ex=1100.0, qty=10, pnl=None, h=3):
    return {"id": id_, "code": "005930", "name": "삼성전자", "qty": qty, "avg_price": avg,
            "entry_at": dt.datetime(2026, 1, 6, h, tzinfo=UTC), "exit_at": dt.datetime(2026, 1, 6, h + 1, tzinfo=UTC),
            "exit_price": ex if status == "closed" else None, "exit_reason": "익절", "pnl": pnl, "status": status}


def test_classification_and_pnl_definition():
    rows = [
        _log(1, 1, "entry", 100.0, qty=5), _log(2, 2, "exit_trail", 110.0, qty=5),            # 자동 +50
        _log(3, 3, "manual_entry", 100.0, qty=2), _log(4, 4, "exit_stop_loss", 90.0, qty=2),  # 수동(엔진) -20
    ]
    r = build_trade_records(rows, [_pos(1)])
    st = r["stats"]
    assert (st["auto"]["n"], st["auto"]["cumulative_pnl_krw"]) == (1, 50)
    # 수동 = 엔진 manual 진입 + 직접매매 포지션: (-20) + (1100-1000)*10
    assert (st["manual"]["n"], st["manual"]["cumulative_pnl_krw"]) == (2, 980)
    assert st["all"]["n"] == 3 and st["all"]["wins"] == 2 and st["all"]["losses"] == 1
    assert st["manual"]["max_loss_krw"] == -20
    assert {t["channel"] for t in r["trades"]} == {"auto_engine", "direct"}
    assert r["trades"][0]["key"] == "direct-1"  # 최신 청산이 위
    assert next(t for t in r["trades"] if t["key"] == "auto-4")["exit_reason"] == "손절"


def test_scope_filters_trades_not_stats():
    rows = [_log(1, 1, "entry", 100.0, qty=1), _log(2, 2, "exit_trail", 101.0, qty=1)]
    r = build_trade_records(rows, [_pos(1)], scope="manual")
    assert [t["source"] for t in r["trades"]] == ["manual"] and r["total"] == 1
    assert r["stats"]["auto"]["n"] == 1  # 성적은 항상 전체 구분


def test_direct_excludes_open_failed_and_prefers_db_pnl():
    r = build_trade_records([], [_pos(1, status="open"), _pos(2, status="failed"), _pos(3, pnl=777)])
    assert r["stats"]["manual"]["n"] == 1 and r["stats"]["manual"]["cumulative_pnl_krw"] == 777


def test_old_log_qty_from_reason_and_unknown_qty_kept_out_of_pnl():
    old = "매수 주문 제출(지정가 100.0원, 3주), 진입"
    rows = [
        _log(1, 1, "entry", 100.0, reason=old), _log(2, 2, "exit_trail", 110.0),   # 3주 -> +30
        _log(3, 3, "entry", 100.0, reason="수량 없음"), _log(4, 4, "exit_trail", 90.0),  # 수량 미상
    ]
    st = build_trade_records(rows, [])["stats"]["auto"]
    assert st["n"] == 2 and st["cumulative_pnl_krw"] == 30 and st["pnl_unknown"] == 1


def test_small_sample_threshold():
    def n_trades(n):
        rows = []
        for i in range(n):
            rows += [_log(i * 2 + 1, 1, "entry", 100.0, qty=1), _log(i * 2 + 2, 2, "exit_trail", 101.0, qty=1)]
        return build_trade_records(rows, [])["stats"]["auto"]
    assert n_trades(SMALL_SAMPLE_N - 1)["small_sample"] is True
    assert n_trades(SMALL_SAMPLE_N)["small_sample"] is False


def test_empty_and_bad_scope():
    r = build_trade_records([], [])
    assert r["stats"]["all"]["n"] == 0 and r["stats"]["all"]["win_rate_pct"] is None and r["trades"] == []
    with pytest.raises(ValueError):
        build_trade_records([], [], scope="x")


def test_hold_minutes():
    rows = [_log(1, 1, "entry", 100.0, qty=1), _log(2, 3, "exit_trail", 101.0, qty=1)]
    assert build_trade_records(rows, [])["trades"][0]["hold_minutes"] == 120.0


# ---- 라우터: 실제 DB 행. 기존 운영형 데이터와 섞이지 않게 전후 차이(delta)로 검증하고 테스트 행은 정리한다. ----
@pytest.fixture
async def api():
    app = FastAPI()
    app.include_router(router_mod.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c
    await engine.dispose()


async def test_router_matches_performance_and_direct_rows(api):
    from app.routers import auto_trade as at
    base = (await api.get("/api/trade-records?scope=all&limit=1")).json()["stats"]
    ids = []
    async with async_session_factory() as s:
        for ev, price, qty, h in [("entry", 100, 4, 1), ("exit_trail", 110, 4, 2)]:
            row = AutoTradeLog(ts=dt.datetime(2099, 1, 1, h, tzinfo=UTC), event_type=ev, code="0167A0", price=price,
                               reason="t", signal_snapshot=json.dumps({"qty": qty}))
            s.add(row)
        s.add(DirectPosition(code="005930", name="t", qty=3, avg_price=1000, entry_at=dt.datetime(2099, 1, 2, tzinfo=UTC),
                             exit_at=dt.datetime(2099, 1, 2, 5, tzinfo=UTC), exit_price=900, exit_reason="손절", pnl=-300, status="closed"))
        await s.commit()
    try:
        r = (await api.get("/api/trade-records?scope=all&limit=5")).json()
        assert r["stats"]["auto"]["n"] == base["auto"]["n"] + 1
        assert r["stats"]["manual"]["n"] == base["manual"]["n"] + 1
        assert r["stats"]["auto"]["cumulative_pnl_krw"] == (base["auto"]["cumulative_pnl_krw"] or 0) + 40
        assert r["trades"][0]["key"].startswith("direct-") and r["trades"][0]["pnl_krw"] == -300
        assert (await api.get("/api/trade-records?scope=bad")).status_code == 422
        # 기존 성과 집계와 거래 수 일치
        async with async_session_factory() as s:
            perf = await at.get_auto_trade_performance(s)
        assert perf["by_source"]["auto"]["n"] == r["stats"]["auto"]["n"]
        async with async_session_factory() as s:
            n_direct = len((await s.execute(select(DirectPosition).where(DirectPosition.status == "closed"))).scalars().all())
        assert r["stats"]["manual"]["n"] == perf["by_source"]["manual"]["n"] + n_direct
    finally:
        async with async_session_factory() as s:
            await s.execute(delete(AutoTradeLog).where(AutoTradeLog.ts >= dt.datetime(2099, 1, 1, tzinfo=UTC)))
            await s.execute(delete(DirectPosition).where(DirectPosition.entry_at >= dt.datetime(2099, 1, 1, tzinfo=UTC)))
            await s.commit()
