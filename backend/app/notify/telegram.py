"""텔레그램 봇 메시지 전송(Phase 5.141) — 모니터 탭 알림 전달 채널.

``TELEGRAM_BOT_TOKEN``/``TELEGRAM_CHAT_ID``가 둘 다 있어야 보낸다. 없으면 아무것도 하지 않고 False.
토큰은 URL에 들어가므로 로그에 URL·예외 원문을 남기지 않는다(httpx 예외 메시지에 URL이 포함됨) —
예외 클래스 이름과 HTTP 상태 코드만 기록한다. 타임아웃 5초.
"""

from __future__ import annotations

import logging

import httpx

from ..config import get_settings

logger = logging.getLogger(__name__)

# httpx는 INFO 레벨로 요청 URL 전체("POST https://api.telegram.org/bot<TOKEN>/sendMessage")를 로그에 남긴다.
# 토큰 노출을 막으려면 httpx 로거를 WARNING 이상으로 올려야 한다(테스트로 확인).
logging.getLogger("httpx").setLevel(logging.WARNING)

TIMEOUT_SEC = 5.0


async def send_telegram(text: str, *, transport: httpx.AsyncBaseTransport | None = None) -> bool:
    """메시지를 보낸다. 성공 True, 설정 없음/실패 False. ``transport``는 테스트 주입용(외부 소스 대체)."""
    s = get_settings()
    token, chat_id = s.telegram_bot_token, s.telegram_chat_id
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SEC, transport=transport) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text})
        if resp.status_code != 200:
            logger.warning("telegram 전송 실패: HTTP %s", resp.status_code)
            return False
        return True
    except Exception as e:  # noqa: BLE001 - 알림 전송 실패가 시세 루프를 막지 않는다. 메시지에 토큰 URL이 있을 수 있어 클래스명만.
        logger.warning("telegram 전송 실패: %s", type(e).__name__)
        return False
