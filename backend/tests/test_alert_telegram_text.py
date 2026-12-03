"""텔레그램 알림 문구에 종류별 이모지를 붙여 한눈에 구분한다 (2026-12-03 사용자 요청 "메세지가 너무 비슷해 이모티콘으로 구분").
Phase 5.145: 활성 종류끼리만 서로 달라야 한다(폐지 종류는 과거 기록 표시용)."""

from __future__ import annotations

from app.quant.watch_alerts import ACTIVE_KINDS, KIND_EMOJI, KIND_LABELS, RETIRED_KINDS, telegram_text


def test_every_active_kind_has_distinct_emoji():
    emojis = [KIND_EMOJI[k] for k in ACTIVE_KINDS]
    assert len(set(emojis)) == len(emojis)  # 활성 종류마다 다른 이모지
    assert not set(RETIRED_KINDS) & set(ACTIVE_KINDS)
    assert all(k in KIND_EMOJI for k in list(KIND_LABELS))  # 폐지 종류도 과거 행 표시용 이모지는 있다


def test_user_emoji_sets():
    assert [KIND_EMOJI[k] for k in ("trend_up", "surge", "day_high", "holding_profit", "direct_buy")] == ["🚀", "🔥", "🌟", "🎉", "👍"]
    assert [KIND_EMOJI[k] for k in ("trend_down", "plunge", "day_low", "holding_loss")] == ["💥", "🚨", "💀", "⚠️"]


def test_text_starts_with_emoji_and_label_then_message():
    t = telegram_text("surge", "삼성전자 전일 대비 +3.1% 상승", source="모니터")
    first, second = t.split("\n", 1)
    assert first.startswith(KIND_EMOJI["surge"]) and "급등" in first and "모니터" in first
    assert second == "삼성전자 전일 대비 +3.1% 상승"


def test_headline_form_appends_source_to_first_line_only():
    msg = "🚀 삼성전자 · 상승 전환 13:29\n10분 +0.55% · 시가 대비 +1.2%"
    assert telegram_text("trend_up", msg, source="모니터", headline=True) == (
        "🚀 삼성전자 · 상승 전환 13:29 · 모니터\n10분 +0.55% · 시가 대비 +1.2%"
    )


def test_direct_trade_kinds_and_unknown_fallback():
    assert telegram_text("direct_buy", "x 1주 매수 체결", source="직접매매").startswith(KIND_EMOJI["direct_buy"])
    assert telegram_text("unknown_kind", "메시지", source="모니터").startswith("🔔")
