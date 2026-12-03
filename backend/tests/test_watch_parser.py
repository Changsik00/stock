"""ka10095 파서 테스트 (Phase 5.141) — 2026-12-03 실호출 응답 모양."""

from __future__ import annotations

from app.clients.kiwoom import TR_RESOURCE_URL, parse_watch_quotes

ROW = {
    "stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "+199200", "base_pric": "195500",
    "pred_pre": "+3700", "flu_rt": "+1.89", "trde_qty": "12345678", "trde_prica": "1214942",
    "cntr_str": "143.80", "open_pric": "+196000", "high_pric": "+201000", "low_pric": "-194500",
    "upl_pric": "+254000", "lst_pric": "-136900", "cntr_tm": "112633", "dt": "20261203",
}


def test_tr_registered():
    assert TR_RESOURCE_URL["ka10095"] == "/api/dostk/stkinfo"


def test_parse_strips_price_sign_keeps_rate_sign():
    [r] = parse_watch_quotes({"atn_stk_infr": [ROW]})
    assert r["price"] == 199200.0 and r["base_price"] == 195500.0
    assert r["low"] == 194500.0 and r["lst"] == 136900.0  # 가격의 -는 방향 표시일 뿐
    assert r["flu_rt"] == 1.89 and r["change"] == 3700.0
    assert r["volume"] == 12345678 and r["trde_prica"] == 1214942.0 and r["cntr_str"] == 143.8
    assert r["cntr_tm"] == "112633" and r["date"] == "20261203" and r["name"] == "삼성전자"


def test_negative_rate_and_fall_price():
    row = {**ROW, "cur_prc": "-190000", "flu_rt": "-2.81", "pred_pre": "-5500"}
    [r] = parse_watch_quotes({"atn_stk_infr": [row]})
    assert r["price"] == 190000.0 and r["flu_rt"] == -2.81 and r["change"] == -5500.0


def test_empty_strings_become_none_and_rows_without_price_dropped():
    row = {**ROW, "trde_prica": "", "cntr_str": " ", "upl_pric": None}
    bad = {**ROW, "stk_cd": "000660", "cur_prc": ""}
    out = parse_watch_quotes({"atn_stk_infr": [row, bad]})
    assert len(out) == 1
    assert out[0]["trde_prica"] is None and out[0]["cntr_str"] is None and out[0]["upl"] is None


def test_missing_list_is_empty():
    assert parse_watch_quotes({}) == [] and parse_watch_quotes({"atn_stk_infr": None}) == []
