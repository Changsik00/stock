"""Phase 5.161 직접 매매 기본 청산 조건: 익절 +3% 고정 → 손절 -2% + (+3% 도달 후) 고점 대비 -1.5%.

2026-12-10 실사례: 삼성전자 1주(진입 184,400원, 손절 -2%/익절 +3%)가 갭상승 시가(190,500원, +3.31%)에서
익절 상한에 걸려 장 시작 직후 190,100원에 팔렸고, 이후 191,600원까지 올랐다.
판정 함수(decide_manual_exit)와 조건 분석은 실제 코드를 그대로 쓴다(순수 함수 — DB·키움·킬스위치 무관).

시간대 영향: 판정 자체는 시각과 무관하다. 주문 가능 시간(09:00:30~15:19:30) 밖에서는 run_exit_watch가
판정 결과가 '매도'여도 팔지 않고 미룰 뿐이며(기존 동작), 고점(peak_price)은 시간과 관계없이 갱신된다.
"""

from __future__ import annotations

from app.collectors.direct_trader import DEFAULT_RULES, analyze_direct_rules
from app.quant.exit_rules import decide_manual_exit, trigger_price

ENTRY = 184400.0
OLD_DEFAULT = [{"kind": "stop_loss_pct", "value": 2.0}, {"kind": "take_profit_pct", "value": 3.0}]


def _walk(rules, prices, peak=None):
    """가격 경로를 차례로 넣어 첫 매도 시점까지 판정한다. (매도 인덱스 또는 None, 마지막 고점, 사유)"""
    for i, px in enumerate(prices):
        d = decide_manual_exit(rules, ENTRY, peak, px)
        peak = d["new_peak_price"]
        if d["action"] == "exit":
            return i, peak, d["reason"]
    return None, peak, ""


def test_default_is_stop_plus_activated_trail_without_take_profit_cap():
    kinds = {r["kind"]: r for r in DEFAULT_RULES}
    assert kinds["stop_loss_pct"]["value"] == 2.0
    assert kinds["trail_pct"]["value"] == 1.5 and kinds["trail_pct"]["activate_pct"] == 3.0
    assert "take_profit_pct" not in kinds and "target_price" not in kinds


def test_default_rules_pass_analysis_without_errors():
    res = analyze_direct_rules(DEFAULT_RULES, ENTRY)
    assert res["errors"] == []


def test_old_default_sells_at_gap_up_open():
    """기존 기본값은 갭상승 시가에서 곧바로 매도된다(사례 재현)."""
    idx, _, reason = _walk(OLD_DEFAULT, [190500.0, 191600.0])
    assert idx == 0 and "익절 +3%" in reason


def test_default_holds_through_gap_up_and_trails_from_peak():
    # 갭상승 190,500 → 고점 191,600 → 189,000(고점 대비 -1.36%, 보유) → 188,700(-1.51%, 매도)
    path = [190500.0, 191600.0, 189000.0, 188700.0]
    idx, peak, reason = _walk(DEFAULT_RULES, path)
    assert idx == 3, reason
    assert peak == 191600.0
    assert "고점 대비 -1.5%" in reason
    # 발동가는 고점 기준 188,726원 — 실제 기존 매도가(190,100원)보다 낮을 수 있다는 트레이드오프도 고정해 둔다.
    trail = next(r for r in DEFAULT_RULES if r["kind"] == "trail_pct")
    assert trigger_price(trail, ENTRY, 191600.0) == 188726


def test_default_trail_inactive_below_activation_and_stop_still_works():
    # +3%(189,932원)에 닿기 전에는 고점 대비 하락으로 팔지 않는다: 고점 187,000 → 184,000(고점 대비 -1.6%)이어도 미작동
    idx, _, _ = _walk(DEFAULT_RULES, [187000.0, 184000.0, 181000.0])
    assert idx is None
    # 손절 -2%(180,712원) 이하면 매도
    idx, _, reason = _walk(DEFAULT_RULES, [187000.0, 180700.0])
    assert idx == 1 and "손절 -2%" in reason
