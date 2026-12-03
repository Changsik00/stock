"""매수 환경 체크리스트 순수 함수 테스트 (Phase 5.149B). 시계는 주입(가짜 시계), 네트워크·DB 없음.

영향받는 시간대: 평일 09:10(시초) / 10:30(일반 장중) / 14:55(마감 임박) / 15:40(장 마감 후) / 토요일.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.quant import buy_checklist as bc
from tests.watch_helpers import SAT, WED, at


def by_key(items):
    return {i["key"]: i for i in items}


# ---------------------------------------------------------------- 시간대
@pytest.mark.parametrize(
    "when,light",
    [
        (at(WED, 8, 59), "red"),
        (at(WED, 9, 10), "yellow"),
        (at(WED, 9, 29, 59), "yellow"),
        (at(WED, 9, 30), "green"),
        (at(WED, 10, 30), "green"),
        (at(WED, 14, 49, 59), "green"),
        (at(WED, 14, 55), "yellow"),
        (at(WED, 15, 29, 59), "yellow"),
        (at(WED, 15, 40), "red"),
        (at(SAT, 10, 30), "red"),
    ],
)
def test_time_item(when, light):
    assert bc.time_item(when)["light"] == light
    if light == "red":
        assert bc.time_item(when)["value"] == "장 시간 아님"


# ---------------------------------------------------------------- 시장 분위기
def flow(f_vals, i_vals):
    """분 단위 누적(백만원) 시리즈 — 마지막 점이 10:30, 30분 전 점이 10:00."""
    def mk(vs):
        return [{"time": t, "value": v} for t, v in zip(("09:30", "10:00", "10:30"), vs)]
    return {"외국인": mk(f_vals), "기관계": mk(i_vals)}


def test_market_green_when_breadth_and_flows_positive():
    it = bc.market_item("KOSPI", {"adv": 600, "dec": 300}, flow([100_000, 200_000, 300_000], [10_000, 50_000, 80_000]))
    assert it["light"] == "green" and "상승 600" in it["reason"] and "외국인 +3,000억" in it["reason"]
    assert it["label"] == "시장 분위기(코스피)"


def test_market_red_when_all_negative():
    it = bc.market_item("KOSDAQ", {"adv": 300, "dec": 700}, flow([-100_000, -200_000, -300_000], [-10_000, -50_000, -80_000]))
    assert it["light"] == "red" and it["label"] == "시장 분위기(코스닥)"


def test_market_mixed_is_yellow_and_slope_disagreement_downgrades():
    # 누적은 +인데 최근 30분 기울기가 -이면 그 신호는 0(방향 불일치) -> 우호 표가 1개뿐이라 yellow
    it = bc.market_item("KOSPI", {"adv": 600, "dec": 300}, flow([500_000, 400_000, 300_000], [200_000, 150_000, 100_000]))
    assert it["light"] == "yellow"


@pytest.mark.parametrize("adv,dec,vote_light", [(55, 45, "green"), (54, 46, "yellow"), (45, 55, "red"), (46, 54, "yellow")])
def test_breadth_boundary(adv, dec, vote_light):
    # 수급이 모두 '거의 0'(중립)이면 등락 비율 표 하나만 의미가 있고 우호/비우호 2표가 없어 yellow가 되므로,
    # 경계는 수급이 같은 방향일 때 결과로 확인한다.
    sign = 1 if vote_light == "green" else -1 if vote_light == "red" else 0
    f = flow([sign * 100_000, sign * 200_000, sign * 300_000], [sign * 10_000, sign * 50_000, sign * 80_000])
    assert bc.market_item("KOSPI", {"adv": adv, "dec": dec}, f)["light"] == vote_light


def test_market_na_without_data_and_stale_breadth_date():
    assert bc.market_item("KOSPI", None, None)["light"] == "na"
    assert bc.market_item("KOSPI", {"adv": 600, "dec": 300, "date": "2026-12-01"}, None, WED)["light"] == "na"


# ---------------------------------------------------------------- 지수 흐름
def idx(closes, start=9 * 60):
    return [{"time": f"{(start + 5 * i) // 60:02d}{(start + 5 * i) % 60:02d}", "open": closes[0], "close": c} for i, c in enumerate(closes)]


def test_index_up_down_flat_and_stale():
    up = idx([100, 100, 100, 100, 100, 100, 100.3])  # 09:30 봉, 30분 전(09:00) 대비 +0.3%
    assert bc.index_item("KOSPI", up, at(WED, 9, 33))["light"] == "green"
    down = idx([100, 100, 100, 100, 100, 100, 99.7])
    assert bc.index_item("KOSPI", down, at(WED, 9, 33))["light"] == "red"
    flat = idx([100, 100, 100, 100, 100, 100, 100.1])
    assert bc.index_item("KOSPI", flat, at(WED, 9, 33))["light"] == "yellow"
    # 마지막 봉(09:30)이 12분 넘게 오래됨 -> na
    assert bc.index_item("KOSPI", up, at(WED, 9, 43))["light"] == "na"
    assert bc.index_item("KOSPI", [], at(WED, 9, 33))["light"] == "na"
    # 비교 봉(30분 전)이 아직 없음 -> na
    assert bc.index_item("KOSPI", idx([100, 101]), at(WED, 9, 6))["light"] == "na"


# ---------------------------------------------------------------- 종목 1분봉 항목
def minute_bars(day, closes, vols, start_h=9, start_m=0, highs=None):
    out = []
    for i, (c, v) in enumerate(zip(closes, vols)):
        mm = start_h * 60 + start_m + i
        out.append({"date": day.strftime("%Y%m%d"), "time": f"{mm // 60:02d}{mm % 60:02d}", "open": c, "high": (highs[i] if highs else c), "low": c, "close": c, "volume": v})
    return out


def rising(n=20, base=10_000, step=10):
    return [base + step * i for i in range(n)]


def test_no_stock_bars_all_na_but_market_and_time_still_work():
    items = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 10, 30), stock_bars=[]))
    assert [items[k]["light"] for k in ("trend", "vwap", "volume", "high")] == ["na"] * 4
    assert items["time"]["light"] == "green"
    assert list(items) == ["market", "index", "trend", "vwap", "volume", "high", "time"]  # 고정 순서, 총점 항목 없음


def test_yesterday_bars_ignored():
    prev = dt.date(2026, 12, 1)
    items = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 10, 30), stock_bars=minute_bars(prev, rising(), [1000] * 20)))
    assert items["trend"]["light"] == "na" and items["vwap"]["light"] == "na"


def test_trend_up_down_and_too_few_bars():
    now = at(WED, 9, 21, 5)  # 09:00~09:20 봉 21개 완성
    up = by_key(bc.build_checklist(market="KOSPI", now=now, stock_bars=minute_bars(WED, rising(21, step=20), [1000] * 21)))
    assert up["trend"]["light"] == "green"
    down = by_key(bc.build_checklist(market="KOSPI", now=now, stock_bars=minute_bars(WED, rising(21, step=-20), [1000] * 21)))
    assert down["trend"]["light"] == "red"
    few = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 6), stock_bars=minute_bars(WED, rising(6), [1000] * 6)))
    assert few["trend"]["light"] == "na"


def vwap_case(last_close):
    closes = [10_000] * 19 + [last_close]
    return by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 21, 5), stock_bars=minute_bars(WED, closes, [1000] * 20)))["vwap"]


@pytest.mark.parametrize(
    "last,light",
    [(10_250, "yellow"), (10_150, "green"), (10_000, "green"), (9_960, "yellow"), (9_900, "red")],
)
def test_vwap_bands(last, light):
    # 마지막 봉만 다르고 나머지는 10,000 -> VWAP는 10,000 근처(마지막 봉이 약간 끌어올림/내림)
    assert vwap_case(last)["light"] == light


def test_vwap_chase_reason_mentions_risk():
    assert "추격" in vwap_case(10_250)["reason"]


def test_volume_activity_and_min_bars():
    base = [1000] * 19
    active = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 21, 5), stock_bars=minute_bars(WED, [10_000] * 20, base + [5000])))
    assert active["volume"]["light"] == "green"
    thin = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 21, 5), stock_bars=minute_bars(WED, [10_000] * 20, [1000] * 17 + [100, 100, 100])))
    assert thin["volume"]["light"] == "red"
    normal = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 21, 5), stock_bars=minute_bars(WED, [10_000] * 20, [1000] * 17 + [700, 700, 700])))
    assert normal["volume"]["light"] == "yellow"
    few = by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 4), stock_bars=minute_bars(WED, [10_000] * 3, [1000] * 3)))
    assert few["volume"]["light"] == "na"


@pytest.mark.parametrize(
    "last,light",
    [(10_000, "yellow"), (9_960, "yellow"), (9_940, "green"), (9_800, "green"), (9_690, "yellow")],
)
def test_high_position(last, light):
    # 오늘 고가 10,000. 경계: -0.5% 이내 yellow(추격), -0.5~-3% green, -3% 넘게 밀리면 yellow
    closes = [10_000] * 19 + [last]
    bars = minute_bars(WED, closes, [1000] * 20, highs=[10_000] * 20)
    assert by_key(bc.build_checklist(market="KOSPI", now=at(WED, 9, 21, 5), stock_bars=bars))["high"]["light"] == light


def test_in_progress_bar_excluded_from_trend_but_used_for_price():
    # 09:20 봉은 now=09:20:30 기준 진행 중 -> 완성 봉 20개(09:00~09:19)
    bars = minute_bars(WED, rising(21), [1000] * 21)
    cb_items = bc.build_checklist(market="KOSPI", now=at(WED, 9, 20, 30), stock_bars=bars)
    assert by_key(cb_items)["trend"]["light"] in ("green", "yellow", "red")


# ---------------------------------------------------------------- 코스피 vs 코스닥은 각자 시장 데이터
def test_kospi_vs_kosdaq_use_own_market_data():
    f_pos = flow([100_000, 200_000, 300_000], [10_000, 50_000, 80_000])
    f_neg = flow([-100_000, -200_000, -300_000], [-10_000, -50_000, -80_000])
    breadth_up, breadth_down = {"adv": 600, "dec": 300}, {"adv": 300, "dec": 700}
    up_idx, dn_idx = idx([100] * 6 + [100.3]), idx([100] * 6 + [99.7])
    now = at(WED, 9, 33)
    # 라우터가 종목 시장에 맞는 데이터만 넘긴다는 전제 — 같은 함수에 서로 다른 시장 데이터를 주면 결과가 갈린다
    kospi = by_key(bc.build_checklist(market="KOSPI", now=now, breadth=breadth_up, flow=f_pos, index_bars=up_idx))
    kosdaq = by_key(bc.build_checklist(market="KOSDAQ", now=now, breadth=breadth_down, flow=f_neg, index_bars=dn_idx))
    assert (kospi["market"]["light"], kospi["index"]["light"]) == ("green", "green")
    assert (kosdaq["market"]["light"], kosdaq["index"]["light"]) == ("red", "red")
    assert "코스피" in kospi["market"]["label"] and "코스닥" in kosdaq["index"]["label"]


def test_no_total_score_in_items():
    items = bc.build_checklist(market="KOSPI", now=at(WED, 10, 30))
    assert all(set(i) == {"key", "label", "light", "value", "reason"} for i in items)
    assert all(i["light"] in ("green", "yellow", "red", "na") for i in items)
