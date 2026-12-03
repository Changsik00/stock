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


# ---------------------------------------------------------------- 거래대금 반영(2026-12-03 사용자 지적 재현)


def test_low_value_spike_is_ignored():
    """사용자 지적: '소액으로 움직이는데 감지돼 불필요한 알림'. z≥3이라도 봉 거래대금이 5억 미만이면 알리지 않는다
    (12-03 알테오젠 1분봉 중앙값 1억 — 2~4억짜리 급증이 반복 알림)."""
    bars = mk_bars(calm(20) + [3000], closes=[10_000] * 21)  # 마지막 봉 3000주 x 1만원 = 3천만원
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert a == []


def test_spike_needs_3x_day_median_value():
    """봉 거래대금이 5억 이상이어도 오늘 1분봉 거래대금 중앙값의 3배 미만이면(평소 거래가 큰 종목의 잔잔한 급증) 알리지 않는다."""
    vols = [1000 if i % 2 == 0 else 1300 for i in range(20)] + [2900]  # z는 크지만 중앙값의 약 2.5배
    bars = mk_bars(vols, closes=[1_000_000] * 21)  # 봉당 10~13억, 마지막 29억
    from app.quant.signals import volume_spike

    assert volume_spike(bars, threshold=3.0)["is_spike"]
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert a == []


def test_ma_cross_without_volume_is_ignored():
    """거래량이 평소 이하인 봉에서 생긴 5/20 교차(12-03 실측 대부분 0.2~1.0배)는 알리지 않는다."""
    closes = [1_000_000] * 20 + [1_010_000]
    bars = mk_bars([1000] * 20 + [900], closes=closes)
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert a == []


def test_ma_cross_confirmed_by_volume_within_3_bars_alerts_once():
    """교차 후 3봉 안에 거래량 1.5배 이상·봉 거래대금 5억 이상·종가가 20MA에서 0.2% 이상 벌어지면 1회 알림."""
    vols = [1000] * 20 + [900, 1000, 2000, 2500]
    closes = [1_000_000] * 20 + [1_010_000, 1_012_000, 1_015_000, 1_016_000]
    bars = mk_bars(vols, closes=closes)  # 09:20 교차(거래량 0.9배) -> 09:22 봉 2배·20억·+1.4%
    _, st = evaluate_bars(None, "테스트", bars[:21], t(9, 21, 5))
    a, st = evaluate_bars(st, "테스트", bars[:23], t(9, 23, 5))
    assert kinds(a) == ["ma_golden"] and "거래량" in a[0]["message"]
    a, _ = evaluate_bars(st, "테스트", bars, t(9, 24, 5))  # 같은 교차는 다시 알리지 않는다
    assert a == []


# ---------------------------------------------------------------- 거래량 급증

def test_volume_spike_fires_once_per_bar():
    bars = mk_bars(calm(20) + [3000])  # 09:00~09:20, 21봉, 마지막 봉만 급증
    a, st = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert kinds(a) == ["volume_spike"]
    assert "배" in a[0]["message"] and "09:20" in a[0]["message"] and "z" in a[0]["message"]
    assert a[0]["detail"]["bar_time"] == "09:20"
    # 같은 봉을 다시 판정해도(60초 캐시로 같은 데이터) 알리지 않는다
    a2, st = evaluate_bars(st, "테스트", bars, t(9, 21, 40))
    assert a2 == [] and st["bar_last"] == "0920"


def test_same_bar_not_refired_even_after_cooldown():
    bars = mk_bars(calm(20) + [3000])
    _, st = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    a, _ = evaluate_bars(st, "테스트", bars, t(9, 40, 0))  # 쿨다운 10분이 지난 뒤에도 같은 봉이면 새 봉이 아니다
    assert a == []


def test_volume_spike_cooldown_per_kind():
    bars = mk_bars(calm(20) + [3000])
    a, st = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert kinds(a) == ["volume_spike"]
    # 09:21 봉(평범) -> 09:22 봉(또 급증) : 첫 알림 09:21:05 + 10분 안이면 쿨다운
    bars2 = bars + mk_bars([110, 3000], start=(9, 21))
    a, st = evaluate_bars(st, "테스트", bars2, t(9, 23, 5))
    assert a == []
    # 쿨다운 만료 후 새 급증 봉(09:31)은 발생 — 직전 20봉에 앞선 급증(3000)이 섞여 표준편차가 크므로
    # z≥3(MONITOR_SPIKE_Z)을 넘도록 더 큰 거래량을 쓴다
    bars3 = bars2 + mk_bars(calm(8) + [30000], start=(9, 23))
    a, st = evaluate_bars(st, "테스트", bars3, t(9, 32, 5))
    assert kinds(a) == ["volume_spike"]


def test_cooldown_boundary_9_59_vs_10_00():
    base = mk_bars(calm(20) + [3000])
    _, st = evaluate_bars(None, "테스트", base, t(9, 21, 0))
    nxt = base + mk_bars(calm(9) + [3000], start=(9, 21))  # 09:30 봉이 급증
    a, _ = evaluate_bars(st, "테스트", nxt, t(9, 30, 59))  # 09:21:00 + 9분59초
    assert a == []
    a, _ = evaluate_bars(st, "테스트", nxt, t(9, 31, 0))  # 정확히 10분 후
    assert kinds(a) == ["volume_spike"]


def test_fewer_than_21_bars_nothing():
    bars = mk_bars(calm(19) + [3000])  # 09:00~09:19, 20봉
    a, st = evaluate_bars(None, "테스트", bars, t(9, 20, 5))
    assert a == [] and st["bar_last"] is None
    bars21 = mk_bars(calm(20) + [3000])
    a, _ = evaluate_bars(None, "테스트", bars21, t(9, 21, 5))
    assert kinds(a) == ["volume_spike"]  # 21봉이 되는 순간부터 판정


def test_in_progress_bar_excluded():
    bars = mk_bars(calm(20) + [3000])  # 마지막 봉 09:20
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 20, 30))  # 09:20 봉은 아직 진행 중
    assert a == []
    assert [b["time"] for b in completed_bars(bars, t(9, 20, 30))][-1] == "0919"
    assert [b["time"] for b in completed_bars(bars, t(9, 21, 0))][-1] == "0920"


def test_cached_data_in_progress_bar_not_treated_as_complete():
    """60초 캐시로 09:20:30에 받은 데이터의 09:20 봉은 부분 거래량이다. 09:21:10에 다시 평가해도 완성으로 치지 않는다."""
    bars = mk_bars(calm(20) + [3000])
    a, st = evaluate_bars(None, "테스트", bars, t(9, 21, 10), as_of=t(9, 20, 30))
    assert a == [] and st["bar_last"] is None  # bar_last를 잠그지 않아 확정 데이터로 나중에 판정된다
    a, _ = evaluate_bars(st, "테스트", bars, t(9, 21, 40), as_of=t(9, 21, 5))
    assert kinds(a) == ["volume_spike"]


def test_stale_yesterday_bars_ignored():
    bars = mk_bars(calm(20) + [3000], date=YD)
    a, st = evaluate_bars(None, "테스트", bars, t(9, 30, 0))
    assert a == [] and completed_bars(bars, t(9, 30, 0)) == []
    assert bar_status(bars, t(9, 30, 0)) is None


def test_day_rollover_resets_bar_last():
    bars = mk_bars(calm(20) + [3000])
    _, st = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    d2 = D + dt.timedelta(days=1)
    bars2 = mk_bars(calm(20) + [3000], date="20261203")
    a, st2 = evaluate_bars(st, "테스트", bars2, t(9, 21, 5, day=d2))
    assert kinds(a) == ["volume_spike"] and st2["day"] == d2.isoformat()


def test_catch_up_evaluates_missed_bars_oldest_first_max_3():
    base = mk_bars(calm(20) + [110])  # 09:00~09:20 평범
    _, st = evaluate_bars(None, "테스트", base, t(9, 21, 5))
    # 이후 09:21 평범, 09:22 급증을 한 번에 받음(폴링 지연) -> 09:22 봉 판정에 잡혀야 한다
    more = base + mk_bars([105, 4000], start=(9, 21))
    a, st = evaluate_bars(st, "테스트", more, t(9, 23, 5))
    assert kinds(a) == ["volume_spike"] and a[0]["detail"]["bar_time"] == "09:22"
    assert st["bar_last"] == "0922"


def test_volume_spike_uses_monitor_threshold_z3():
    """모니터 알림은 자동매매(z≥2.0)보다 높은 z≥3.0(PLAN 5.141 표)으로 판정한다 — 12-03 실측 z≥2는 10분 쿨다운 뒤에도
    종목당 하루 약 14건(20종목 약 280건)이라 소음이 크다. 계산 함수는 같은 signals.volume_spike를 쓴다.
    (거래대금 조건이 항상 충족되도록 종가를 크게 둔다.)"""
    from app.quant.signals import volume_spike
    from app.quant.watch_alerts import MONITOR_SPIKE_Z

    assert MONITOR_SPIKE_Z == 3.0
    found_mid = False
    for last in range(110, 400, 5):
        bars = mk_bars(calm(20) + [last], closes=[100_000_000] * 21)  # 봉당 100억+, 마지막 봉 110억~400억
        z = volume_spike(bars)["zscore"]
        a, _ = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
        med_ok = last >= 3 * 120  # 21봉 거래량 중앙값(120주) x 3 — 종가가 같아 거래대금 비율과 같다
        assert (kinds(a) == ["volume_spike"]) is (volume_spike(bars, threshold=3.0)["is_spike"] and med_ok)
        if z is not None and 2.0 <= z < 3.0:
            found_mid = True
            assert a == []  # 자동매매 기준으로는 급증이지만 모니터 알림은 아님
    assert found_mid


# ---------------------------------------------------------------- 이평 교차

def flat_then(last):
    """평평한 20봉 뒤 교차 봉. 교차 봉 거래량 2배(확인 조건 충족: 1.5배·5억·20MA 이격 0.2%↑). last는 100 기준 상대값."""
    return mk_bars([1000] * 20 + [2000], closes=[1_000_000] * 20 + [last * 10_000])


def test_golden_cross_once_and_dead_cross():
    a, st = evaluate_bars(None, "테스트", flat_then(110), t(9, 21, 5))
    assert kinds(a) == ["ma_golden"] and "골든크로스" in a[0]["message"]
    a, _ = evaluate_bars(st, "테스트", flat_then(110), t(9, 21, 40))
    assert a == []
    a, _ = evaluate_bars(None, "테스트", flat_then(90), t(9, 21, 5))
    assert kinds(a) == ["ma_dead"] and "데드크로스" in a[0]["message"]


def test_no_cross_when_flat_or_below_21_bars():
    a, _ = evaluate_bars(None, "테스트", flat_then(100), t(9, 21, 5))
    assert a == []
    bars = mk_bars([1000] * 19 + [2000], closes=[1_000_000] * 19 + [1_100_000])
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 20, 5))
    assert a == []


def test_golden_and_dead_have_separate_cooldown_keys():
    a, st = evaluate_bars(None, "테스트", flat_then(110), t(9, 21, 5))
    assert kinds(a) == ["ma_golden"]
    # 곧바로 다음 봉에서 급락해 데드크로스: 키가 달라 쿨다운에 막히지 않는다
    closes = [1_000_000] * 20 + [1_100_000, 600_000]
    bars = mk_bars([1000] * 20 + [2000, 2500], closes=closes)
    a, _ = evaluate_bars(st, "테스트", bars, t(9, 22, 5))
    assert kinds(a) == ["ma_dead"]


def test_kind_labels_registered():
    for k in ("volume_spike", "ma_golden", "ma_dead", "holding_profit", "holding_loss"):
        assert k in wa.KIND_LABELS


def test_evaluate_keeps_bar_last_in_state():
    """1단계 evaluate가 상태를 새로 만들며 bar_last를 지우지 않는다(두 판정이 같은 상태 dict를 공유)."""
    from app.quant.watch_alerts import evaluate

    _, st = evaluate_bars(None, "테스트", flat_then(110), t(9, 21, 5))
    q = {"code": "T1", "name": "x", "price": 10000.0, "flu_rt": 0.0, "base_price": 10000.0, "high": 10000.0,
         "low": 10000.0, "upl": 13000.0, "lst": 7000.0}
    _, st2 = evaluate(st, q, {"name": "x", "target_up": None, "target_down": None}, None, None, t(9, 21, 10))
    assert st2["bar_last"] == "0920"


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


def test_restart_does_not_realert_same_cross():
    """재시작 후 상태를 알림 기록으로 복원하면, 이미 알린 교차는 쿨다운이 지나도 다시 알리지 않는다."""
    bars = flat_then(110)
    a, _ = evaluate_bars(None, "테스트", bars, t(9, 21, 5))
    assert kinds(a) == ["ma_golden"]
    ev = [{"ts": t(9, 21, 5), "detail": a[0]["detail"] | {"key": a[0]["key"]}}]
    st = rebuild_state_from_events(ev, D.isoformat())
    more = bars + mk_bars([2100], closes=[1_101_000], start=(9, 21))  # 교차 후 2봉째, 확인 조건 다시 충족
    a, _ = evaluate_bars(st, "테스트", more, t(9, 40, 0))  # 쿨다운(10분) 지난 뒤
    assert a == []
