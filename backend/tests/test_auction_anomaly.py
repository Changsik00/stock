"""동시호가 이상징후 순수 함수 테스트 (PLAN.md Phase 5.135) — DB 없이 평범한 리스트·dict."""

from __future__ import annotations

import datetime as dt

from app.quant import auction_anomaly as aa


def _bars(c1520=100.0, c1530=100.0, v1530=1000.0, base_vol=10.0, n=80):
    """1400~1519 n개 분봉(거래량 base_vol) + 1520/1530."""
    bars = []
    t = dt.datetime(2026, 1, 1, 14, 0)
    for _ in range(n):
        bars.append({"time": t.strftime("%H%M"), "open": 100.0, "close": 100.0, "volume": base_vol})
        t += dt.timedelta(minutes=1)
    bars.append({"time": "1520", "open": c1520, "close": c1520, "volume": 0.0})
    bars.append({"time": "1530", "open": c1530, "close": c1530, "volume": v1530})
    return bars


def _day(i, jump=0.0, ratio=1.0, **kw):
    """i번째 거래일. jump(%)·ratio(배수)로 종가 동시호가를 만든다."""
    d = dt.date(2026, 1, 1) + dt.timedelta(days=i)
    return {
        "date": d,
        "open0900": 100.0,
        "prev_close_intraday": 100.0,
        "prev_close_daily": None,
        "bars": _bars(c1530=100.0 * (1 + jump / 100), v1530=10.0 * ratio),
        "final": True,
        "close": 100.0,
        **kw,
    }


def test_close_metrics_values():
    m = aa.close_metrics(_bars(c1520=5155.03, c1530=5221.17, v1530=49998, base_vol=459.0))
    assert round(m["close_jump_pct"], 2) == 1.28
    assert round(m["close_vol_ratio"], 1) == round(49998 / 459.0, 1)


def test_close_metrics_too_few_bars_gives_no_ratio():
    m = aa.close_metrics(_bars(n=10))
    assert m["close_vol_ratio"] is None and m["close_jump_pct"] == 0.0


def test_percentile_linear():
    assert aa.percentile([1, 2, 3, 4, 5], 50) == 3
    assert aa.percentile(list(range(101)), 95) == 95


def test_not_flagged_with_less_than_20_days_history():
    days = [_day(i, jump=0.1) for i in range(15)] + [_day(15, jump=5.0)]
    rows = aa.build_series(days)
    j = rows[-1]["judge"]["close_jump_pct"]
    assert j["flagged"] is None and j["n"] == 15  # 판정 불가(거짓 이상 금지)
    assert rows[-1]["flagged_any"] is False


def test_extreme_day_like_1130_flagged_with_rank():
    days = [_day(i, jump=0.05 * (i % 5 + 1), ratio=2 + i % 4) for i in range(60)]
    days.append(_day(60, jump=1.28, ratio=109))
    rows = aa.build_series(days)
    last = rows[-1]
    assert last["judge"]["close_jump_pct"]["flagged"] is True
    assert last["judge"]["close_vol_ratio"]["flagged"] is True
    assert last["judge"]["close_jump_pct"]["top_pct"] == 1
    assert last["flagged_any"] is True
    # 평소 날은 이상 아님(이력이 같은 분포의 일부)
    assert rows[30]["judge"]["close_jump_pct"]["flagged"] is False or rows[30]["judge"]["close_jump_pct"]["flagged"] is None


def test_window_excludes_the_day_itself_and_caps_at_60():
    days = [_day(i, jump=0.1) for i in range(70)] + [_day(70, jump=3.0)]
    rows = aa.build_series(days)
    assert rows[-1]["judge"]["close_jump_pct"]["n"] == aa.WINDOW


def test_negative_jump_uses_absolute_value():
    days = [_day(i, jump=0.1) for i in range(30)] + [_day(30, jump=-2.0)]
    assert aa.build_series(days)[-1]["judge"]["close_jump_pct"]["flagged"] is True


def test_not_final_day_excludes_close_metrics():
    days = [_day(i, jump=0.1) for i in range(30)] + [_day(30, jump=9.0, final=False)]
    last = aa.build_series(days)[-1]
    assert last["close_jump_pct"] is None and last["open_gap_pct"] == 0.0


def test_open_gap_fallback_to_daily_close():
    assert round(aa.open_gap_pct(102.0, 100.0, 50.0), 6) == 2.0  # 분봉 종가 우선
    assert round(aa.open_gap_pct(102.0, None, 100.0), 6) == 2.0  # 없으면 일봉 종가
    assert aa.open_gap_pct(102.0, None, None) is None
    assert aa.open_gap_pct(None, 100.0, None) is None


def test_calendar_tags_second_thursday_and_november_month_end():
    nov = [dt.date(2026, 11, d) for d in range(2, 31) if dt.date(2026, 11, d).weekday() < 5]
    td = set(nov)
    closed = lambda d: d.weekday() >= 5  # noqa: E731
    assert aa.calendar_tags(dt.date(2026, 11, 12), td, closed) == ["옵션만기"]  # 둘째 목요일
    assert aa.calendar_tags(dt.date(2026, 11, 19), td, closed) == []  # 셋째 목요일
    assert aa.calendar_tags(dt.date(2026, 11, 30), td, closed) == ["월말", "MSCI 정기변경(추정)"]
    assert aa.calendar_tags(dt.date(2026, 11, 27), td, closed) == []


def test_month_end_with_weekend_and_non_msci_month():
    td = {dt.date(2026, 10, d) for d in (28, 29, 30)}  # 10/31은 토요일
    closed = lambda d: d.weekday() >= 5  # noqa: E731
    assert aa.calendar_tags(dt.date(2026, 10, 30), td, closed) == ["월말"]  # 10월은 MSCI 아님
    # 데이터 마지막 날이 월 중간이면(다음 평일이 아직 안 들어옴) 월말 아님
    td2 = {dt.date(2026, 10, d) for d in (26, 27)}
    assert "월말" not in aa.calendar_tags(dt.date(2026, 10, 27), td2, closed)


def test_follow_through_values_and_none_when_missing():
    rows = [{"close": 100.0, "open": 100.0}, {"close": 103.0, "open": 101.0}, {"close": 104.0, "open": 103.0}]
    ft = aa.follow_through(rows, 0)
    assert round(ft["next_open_gap_pct"], 2) == 1.0 and round(ft["next_close_pct"], 2) == 3.0
    assert ft["close_3d_pct"] is None
    assert aa.follow_through(rows, 2) == {"next_open_gap_pct": None, "next_close_pct": None, "close_3d_pct": None}


def test_open_gap_only_day_not_in_flagged_list():
    """시가 갭은 밤사이 뉴스로 흔히 커진다 — 화면에는 보이되 '이상 동시호가' 목록 기준에서는 뺀다."""
    days = [_day(i, jump=0.05 * (i % 5 + 1), ratio=2 + i % 4) for i in range(60)]
    days.append(_day(60, jump=0.1, ratio=3, open0900=105.0))  # 종가 지표는 평소 범위  # 시가 갭 +5%만 튐
    rows = aa.build_series(days)
    last = rows[-1]
    assert last["judge"]["open_gap_pct"]["flagged"] is True  # 지표 자체 판정은 유지
    assert last["flagged_any"] is False
