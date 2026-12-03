"""모니터 2단계 순수 함수 테스트 (Phase 5.141) — 1분봉 알림(거래량·이평)·보유 수익률. DB·네트워크·실제 시계 없음."""

from __future__ import annotations

import datetime as dt

import pytest

from app.quant import watch_alerts as wa
from app.quant.watch_alerts import (
    KST,
    bar_status,
    completed_bars,
    evaluate_bars,
    evaluate_holding,
    rebuild_state_from_events,
)

D = dt.date(2026, 12, 2)
YD = "20261201"
TD = "20261202"


def t(h, m=0, s=0, day=D):
    return dt.datetime(day.year, day.month, day.day, h, m, s, tzinfo=KST)


def mk_bars(vols, closes=None, start=(9, 0), date=TD):
    """오름차순 1분봉(ka10080 파싱 결과와 같은 모양: date/time HHMM/close/volume)."""
    out = []
    h, m = start
    for i, v in enumerate(vols):
        mm = h * 60 + m + i
        # 기본 종가 100만원 — 거래대금 조건(봉 5억·중앙값 3배)을 거래량 급증 테스트가 자연스럽게 넘도록
        c = 1_000_000 if closes is None else closes[i]
        out.append({"date": date, "time": f"{mm // 60:02d}{mm % 60:02d}", "open": c, "high": c, "low": c,
                    "close": c, "volume": v})
    return out


def calm(n=20):
    """거래량이 약간 흔들리는(표준편차 > 0) 평온한 n개."""
    return [100 if i % 2 == 0 else 120 for i in range(n)]


def kinds(alerts):
    return [a["kind"] for a in alerts]


# 1분봉 알림(추세 전환·고가/저가)은 test_watch_trend.py. 여기엔 완성 봉 판별·화면 상태·보유 수익률.

def test_kind_labels_registered():
    for k in ("trend_up", "trend_down", "day_high", "day_low", "holding_profit", "holding_loss"):
        assert k in wa.KIND_LABELS
    for k in wa.RETIRED_KINDS:  # 폐지 종류도 과거 기록 표시용 라벨은 남는다
        assert k in wa.KIND_LABELS


def test_in_progress_bar_excluded():
    bars = mk_bars(calm(20) + [3000])  # 마지막 봉 09:20
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 20, 30))  # 09:20 봉은 아직 진행 중
    assert a == []
    assert [b["time"] for b in completed_bars(bars, t(9, 20, 30))][-1] == "0919"
    assert [b["time"] for b in completed_bars(bars, t(9, 21, 0))][-1] == "0920"



def test_stale_yesterday_bars_ignored():
    bars = mk_bars(calm(20) + [3000], date=YD)
    a, st = evaluate_bars(None, "테스트", bars, t(9, 30, 0))
    assert a == [] and st["trend"] is None and completed_bars(bars, t(9, 30, 0)) == []
    assert bar_status(bars, t(9, 30, 0)) is None



def test_bar_status_ratio():
    bars = mk_bars([100] * 20 + [300])
    s = bar_status(bars, t(9, 21, 5))
    assert s == {"bar_time": "09:20", "vol_ratio": 3.0, "zscore": None, "n_bars": 21}



# ---------------------------------------------------------------- 보유 수익률

def h(pnl, code="0167A0"):
    return {"code": code, "name": "보유주", "qty": 10, "avg_price": 10000.0, "cur_price": 10000.0 * (1 + (pnl or 0) / 100),
            "pnl_pct": pnl}


def run_hold(seq, st=None):
    out = []
    for now, pnl in seq:
        a, st = evaluate_holding(st, h(pnl), now)
        out.append(kinds(a))
    return out, st


def test_holding_up_exact_boundary_inclusive():
    out, _ = run_hold([(t(10), 2.99), (t(10, 0, 10), 3.00)])
    assert out == [[], ["holding_profit"]]


def test_holding_each_step_once_per_day():
    out, st = run_hold([(t(10), 3.0), (t(10, 1), 3.5), (t(10, 2), 5.0), (t(10, 3), 4.0), (t(10, 4), 5.1),
                        (t(10, 5), 10.0), (t(10, 6), 12.0)])
    assert out == [["holding_profit"], [], ["holding_profit"], [], [], ["holding_profit"], []]
    assert [x for x in (3, 5, 10) if st["fired"].get(f"hold_up_{x}")] == [3, 5, 10]


def test_holding_jump_to_5_consumes_3():
    out, st = run_hold([(t(10), 5.2), (t(10, 30), 3.5)])
    assert out == [["holding_profit"], []]
    assert st["fired"]["hold_up_3"] and st["fired"]["hold_up_5"]


def test_holding_down_steps_and_boundary():
    out, _ = run_hold([(t(10), -2.99), (t(10, 1), -3.00), (t(10, 2), -4.9), (t(10, 3), -5.0), (t(10, 4), -9.0)])
    assert out == [[], ["holding_loss"], [], ["holding_loss"], []]
    # -10%는 손실 단계에 10이 없으므로 -5 이후 추가 알림이 없다
    assert wa.HOLD_DOWN_STEPS == (3.0, 5.0) and wa.HOLD_UP_STEPS == (3.0, 5.0, 10.0)


def test_holding_day_rollover_refires():
    out, st = run_hold([(t(10), 3.2)])
    d2 = D + dt.timedelta(days=1)
    a, st = evaluate_holding(st, h(3.2), t(10, day=d2))
    assert kinds(a) == ["holding_profit"] and st["day"] == d2.isoformat()


def test_holding_none_pnl_skipped():
    a, st = evaluate_holding(None, h(None), t(10))
    assert a == []


def test_holding_restart_rebuild_no_refire():
    a, st = evaluate_holding(None, h(5.5), t(10))
    assert kinds(a) == ["holding_profit"]
    events = [{"ts": t(10), "detail": x["detail"]} for x in a]
    st2 = rebuild_state_from_events(events, D.isoformat())
    a2, _ = evaluate_holding(st2, h(5.6), t(10, 30))
    assert a2 == []  # 하루 1회 플래그가 복원됨
    # 다음날은 다시 발생
    a3, _ = evaluate_holding(st2, h(5.6), t(10, day=D + dt.timedelta(days=1)))
    assert kinds(a3) == ["holding_profit"]


def test_holding_message_and_detail():
    a, _ = evaluate_holding(None, h(-3.4), t(10))
    m = a[0]["message"]
    assert "보유주" in m and "-3.40%" in m and "−3%" in m
    assert a[0]["detail"]["step"] == 3 and a[0]["detail"]["flag"] == "hold_down_3"


def test_holdings_loop_registered_in_freshness():
    from app.freshness import LIVE_LOOPS, judge_live

    loop = next(l for l in LIVE_LOOPS if l.key == "watch_holdings")
    assert loop.interval_sec == 60 and loop.max_age_sec >= 3 * 60 - 10
    assert judge_live(loop, t(10, 5), t(10, 3)) == "ok"
    assert judge_live(loop, t(10, 5), t(10, 0)) == "stale"
    assert judge_live(loop, t(8, 0), None) == "idle"
