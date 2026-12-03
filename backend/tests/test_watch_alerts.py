"""모니터 알림 판정 순수 함수 테스트 (Phase 5.141) — DB·네트워크·실제 시계 없음."""

from __future__ import annotations

import datetime as dt

from app import freshness
from app.freshness import LIVE_LOOPS, judge_live
from app.quant import watch_alerts as wa
from app.quant.watch_alerts import KST, change_5m_pct, evaluate, rebuild_state_from_events

D = dt.date(2026, 12, 2)
ITEM = {"name": "테스트", "target_up": None, "target_down": None}


def t(h, m=0, s=0, day=D):
    return dt.datetime(day.year, day.month, day.day, h, m, s, tzinfo=KST)


def q(price, flu=0.0, **kw):
    base = {"code": "T1", "name": "테스트", "price": price, "flu_rt": flu, "base_price": 10000.0,
            "high": price, "low": price, "upl": 13000.0, "lst": 7000.0}
    base.update(kw)
    return base


def kinds(alerts):
    """fast_move는 다른 종류 시험 중 가격이 크게 움직일 때 같이 나오므로 제외한다(fast_move는 fk로 본다)."""
    return [a["kind"] for a in alerts if a["kind"] != "fast_move"]


def fk(alerts):
    return [a["kind"] for a in alerts]


def run(seq, item=ITEM, hi=None, lo=None):
    """(시각, 시세) 시퀀스를 순서대로 평가해 모든 알림과 마지막 상태를 돌려준다."""
    st, out = None, []
    for now, quote in seq:
        a, st = evaluate(st, quote, item, hi, lo, now)
        out.append(a)
    return out, st


# ---- 목표가 교차 ----

def test_target_up_cross_and_exact_boundary():
    item = {**ITEM, "target_up": 10500}
    out, _ = run([(t(10), q(10400)), (t(10, 0, 10), q(10500))], item)  # 정확히 목표가 = 도달
    assert kinds(out[0]) == [] and kinds(out[1]) == ["target_up"]


def test_target_up_not_cross_when_already_at_or_above():
    item = {**ITEM, "target_up": 10500}
    out, _ = run([(t(10), q(10500)), (t(10, 0, 10), q(10600))], item)  # 직전이 이미 목표가 이상
    assert all(kinds(a) == [] for a in out)


def test_first_observation_is_not_a_cross():
    item = {**ITEM, "target_up": 10500, "target_down": 11000}
    a, _ = evaluate(None, q(10700), item, None, None, t(10))
    assert kinds(a) == []  # 직전 가격이 없으면 교차가 아니다


def test_target_down_cross():
    item = {**ITEM, "target_down": 9500}
    out, _ = run([(t(10), q(9600)), (t(10, 0, 10), q(9500))], item)
    assert kinds(out[1]) == ["target_down"]


def test_target_cross_repeats_only_after_cooldown():
    item = {**ITEM, "target_up": 10500}
    seq = [
        (t(10, 0, 0), q(10400)), (t(10, 0, 10), q(10500)),  # 첫 교차
        (t(10, 0, 20), q(10400)), (t(10, 0, 30), q(10500)),  # 20초 만에 재교차 — 쿨다운
        (t(10, 9, 59), q(10400)), (t(10, 10, 9), q(10500)),  # 첫 알림 후 9:59 -> 막힘
    ]
    out, _ = run(seq, item)
    assert kinds(out[1]) == ["target_up"]
    assert kinds(out[3]) == []
    assert kinds(out[5]) == []  # 10:00:10 알림 -> 10:10:09 = 9분59초 후


def test_cooldown_boundary_exactly_10_minutes_passes():
    item = {**ITEM, "target_up": 10500}
    seq = [
        (t(10, 0, 0), q(10400)), (t(10, 0, 10), q(10500)),
        (t(10, 10, 5), q(10400)), (t(10, 10, 10), q(10500)),  # 정확히 10분 후
    ]
    out, _ = run(seq, item)
    assert kinds(out[1]) == ["target_up"] and kinds(out[3]) == ["target_up"]


# ---- 급등·급락 ----

def test_surge_exactly_3pct_fires_once_then_5():
    out, _ = run([(t(10), q(10300, 3.00)), (t(10, 0, 10), q(10310, 3.1)), (t(10, 0, 20), q(10500, 5.0))])
    assert kinds(out[0]) == ["surge"] and out[0][0]["detail"]["step"] == 3
    assert kinds(out[1]) == []  # 같은 단계 1회
    assert kinds(out[2]) == ["surge"] and out[2][0]["detail"]["step"] == 5  # 다른 단계는 쿨다운 키가 달라 통과


def test_surge_just_below_3pct_no_alert():
    out, _ = run([(t(10), q(10299, 2.99))])
    assert kinds(out[0]) == []


def test_surge_jump_straight_to_5_marks_3_done():
    out, st = run([(t(10), q(10600, 6.0)), (t(11), q(10310, 3.1)), (t(11, 5), q(10600, 6.0))])
    assert kinds(out[0]) == ["surge"] and out[0][0]["detail"]["step"] == 5
    assert kinds(out[1]) == [] and kinds(out[2]) == []  # 3% 단계도 소진


def test_plunge_steps():
    out, _ = run([(t(10), q(9700, -3.0)), (t(10, 1), q(9500, -5.0))])
    assert kinds(out[0]) == ["plunge"] and kinds(out[1]) == ["plunge"]
    assert out[1][0]["detail"]["step"] == 5


def test_surge_flag_resets_next_day():
    next_day = D + dt.timedelta(days=1)
    out, st = run([(t(10), q(10300, 3.0)), (t(10, 0, 10), q(10300, 3.0)), (t(10, day=next_day), q(10300, 3.0))])
    assert kinds(out[0]) == ["surge"] and kinds(out[1]) == [] and kinds(out[2]) == ["surge"]


def test_day_rollover_resets_last_price_so_no_cross():
    item = {**ITEM, "target_up": 10500}
    next_day = D + dt.timedelta(days=1)
    out, _ = run([(t(15, 30), q(10400)), (t(9, 0, 10, day=next_day), q(10600))], item)
    assert kinds(out[1]) == []  # 새 날 첫 관측


# ---- 5분 급변 ----

def test_fast_move_fires_at_1_5pct_in_window():
    out, _ = run([(t(10, 0, 0), q(10000)), (t(10, 4, 50), q(10150))])  # +1.50%
    assert fk(out[1]) == ["fast_move"]


def test_fast_move_below_threshold():
    out, _ = run([(t(10, 0, 0), q(10000)), (t(10, 4, 50), q(10149))])
    assert fk(out[1]) == []


def test_fast_move_window_edge_300s_included_301s_excluded():
    # 정확히 300초 전 표본은 창 안, 301초 전은 밖(다음 표본이 기준이 된다)
    out, _ = run([(t(10, 0, 0), q(10000)), (t(10, 5, 0), q(10150))])
    assert fk(out[1]) == ["fast_move"]
    out, _ = run([(t(10, 0, 0), q(10000)), (t(10, 5, 1), q(10150))])
    assert fk(out[1]) == []  # 기준 표본이 창 밖이라 비교 대상 없음


def test_fast_move_down_direction_message():
    out, _ = run([(t(10, 0, 0), q(10000)), (t(10, 3), q(9850))])
    assert fk(out[1]) == ["fast_move"] and "하락" in out[1][0]["message"]


def test_change_5m_pct_helper():
    samples = [[t(10, 0, 0).timestamp(), 10000.0], [t(10, 2, 0).timestamp(), 10100.0]]
    assert abs(change_5m_pct(samples, t(10, 4, 0), 10200.0) - 2.0) < 1e-9
    assert change_5m_pct([], t(10), 10000.0) is None


def test_ring_buffer_keeps_about_6_minutes():
    seq = [(t(10, 0, 0) + dt.timedelta(seconds=10 * i), q(10000)) for i in range(60)]  # 10분
    _, st = run(seq)
    ages = [seq[-1][0].timestamp() - s[0] for s in st["samples"]]
    assert max(ages) <= wa.SAMPLE_KEEP_SEC and len(st["samples"]) >= 36


# ---- 상·하한가 근접 ----

def test_limit_near_up_boundary_and_once():
    # 상한가 13000 x 0.97 = 12610
    out, _ = run([(t(10), q(12609)), (t(10, 0, 10), q(12610)), (t(10, 0, 20), q(12900))])
    assert kinds(out[0]) == [] and kinds(out[1]) == ["limit_near"] and kinds(out[2]) == []
    assert out[1][0]["detail"]["side"] == "up"


def test_limit_near_down_boundary():
    # 하한가 7000 x 1.03 = 7210
    out, _ = run([(t(10), q(7211)), (t(10, 0, 10), q(7210))])
    assert kinds(out[0]) == [] and kinds(out[1]) == ["limit_near"]
    assert out[1][0]["detail"]["side"] == "down"


# ---- 52주 ----

def test_new_high_52w_once_and_strict():
    out, _ = run([(t(10), q(10000, high=10000)), (t(10, 0, 10), q(10100, high=10100)),
                  (t(10, 0, 20), q(10200, high=10200))], hi=10000)
    assert kinds(out[0]) == []  # 같은 값은 갱신 아님
    assert kinds(out[1]) == ["new_high_52w"] and kinds(out[2]) == []


def test_new_low_52w():
    out, _ = run([(t(10), q(9000, low=9000))], lo=9100)
    assert kinds(out[0]) == ["new_low_52w"]


def test_missing_52w_data_skips():
    out, _ = run([(t(10), q(99999, high=99999, low=1, upl=None, lst=None))], hi=None, lo=None)
    assert kinds(out[0]) == []


# ---- 복원·기타 ----

def test_rebuild_state_prevents_refire_and_keeps_cooldown():
    out, _ = run([(t(10), q(10300, 3.0))])
    a = out[0][0]
    import json
    ev = {"ts": t(10), "detail": json.dumps(a["detail"])}
    st = rebuild_state_from_events([ev], D.isoformat())
    again, _ = evaluate(st, q(10300, 3.0), ITEM, None, None, t(10, 30))
    assert kinds(again) == []


def test_invalid_price_returns_no_alerts_and_keeps_state():
    a, st = evaluate(None, {"price": None}, ITEM, None, None, t(10))
    assert a == [] and st["day"] == D.isoformat()


def test_naive_now_treated_as_kst():
    a, st = evaluate(None, q(10300, 3.0), ITEM, None, None, dt.datetime(2026, 12, 2, 10, 0))
    assert kinds(a) == ["surge"]


# ---- freshness 등록 ----

def test_live_loop_registered_and_judged():
    loop = next(l for l in LIVE_LOOPS if l.key == "watch_monitor")
    assert loop.interval_sec == 10
    s = lambda h, m=0, sec=0, day=D: dt.datetime(day.year, day.month, day.day, h, m, sec, tzinfo=KST)
    assert judge_live(loop, s(8, 59, 59), None) == "idle"
    assert judge_live(loop, s(9, 0, 5), None) == "ok"  # 세션 시작 직후엔 아직 첫 성공 전일 수 있다
    assert judge_live(loop, s(9, 5), None) == "stale"
    assert judge_live(loop, s(11), s(10, 59, 40)) == "ok"
    assert judge_live(loop, s(11), s(10, 58)) == "stale"
    assert judge_live(loop, s(15, 30, 59), s(15, 30, 50)) == "ok"
    assert judge_live(loop, s(15, 31, 0), s(15, 30, 50)) == "idle"
    assert judge_live(loop, s(11, day=dt.date(2026, 12, 5)), None) == "idle"  # 토요일
    assert judge_live(loop, s(11, day=dt.date(2026, 10, 9)), None) == "idle"  # 휴장일
