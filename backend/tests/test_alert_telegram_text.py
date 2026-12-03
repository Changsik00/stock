"""텔레그램 알림 문구에 종류별 이모지를 붙여 한눈에 구분한다 (2026-12-03 사용자 요청 "메세지가 너무 비슷해 이모티콘으로 구분")."""

from __future__ import annotations

from app.quant.watch_alerts import KIND_EMOJI, KIND_LABELS, telegram_text

ALL_KINDS = list(KIND_LABELS) + ["direct_buy", "direct_sell", "direct_fail"]


def test_every_kind_has_distinct_emoji():
    emojis = [KIND_EMOJI[k] for k in ALL_KINDS]
    assert len(set(emojis)) == len(emojis)  # 종류마다 다른 이모지


def test_text_starts_with_emoji_and_label_then_message():
    t = telegram_text("volume_spike", "삼성전자 1분 거래량 급증 3.0배", source="모니터")
    first, second = t.split("\n", 1)
    assert first.startswith(KIND_EMOJI["volume_spike"]) and "거래량 급증" in first and "모니터" in first
    assert second == "삼성전자 1분 거래량 급증 3.0배"


def test_direct_trade_kinds_and_unknown_fallback():
    assert telegram_text("direct_buy", "x 1주 매수 체결", source="직접매매").startswith(KIND_EMOJI["direct_buy"])
    assert telegram_text("unknown_kind", "메시지", source="모니터").startswith("🔔")
