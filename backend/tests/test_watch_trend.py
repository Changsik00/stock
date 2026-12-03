"""오늘 기준 추세 전환 알림 + 같은 시점 묶음 순수 함수 테스트 (Phase 5.145). DB·네트워크·실제 시계 없음."""

from __future__ import annotations

import datetime as dt
import random

from app.quant import watch_alerts as wa
from app.quant.watch_alerts import (
    KST,
    analyze_trend,
    bundle_alerts,
    evaluate,
    evaluate_bars,
    evaluate_holding,
    rebuild_state_from_events,
)

D = dt.date(2026, 12, 2)
TD = "20261202"
ACTIVE_BAR_KINDS = {"trend_up", "trend_down", "day_high", "day_low"}


def t(h, m=0, s=0):
    return dt.datetime(D.year, D.month, D.day, h, m, s, tzinfo=KST)


def mk(closes, vols=None, date=TD):
    out = []
    for i, c in enumerate(closes):
        mm = 9 * 60 + i
        out.append({"date": date, "time": f"{mm // 60:02d}{mm % 60:02d}", "open": c, "high": c, "low": c,
                    "close": c, "volume": 1000 if vols is None else vols[i]})
    return out


def seg(c, pct, n):
    for _ in range(n):
        c.append(c[-1] * (1 + pct / 100))
    return c


def incremental(bars, first=13, state=None, name="테스트"):
    """봉이 한 개씩 완성될 때마다(09:00 + n분 5초) 평가. [(방금 완성된 봉 HHMM, alert), ...]와 마지막 상태."""
    st, res = state, []
    for n in range(first, len(bars) + 1):
        a, st = evaluate_bars(st, name, bars[:n], t(9, 0, 5) + dt.timedelta(minutes=n))
        res += [(bars[n - 1]["time"], x) for x in a]
    return res, st


def kinds(res):
    return [x["kind"] for _, x in res]


# ---------------------------------------------------------------- 추세 상태기계

def test_up_confirmed_after_two_bars_and_alert_at_second_bar():
    c = seg([100000.0] * 20, 0.4, 10)
    an = analyze_trend(mk(c))
    assert [i for i, s in an["confirms"]] == [21] and an["confirms"][0][1] == "up"  # 첫 raw=up는 인덱스 20, 확정은 21
    assert an["rows"][20]["raw"] == "up" and an["rows"][20]["state"] == "flat"  # 1봉만으로는 확정 아님
    res, _ = incremental(mk(c))
    assert [(bt, x["kind"]) for bt, x in res] == [("0921", "trend_up")]


def test_same_direction_reentry_after_flat_is_silent_and_opposite_emits():
    c = [100000.0] * 20
    seg(c, 0.4, 10)
    seg(c, 0, 25)  # 보합 확정
    seg(c, 0.4, 10)  # 같은 방향(상승) 재진입
    seg(c, 0, 25)
    seg(c, -0.4, 10)  # 반대 방향
    bars = mk(c)
    an = analyze_trend(bars)
    assert [s for _, s in an["confirms"]] == ["up", "flat", "up", "flat", "down"]  # 상태는 다 바뀌었다
    res, _ = incremental(bars)
    assert kinds(res) == ["trend_up", "trend_down"]  # 알림은 방향이 바뀐 두 번뿐


def test_flat_transition_alone_never_alerts():
    c = seg([100000.0] * 20, 0.4, 10)
    seg(c, 0, 30)
    res, _ = incremental(mk(c))
    assert kinds(res) == ["trend_up"]  # 보합 전환은 조용


def test_adaptive_threshold_suppresses_small_wiggles_on_volatile_series():
    rnd = random.Random(2)
    c = [100000.0]
    for _ in range(199):
        c.append(c[-1] * (1 + rnd.gauss(0.0004, 0.0035)))
    bars = mk(c)
    an = analyze_trend(bars)
    assert max(r["thr"] for r in an["rows"]) > wa.TREND_MIN_PCT  # 변동성이 크면 임계값이 0.3%보다 올라간다
    res_adaptive, _ = incremental(bars)
    old_k = wa.TREND_K
    wa.TREND_K = 0.0  # 적응형을 끄면(고정 0.3%) 같은 시계열에서 더 자주 울린다
    try:
        res_fixed, _ = incremental(bars)
    finally:
        wa.TREND_K = old_k
    assert len(res_adaptive) < len(res_fixed)


def test_threshold_is_floor_when_history_short():
    an = analyze_trend(mk(seg([100000.0] * 20, 0.4, 5)))
    assert all(r["thr"] == wa.TREND_MIN_PCT for r in an["rows"][:20])  # 이력 10개 미만이면 0.3%


# ---------------------------------------------------------------- 오늘 고가/저가 30분 묶음

def _day_high_series():
    c = [100000.0]
    seg(c, 0.2, 29)  # 09:01~09:29 연속 갱신(09:30 전이라 알림 없음)
    seg(c, -0.05, 40)  # 40분 갱신 없음
    seg(c, 0.3, 15)  # 신고가 — 첫 갱신만 알림, 이후 30분 안은 묶음
    seg(c, -0.4, 14)
    return c


def test_day_high_alert_only_after_30min_silence_and_counter_in_next_trend_message():
    bars = mk(_day_high_series())
    an = analyze_trend(bars)
    breaks = [i for i, s in enumerate(an["hl"]) if s == "high"]
    emits = [bars[i]["time"] for i in breaks if an["hl_emit"][i]]
    assert emits == ["1016"]  # 09:29 마지막 갱신 → 10:16 첫 갱신(47분 뒤)만 알림. 그 뒤 연속 갱신은 30분 안이라 침묵
    res, _ = incremental(bars)
    assert [x["kind"] for _, x in res if x["kind"].startswith("day")] == ["day_high"]
    trend = [x for _, x in res if x["kind"].startswith("trend")]
    assert trend and trend[-1]["kind"] == "trend_down"
    assert "구간 중 고가" in trend[-1]["message"] and "번 갱신" in trend[-1]["message"]
    # 묶음 처리된 갱신 횟수 = 구간 안 09:30 이후 알리지 않은 갱신 수
    assert trend[-1]["detail"]["hl_silenced"] >= 5


def test_day_high_within_30min_of_previous_break_silent_exact_boundary():
    # 갱신 직후 정확히 30분 뒤의 갱신은 알림(30분 미만이면 침묵)
    c = [100000.0]
    seg(c, 0.1, 30)  # 09:30까지 상승
    seg(c, -0.01, 29)  # 갱신 없음
    c.append(c[-1] * 1.05)  # 10:00 — 마지막 갱신(09:30) 후 30분
    c.append(c[-1] * 1.01)  # 10:01 연속 갱신
    an = analyze_trend(mk(c))
    idx = {mk(c)[i]["time"]: an["hl_emit"][i] for i, s in enumerate(an["hl"]) if s == "high"}
    assert idx["1000"] is True and idx["1001"] is False


def test_no_day_alert_before_0930():
    c = seg([100000.0], 0.5, 29)  # 09:01~09:29 매 봉 갱신
    an = analyze_trend(mk(c))
    assert not any(an["hl_emit"])


# ---------------------------------------------------------------- 완성 봉·오늘 봉 가드

def test_in_progress_bar_and_stale_bars_ignored():
    c = seg([100000.0] * 20, 0.4, 10)
    bars = mk(c)
    a, st = evaluate_bars(None, "테스트", bars, t(9, 29, 30))  # 09:29 봉(마지막)이 아직 진행 중
    assert a == [] and st["trend"]["bar_last"] == "0928"
    old = mk(c, date="20261201")
    a, st = evaluate_bars(None, "테스트", old, t(9, 40, 0))
    assert a == [] and st["trend"] is None and st["trend_snap"] is None


def test_fewer_than_13_bars_nothing():
    a, st = evaluate_bars(None, "테스트", mk([100000.0] * 12), t(9, 13, 5))
    assert a == [] and st["trend"] is None


def test_no_new_bar_no_work_and_no_repeat():
    bars = mk(seg([100000.0] * 20, 0.4, 10))
    _, st = incremental(bars)
    a, st2 = evaluate_bars(st, "테스트", bars, t(9, 31, 0))
    assert a == [] and st2["trend"] == st["trend"]


def test_day_rollover_resets_trend_state():
    bars = mk(seg([100000.0] * 20, 0.4, 10))
    _, st = incremental(bars)
    d2 = D + dt.timedelta(days=1)
    a, st2 = evaluate_bars(st, "테스트", mk(bars_closes(bars), date="20261203"), dt.datetime(2026, 12, 3, 9, 31, 5, tzinfo=KST))
    assert a == [] and st2["day"] == "2026-12-03" and st2["trend"]["last_dir"] == "up"  # 새 날 첫 평가는 조용한 리플레이


def bars_closes(bars):
    return [b["close"] for b in bars]


# ---------------------------------------------------------------- 리플레이(재시작) — 폭주 없음

def test_cold_start_replays_silently_then_emits_only_new_reversal():
    c = [100000.0] * 20
    seg(c, 0.4, 10)  # 이미 상승 전환(09:21)을 지난 시점에 재시작
    full = mk(seg(c, 0, 5))
    a, st = evaluate_bars(None, "테스트", full, t(9, 36, 5))  # 상태 없음 = 재시작
    assert a == [] and st["trend"]["last_dir"] == "up"  # 알림 없이 '마지막 알린 방향'만 복원
    more = mk(seg(list(bars_closes(full)), 0, 10))
    a, st = evaluate_bars(st, "테스트", more, t(9, 46, 5))
    assert a == []  # 같은 방향 재진입/보합은 조용
    down = seg(list(bars_closes(more)), -0.4, 10)
    res, _ = incremental(mk(down), first=len(more), state=st)
    assert [k for k in kinds(res) if k.startswith("trend")] == ["trend_down"]  # 방향이 바뀐 새 봉에서만 한 번


def test_cold_start_replay_never_bursts_even_with_many_past_transitions():
    c = [100000.0] * 20
    for _ in range(3):
        seg(c, 0.4, 10)
        seg(c, 0, 20)
        seg(c, -0.4, 10)
        seg(c, 0, 20)
    a, st = evaluate_bars(None, "테스트", mk(c), t(9, 0, 5) + dt.timedelta(minutes=len(c)))
    assert a == []


def test_rebuild_from_event_overrides_replay_last_direction():
    c = seg([100000.0] * 20, 0.4, 10)
    full = mk(seg(c, 0, 5))
    ev = [{"ts": t(9, 21, 10), "detail": {"key": "trend", "flag": None, "dir": "down", "bar_hhmm": "0921"}}]
    st = rebuild_state_from_events(ev, D.isoformat())
    a, st = evaluate_bars(st, "테스트", full, t(9, 36, 5))
    assert a == [] and st["trend"]["last_dir"] == "down" and st["trend"]["last_time"] == "0921"
    # 마지막으로 알린 방향이 하락이었으므로, 이후 새 상승 확정은 알림
    c2 = list(bars_closes(full))
    seg(c2, 0, 20)
    seg(c2, 0.4, 10)
    res, _ = incremental(mk(c2), first=len(full), state=st)
    assert kinds(res) == ["trend_up"]


# ---------------------------------------------------------------- 문구

def test_trend_message_fields_and_snapshot():
    vols = [1000] * 29 + [9000]
    c = [100000.0] * 20
    seg(c, 0.4, 10)
    bars = mk(c, vols=vols)
    res, st = incremental(bars[:23])
    assert kinds(res) == ["trend_up"]
    m = res[0][1]["message"].split("\n")
    assert m[0] == "🚀 테스트 · 상승 전환 09:21"
    assert m[1].startswith("10분 +") and "% · 시가 대비 +" in m[1] and "오늘 평균 단가(VWAP) 위 +" in m[1]
    assert m[2].startswith("📊 거래 ") and "배(오늘 평균 대비)" in m[2]
    snap = st["trend_snap"]
    assert snap["state"] == "up" and snap["last_dir"] == "up" and snap["since"] == "09:21"
    assert set(snap) == {"state", "last_dir", "p10", "thr", "vwap_gap_pct", "day_change_pct", "bar_value_ratio", "since", "bar_time"}


def test_second_alert_mentions_previous_segment_and_cross():
    c = [100000.0] * 20
    seg(c, 0.4, 10)
    seg(c, 0, 20)
    seg(c, -0.4, 10)
    res, _ = incremental(mk(c))
    down = [x for _, x in res if x["kind"].startswith("trend")][-1]
    assert down["kind"] == "trend_down" and down["message"].startswith("💥 테스트 · 하락 전환 ")
    last = down["message"].split("\n")[-1]
    assert "직전 구간 09:21~ (" in last and "%)" in last


def test_volume_spikes_counted_in_segment():
    c = seg([100000.0] * 20, 0.0, 0)
    seg(c, 0.4, 10)
    seg(c, 0, 20)
    seg(c, -0.4, 10)
    vols = [1000 if i % 2 else 1200 for i in range(len(c))]
    for k in (24, 27):  # 첫 알림(09:21) 뒤 구간에 거래대금 5억 넘는 급증 봉 2개
        vols[k] = 40000
    res, _ = incremental(mk(c, vols=vols))
    msg = [x for _, x in res if x["kind"] == "trend_down"][-1]["message"]
    assert "직전 구간 거래량 급증 2회" in msg


# ---------------------------------------------------------------- 폐지 종류는 나오지 않는다

def test_retired_kinds_never_emitted():
    c = [100000.0] * 20
    seg(c, 0.8, 10)
    seg(c, -0.8, 10)
    seg(c, 0.8, 10)
    vols = [1000 if i % 2 else 1200 for i in range(len(c))]
    for k in (22, 25, 31, 40):
        vols[k] = 60000  # 거래량 급증·이평 교차가 모두 있는 시계열
    res, _ = incremental(mk(c, vols=vols))
    assert res and set(kinds(res)) <= ACTIVE_BAR_KINDS
    assert not set(kinds(res)) & set(wa.RETIRED_KINDS)
    # 5분 급변도 시세 판정에서 나오지 않는다
    q = lambda p: {"code": "T1", "name": "테스트", "price": p, "flu_rt": 0.0, "base_price": 10000.0, "high": p,  # noqa: E731
                   "low": p, "upl": 13000.0, "lst": 7000.0}
    a, st = evaluate(None, q(10000.0), {"name": "테스트"}, None, None, t(10, 0, 0))
    a, _ = evaluate(st, q(10200.0), {"name": "테스트"}, None, None, t(10, 2, 0))
    assert "fast_move" not in [x["kind"] for x in a]


# ---------------------------------------------------------------- 묶음

def _quote_alert(kind, key, flag, msg="테스트 메시지"):
    return {"kind": kind, "key": key, "flag": flag, "message": msg, "price": 10400.0,
            "detail": {"key": key, "flag": flag}}


def test_bundle_single_plain_alert_is_unchanged():
    a = _quote_alert("surge", "surge:3", "surge_3", "테스트 전일 대비 +3.1% 상승")
    assert bundle_alerts("테스트", [a]) is a
    assert bundle_alerts("테스트", []) is None


def test_bundle_primary_priority_and_lines():
    tu = _quote_alert("target_up", "target_up", None, "테스트 목표가 10,250원 도달(위) · 현재 10,400원")
    sg = _quote_alert("surge", "surge:3", "surge_3", "테스트 전일 대비 +4.00% 상승 (±3% 넘음) · 현재 10,400원")
    bars = mk(seg([100000.0] * 20, 0.4, 10))
    res, _ = incremental(bars[:23])
    trend = res[0][1]
    b = bundle_alerts("테스트", [sg, trend, tu])
    assert b["kind"] == "target_up" and b["headline"] is True  # 우선순위: 목표가 > 추세 > 급등
    lines = b["message"].split("\n")
    assert lines[0] == "⬆️ 테스트 · 목표가 도달(위) & 상승 전환 09:21 & 급등"
    assert any(l.startswith("⬆️ 목표가 10,250원") for l in lines)  # 종목명은 머리글에만
    assert any(l.startswith("🚀 상승 전환 09:21") for l in lines) and any(l.startswith("10분 +") for l in lines)
    assert any(l.startswith("🔥 전일 대비") for l in lines)
    assert [i["kind"] for i in b["detail"]["items"]] == ["target_up", "trend_up", "surge"]
    # 텔레그램: 첫 줄에 출처만 덧붙고 나머지는 그대로
    text = wa.telegram_text(b["kind"], b["message"], "모니터", headline=True)
    assert text.split("\n")[0] == lines[0] + " · 모니터" and text.split("\n")[1:] == lines[1:]


def test_single_trend_alert_is_headline_form_with_source_tag():
    bars = mk(seg([100000.0] * 20, 0.4, 10))
    res, _ = incremental(bars[:23])
    b = bundle_alerts("테스트", [res[0][1]])
    assert b["kind"] == "trend_up" and b["headline"] is True
    assert b["message"].split("\n")[0] == "🚀 테스트 · 상승 전환 09:21"
    assert wa.telegram_text("trend_up", b["message"], "모니터", headline=True).startswith("🚀 테스트 · 상승 전환 09:21 · 모니터\n10분 ")


def test_rebuild_restores_every_bundled_item():
    """묶음 한 행으로도 묶인 모든 항목의 하루 1회 플래그·쿨다운·추세 방향이 복원된다."""
    tu = _quote_alert("target_up", "target_up", None)
    sg = _quote_alert("surge", "surge:5", "surge_5")
    lm = _quote_alert("limit_near", "limit_near:up", "limit_up")
    res, _ = incremental(mk(seg([100000.0] * 20, 0.4, 10))[:23])
    b = bundle_alerts("테스트", [tu, sg, lm, res[0][1]])
    st = rebuild_state_from_events([{"ts": t(10, 0, 0), "detail": b["detail"]}], D.isoformat())
    assert st["fired"] == {"surge_5": True, "limit_up": True}
    assert set(st["last_alert"]) >= {"target_up", "surge:5", "limit_near:up", "trend"}
    assert st["trend_alerted"]["last_dir"] == "up" and st["trend_alerted"]["last_time"] == "0921"
    # 복원 후 같은 급등·상한가 근접은 다시 알리지 않는다
    q = {"code": "T1", "name": "테스트", "price": 12900.0, "flu_rt": 5.5, "base_price": 10000.0, "high": 12900.0,
         "low": 10000.0, "upl": 13000.0, "lst": 7000.0}
    a, _ = evaluate(st, q, {"name": "테스트"}, None, None, t(10, 30, 0))
    assert a == []


def test_rebuild_restores_day_high_time_from_bundle():
    bars = mk(_day_high_series())
    res, _ = incremental(bars)
    dh = next(x for _, x in res if x["kind"] == "day_high")
    b = bundle_alerts("테스트", [dh, _quote_alert("surge", "surge:3", "surge_3")])
    st = rebuild_state_from_events([{"ts": t(10, 10, 5), "detail": b["detail"]}], D.isoformat())
    assert st["trend_alerted"]["hl_last"]["high"] == "1016" and st["fired"] == {"surge_3": True}


def test_holding_alert_bundles_with_trend_primary_is_holding():
    h = {"code": "T1", "name": "보유주", "qty": 10, "avg_price": 10000.0, "cur_price": 10350.0, "pnl_pct": 3.5}
    ha, _ = evaluate_holding(None, h, t(10))
    res, _ = incremental(mk(seg([100000.0] * 20, 0.4, 10))[:23])
    b = bundle_alerts("보유주", ha + [res[0][1]])
    assert b["kind"] == "holding_profit"
