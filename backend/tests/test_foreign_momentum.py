"""quant/foreign_momentum 순수 함수 테스트 (PLAN.md Phase 5.137). DB·시계 없음."""

from __future__ import annotations

import datetime as dt

from app.market_hours import KST
from app.quant import foreign_momentum as fm

D = dt.date(2026, 12, 1)


def T(hh, mm, ss=0):
    return dt.datetime.combine(D, dt.time(hh, mm, ss), tzinfo=KST)


def test_since_open_excludes_opening_lump():
    # 09:01 첫 표본이 이미 -289,300(시가 동시호가 포함)
    pts = [(T(9, 1), -289300.0), (T(9, 7), -174100.0), (T(9, 21), -195500.0)]
    r = fm.summarize(pts)
    assert r["open_value"] == -289300.0 and r["cum"] == -195500.0
    assert r["since_open"] == -195500.0 - -289300.0 == 93800.0
    assert r["delta_since_first"] == r["since_open"]
    assert r["last_time"] == "09:21"


def test_delta_picks_latest_sample_at_or_before_cutoff():
    pts = [(T(9, 1), 0.0), (T(9, 5), 100.0), (T(9, 11), 300.0), (T(9, 15), 500.0), (T(9, 21), 900.0)]
    # 10분: cutoff 09:11 → 정확히 09:11 표본(300) 포함
    assert fm.delta_over(pts, 10) == 600.0
    pts2 = [(T(9, 1), 0.0), (T(9, 5), 100.0), (T(9, 12), 300.0), (T(9, 21), 900.0)]
    # cutoff 09:11 → 09:05 표본(100)
    assert fm.delta_over(pts2, 10) == 800.0


def test_delta_none_when_history_too_short():
    pts = [(T(9, 1), 0.0), (T(9, 10), 100.0), (T(9, 25), 400.0)]
    assert fm.delta_over(pts, 30) is None  # 09:25-30=08:55 이전 표본 없음
    assert fm.delta_over(pts, 10) == 300.0  # 09:15 이전 → 09:10
    r = fm.summarize(pts)
    assert r["delta_30m"] is None and r["per_min"] is None and r["state"] == "insufficient"
    assert r["delta_since_first"] == 400.0


def test_bucket_alignment_and_first_bucket_start_rule():
    pts = [(T(9, 1), -289300.0), (T(9, 4), -280000.0), (T(9, 7), -174100.0), (T(9, 12), -195500.0)]
    b = fm.build_buckets(pts)
    assert [x["start"] for x in b] == ["09:00", "09:05", "09:10"]
    # 첫 버킷 시작값 = 첫 표본(시가 동시호가 제외): value_at(09:05)=-280000 - (-289300)
    assert b[0]["delta"] == 9300.0
    assert b[1]["delta"] == -174100.0 - -280000.0
    assert b[2]["delta"] == -195500.0 - -174100.0


def test_partial_last_bucket_and_boundary():
    pts = [(T(9, 1), 0.0), (T(9, 8), 50.0)]
    b = fm.build_buckets(pts)
    assert [(x["start"], x["partial"]) for x in b] == [("09:00", False), ("09:05", True)]
    assert b[1]["delta"] == 50.0 - 0.0
    # 마지막 표본이 정확히 09:10이면 09:05~09:10 버킷이 완결
    b2 = fm.build_buckets([(T(9, 1), 0.0), (T(9, 10), 80.0)])
    assert [(x["start"], x["partial"]) for x in b2] == [("09:00", False), ("09:05", False)]


def test_state_thresholds_including_boundary():
    assert fm.NEUTRAL_BAND_MILLION == 10000
    assert fm.classify(10000.0) == "buying"
    assert fm.classify(9999.9) == "neutral"
    assert fm.classify(-10000.0) == "selling"
    assert fm.classify(-9999.9) == "neutral"
    assert fm.classify(0.0) == "neutral"
    assert fm.classify(None) == "insufficient"


def test_futures_sparse_samples():
    # 약 7분 간격 표본
    pts = [(T(9, 3), -50000.0), (T(9, 10), -48000.0), (T(9, 17), -44000.0), (T(9, 24), -40000.0), (T(9, 31), -30000.0), (T(9, 38), -20000.0)]
    r = fm.summarize(pts)
    # 30분: cutoff 09:08 → 09:03 표본(-50000) → +30000 → buying
    assert r["delta_30m"] == 30000.0 and r["state"] == "buying"
    assert r["per_min"] == 1000.0
    # 10분: cutoff 09:28 → 09:24 표본(-40000)
    assert r["delta_10m"] == 20000.0
    assert len(r["buckets"]) == 8  # 09:00~09:40 직전, 마지막(09:35) 버킷 partial
    assert r["buckets"][-1]["partial"] is True
    assert fm.summarize([]) is None
