"""kt00018 보유 종목 파서 테스트 (Phase 5.141 2단계) — 순수 함수. 실응답 형태는 2026-08-27 실호출 고정값."""

from __future__ import annotations

from app.clients.kiwoom import parse_account_holdings

REAL = {
    "acnt_evlt_remn_indv_tot": [
        {
            "stk_cd": "A0167A0", "stk_nm": "SOL AI반도체TOP2플러스", "evltv_prft": "000000000000070",
            "prft_rt": "0.40", "pur_pric": "000000000017605", "rmnd_qty": "000000000000001",
            "cur_prc": "000000017675", "evlt_amt": "000000000017675", "pur_amt": "000000000017605",
        }
    ],
    "return_code": 0,
}


def test_real_shape():
    out = parse_account_holdings(REAL)
    assert out == [{"code": "0167A0", "name": "SOL AI반도체TOP2플러스", "qty": 1, "avg_price": 17605.0,
                    "cur_price": 17675.0, "pnl_pct": 0.40}]


def test_signed_strings_and_prefix():
    data = {"acnt_evlt_remn_indv_tot": [
        {"stk_cd": "A005930", "stk_nm": "삼성전자", "rmnd_qty": "000000000000010", "pur_pric": "000000070000",
         "cur_prc": "-000000067000", "prft_rt": "-4.29"},
        {"stk_cd": "000660", "stk_nm": "SK하이닉스", "rmnd_qty": "5", "pur_pric": "100000", "cur_prc": "+110000",
         "prft_rt": "+10.00"},
    ]}
    a, b = parse_account_holdings(data)
    assert a["code"] == "005930" and a["cur_price"] == 67000.0 and a["pnl_pct"] == -4.29 and a["qty"] == 10
    assert b["code"] == "000660" and b["cur_price"] == 110000.0 and b["pnl_pct"] == 10.0


def test_pnl_computed_when_missing_and_zero_qty_dropped():
    data = {"acnt_evlt_remn_indv_tot": [
        {"stk_cd": "A111111", "stk_nm": "a", "rmnd_qty": "3", "pur_pric": "1000", "cur_prc": "1030", "prft_rt": ""},
        {"stk_cd": "A222222", "stk_nm": "b", "rmnd_qty": "0", "pur_pric": "1000", "cur_prc": "1030", "prft_rt": "3"},
        {"stk_cd": "", "rmnd_qty": "1"},
    ]}
    out = parse_account_holdings(data)
    assert len(out) == 1 and out[0]["code"] == "111111" and round(out[0]["pnl_pct"], 2) == 3.0


def test_empty_responses():
    assert parse_account_holdings({}) == []
    assert parse_account_holdings({"acnt_evlt_remn_indv_tot": []}) == []
    assert parse_account_holdings(None) == []
