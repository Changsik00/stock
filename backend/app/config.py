"""Application settings loaded from environment variables / .env.

Uses pydantic-settings so all config lives in one typed place. Fields map 1:1
to the environment variables documented in PLAN.md §5.4.
"""

from functools import lru_cache

from dotenv import find_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repo's .env lives at the repository root, but uvicorn is normally run
# from backend/. python-dotenv's find_dotenv() walks up from the CWD to
# locate it (same behavior main.py already relies on via load_dotenv()).
_ENV_FILE = find_dotenv(usecwd=True) or ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = (
        "postgresql+asyncpg://stock:stock@localhost:5433/stock"
    )

    # 키움증권 REST API
    kiwoom_app_key: str | None = None
    kiwoom_app_secret: str | None = None
    # KIWOOM_MOCK=1 → 모의투자 서버(mockapi.kiwoom.com) 사용. 기본값(0/미설정)은 실전
    # (api.kiwoom.com). PLAN.md §6 Phase 2-1 — 모의 앱키를 먼저 발급받아 검증하는 흐름.
    kiwoom_mock: bool = False

    # 한국투자증권(KIS) REST API
    kis_app_key: str | None = None
    kis_app_secret: str | None = None

    # 한국은행 ECOS API
    ecos_api_key: str | None = None

    # 기존 KRX Open API (시세)
    krx_openapi_key: str | None = None

    # data.krx.co.kr 무료 회원 로그인 (증권사 계좌 아님). 2026-02 KRX 데이터 포털 개편
    # 이후 pykrx(clients/pykrx_client.py)가 시장 수급을 크롤링하려면 필수 — 없으면
    # data.krx.co.kr의 모든 통계 JSON 엔드포인트가 익명 요청을 HTTP 400 "LOGOUT"으로 거부한다.
    krx_id: str | None = None
    krx_pw: str | None = None

    # Anthropic API (PLAN.md §5.90-2 내러티브 후보 제안). 키가 없으면 뉴스 수집만 하고
    # LLM 제안 생성은 건너뛴다(앱은 정상 동작).
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    # 2026-11-15(PLAN.md §5.108): API 키 경로는 기본 꺼짐 — 내러티브는 호스트의 Claude Code
    # 구독 경로(scripts/narrative_claude.py)로 생성한다. .env에 키가 남아 있어도 이 값이
    # true가 아니면 API를 호출하지 않는다(무효 키로 하루 3번 401이 나던 것을 막는다).
    narrative_api_llm_enabled: bool = False

    # 모니터 탭 알림 텔레그램 전송(Phase 5.141). 둘 다 있어야 전송하고, 없으면 앱 내 알림함만 쓴다.
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
