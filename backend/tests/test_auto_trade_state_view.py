"""Phase 5.121 — 매매 탭 조회 전용 노출(mode / entry_reason / exit_levels / last_eval).

안전: `AutoTradeState` id=1은 실거래 행이라 이 파일은 DB를 전혀 쓰지 않는다. 순수 함수는
메모리 객체로, `run_auto_trade`는 `_get_state`만 메모리 행으로 바꿔 실제 판정 코드를
그대로 돌린다(주문 클라이언트는 호출되면 실패하게 막고, 진입 조건 미충족 경로만 탄다).
가짜로 바꾸는 건 외부 소스(키움 분봉·리스크 경보)뿐이다.
"""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from app.collectors import auto_trader
from app.market_hours import KST
from app.quant import auto_trade_rules as rules
from app.routers import auto_trade as router


# ---------------- derive_mode ----------------


@pytest.mark.parametrize(
    "enabled,status,source,expected",
    [
        (False, "idle", None, "stopped"),
        (True, "idle", None, "watching"),
        (True, "holding", "auto", "auto_holding"),
        (True, "trailing", "auto", "auto_holding"),
        (True, "holding", "manual", "manual_holding"),
        (False, "holding", "auto", "auto_holding"),  # 보유 중이면 킬스위치와 무관하게 보유 모드
    ],
)
def test_derive_mode(enabled, status, source, expected):
    assert router.derive_mode(enabled, status, source) == expected


# ---------------- entry_reason ----------------


def test_entry_reason_none_without_row():
    assert router.build_entry_reason(None) is None


def test_entry_reason_parses_signal_snapshot():
    ts = dt.datetime(2026, 11, 26, 1, 15, tzinfo=dt.timezone.utc)
    snap = {"golden_cross_recent": True, "volume_spike_recent": True, "current_price": 16100}
    row = SimpleNamespace(ts=ts, event_type="entry", reason="골든크로스+급증", signal_snapshot=json.dumps(snap))
    out = router.build_entry_reason(row)
    assert out["event_type"] == "entry"
    assert out["reason"] == "골든크로스+급증"
    assert out["signal"] == snap
    assert out["ts"] == ts.isoformat()


def test_entry_reason_broken_snapshot_is_null():
    row = SimpleNamespace(ts=None, event_type="manual_entry", reason="수동", signal_snapshot="{깨짐")
    out = router.build_entry_reason(row)
    assert out["signal"] is None and out["ts"] is None


# ---------------- exit_levels ----------------


def test_exit_levels_auto_uses_engine_constants():
    levels = {x["key"]: x for x in router.build_exit_levels(16000.0, None, "auto", None)}
    assert levels["stop_loss"]["price"] == int((16000 * (1 - abs(rules.STOP_LOSS_PCT) / 100) + 1e-6) // 1)
    assert levels["stop_loss"]["pct"] == pytest.approx(-1.5, abs=0.01)
    assert levels["stop_loss_risk_alert"]["price"] > levels["stop_loss"]["price"]
    assert levels["trail_activate"]["price"] > 16000
    assert levels["trail_activate"]["pct"] == pytest.approx(rules.TRAIL_ACTIVATE_PCT, abs=0.01)


def test_exit_levels_manual_uses_user_rules():
    manual = [{"kind": "stop_loss_pct", "value": 2.0}, {"kind": "target_price", "value": 17000}]
    out = router.build_exit_levels(16000.0, None, "manual", manual)
    assert [x["price"] for x in out] == [15680, 17000]
    assert not any(x["key"] in ("stop_loss", "trail_activate") for x in out)


def test_exit_levels_empty_without_entry():
    assert router.build_exit_levels(None, None, "auto", None) == []


def test_engine_constants_expose_entry_block_windows():
    c = router._engine_rule_constants()
    assert c["entry_block_windows"] == [["00:00", "09:10"], ["15:10", "23:59"]]  # Phase 5.136: 정규장 밖 전부 금지


def test_engine_rule_summary_describes_trend_entry():
    """Phase 5.153 — 엔진 규칙 문구가 상수 기반 새 진입 조건(상승 전환+VWAP 위, 하루 2회)을 말한다."""
    view = router.engine_rule_rows()
    assert view["summary"] == "진입 09:10~15:10 상승 전환+VWAP 위(하루 2회) · 손절 −1.5% · +1% 후 고점 −0.5% 반납 청산"
    entry = next(r for r in view["rows"] if r["key"] == "entry")["value"]
    assert "상승 전환" in entry and "VWAP" in entry and "2회" in entry and "골든크로스" not in entry


# ---------------- last_eval ----------------

AT = dt.datetime(2026, 11, 26, 10, 31, 5, tzinfo=KST)


def test_build_last_eval_none_when_disabled():
    assert auto_trader.build_last_eval({"enabled": False, "action": "none"}, AT) is None


def test_build_last_eval_block_reasons():
    base = {"enabled": True, "status": "idle", "trend_up_recent": True, "above_vwap": True, "vwap_gap_pct": 0.4,
            "entries_today": 1, "current_price": 16100}
    blocked = auto_trader.build_last_eval({**base, "action": "entry_blocked_time"}, AT)
    assert blocked["block_reason"] == "entry_blocked_time"
    assert blocked["at"].startswith("2026-11-26T10:31:05")
    quiet = auto_trader.build_last_eval({**base, "action": "none"}, AT)
    assert quiet["block_reason"] is None and quiet["trend_up_recent"] is True
    assert quiet["above_vwap"] is True and quiet["vwap_gap_pct"] == 0.4
    assert quiet["entries_today"] == 1 and quiet["max_entries_per_day"] == rules.MAX_AUTO_ENTRIES_PER_DAY
    limited = auto_trader.build_last_eval({**base, "action": "entry_blocked_limit"}, AT)
    assert limited["block_reason"] == "entry_blocked_limit"


def test_record_last_eval_keeps_previous_when_disabled(monkeypatch):
    monkeypatch.setattr(auto_trader, "LAST_EVAL", {"at": "x"})
    auto_trader.record_last_eval({"enabled": False, "action": "none"})
    assert auto_trader.LAST_EVAL == {"at": "x"}
    auto_trader.record_last_eval({"enabled": True, "action": "none", "status": "idle"}, AT)
    assert auto_trader.LAST_EVAL["status"] == "idle"


async def test_run_auto_trade_idle_result_carries_signal_flags(monkeypatch):
    """진입 조건 미충족(idle) 경로가 trend_up_recent/above_vwap/entries_today/current_price를 돌려준다.
    상태 행은 메모리(실거래 싱글턴 보호), 주문 클라이언트는 호출 시 실패. 오늘 자동 진입 건수는 실제 DB 조회."""
    state = SimpleNamespace(enabled=True, status="idle", code=auto_trader.TARGET_CODE, pending_sell_at=None)
    today = dt.datetime.now(KST).strftime("%Y%m%d")
    bars = [
        {"date": today, "time": f"09{m:02d}00", "open": 16000, "high": 16000, "low": 16000, "close": 16000, "volume": 1000}
        for m in range(10, 50)
    ]

    async def fake_state(session):
        return state

    async def fake_intraday(code, interval):
        return {"bars": bars}

    async def no_risk(session):
        return False

    def forbidden(*a, **k):
        raise AssertionError("주문 클라이언트가 호출되면 안 된다")

    monkeypatch.setattr(auto_trader, "_get_state", fake_state)
    monkeypatch.setattr(auto_trader, "_warm_stock_intraday", fake_intraday)
    monkeypatch.setattr(auto_trader, "_get_risk_alert_active", no_risk)
    monkeypatch.setattr(auto_trader, "KiwoomClient", forbidden)

    from app.db import async_session_factory

    async with async_session_factory() as session:
        result = await auto_trader.run_auto_trade(session, now_kst=dt.time(10, 0), today_str=today)
    assert result["action"] == "none"
    assert result["trend_up_recent"] is False
    assert result["above_vwap"] is False
    assert result["entries_today"] == 0
    assert result["current_price"] == 16000
    assert result["status"] == "idle"


# ---------------- engine_rule_rows (규칙 문구는 상수에서 만든다) ----------------


def test_engine_rule_rows_follow_constants(monkeypatch):
    base = router.engine_rule_rows()
    assert "손절 −1.5%" in base["summary"] and "09:10~15:10" in base["summary"]
    assert {r["key"] for r in base["rows"]} == {"entry", "entry_time", "stop", "trail", "overnight", "risk", "flow"}
    # 상수를 바꾸면 문구가 따라 바뀐다(하드코딩 문구 금지).
    monkeypatch.setattr(rules, "STOP_LOSS_PCT", -2.5)
    monkeypatch.setattr(rules, "STOP_LOSS_PCT_RISK_ALERT", -1.0)
    monkeypatch.setattr(rules, "TRAIL_GIVEBACK_PCT", 0.7)
    monkeypatch.setattr(rules, "ENTRY_BLOCK_OPEN_END", dt.time(9, 20))
    monkeypatch.setattr(rules, "EOD_FORCED_EXIT_START", dt.time(15, 5))
    changed = router.engine_rule_rows()
    by = {r["key"]: r["value"] for r in changed["rows"]}
    assert "−2.5%" in by["stop"] and "−1%" in by["risk"] and "−0.7%" in by["trail"]
    assert "09:20~15:10" in by["entry_time"] and "15:05" in by["overnight"]
    assert "손절 −2.5%" in changed["summary"]


def test_engine_rule_constants_expose_rows():
    c = router._engine_rule_constants()
    assert c["rule_rows"] and c["rule_summary"] and c["stop_loss_pct"] == 1.5
