"""텔레그램 전송 테스트 (Phase 5.141) — 외부 소스(텔레그램 API)만 httpx 가짜 transport로 대체."""

from __future__ import annotations

import json
import logging

import httpx

from app.config import get_settings
from app.notify.telegram import send_telegram

TOKEN = "123456:SECRET-TOKEN-XYZ"


def _env(monkeypatch, token, chat):
    s = get_settings()
    monkeypatch.setattr(s, "telegram_bot_token", token)
    monkeypatch.setattr(s, "telegram_chat_id", chat)


def _transport(calls, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"ok": status == 200})

    return httpx.MockTransport(handler)


async def test_missing_env_no_http_call(monkeypatch):
    calls: list = []
    for token, chat in [(None, None), (TOKEN, None), (None, "42"), ("", "42")]:
        _env(monkeypatch, token, chat)
        assert await send_telegram("hi", transport=_transport(calls)) is False
    assert calls == []


async def test_sends_text_to_bot_api(monkeypatch):
    _env(monkeypatch, TOKEN, "42")
    calls: list = []
    assert await send_telegram("[모니터] 테스트 알림", transport=_transport(calls)) is True
    assert len(calls) == 1
    req = calls[0]
    assert str(req.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert json.loads(req.content) == {"chat_id": "42", "text": "[모니터] 테스트 알림"}


async def test_failure_returns_false_and_token_never_logged(monkeypatch, caplog):
    _env(monkeypatch, TOKEN, "42")
    caplog.set_level(logging.DEBUG)
    calls: list = []
    assert await send_telegram("x", transport=_transport(calls, status=401)) is False

    def boom(request):
        raise httpx.ConnectError(f"cannot connect {request.url}")  # 예외 메시지에 토큰 URL이 실려도

    assert await send_telegram("x", transport=httpx.MockTransport(boom)) is False
    assert caplog.records, "실패 로그가 남아야 한다"
    assert TOKEN not in caplog.text and "SECRET" not in caplog.text
