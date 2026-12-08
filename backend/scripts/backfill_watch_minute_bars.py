"""모니터 관심 종목 1분봉 과거 소급 적재 (PLAN.md Phase 5.155).

ka10080 ``cont-yn``/``next-key`` 연속조회로 한 페이지(900행 ≈ 2.4거래일)씩 거슬러 올라가며
``stock_intraday_bar``에 멱등 upsert한다(market_minute_bars 실측: 069500은 40페이지로 2026-06-19까지 도달).
키움이 더 이상 과거를 안 주면 거기서 멈추고 도달 일자를 출력한다. 레이트리밋은 KiwoomClient(1 req/s)가 지킨다.

**장 마감 후(15:50 이후)에 실행** — 장중이면 진행 중 봉이 부분 값으로 들어가지만 다음 실행이 덮어쓴다.

Usage:
    python -m scripts.backfill_watch_minute_bars --dry-run                  # watch_item 전체, 조회만
    python -m scripts.backfill_watch_minute_bars --days 120                 # watch_item 전체, 120일
    python -m scripts.backfill_watch_minute_bars --codes 005930,000660 --days 60
"""

import argparse
import asyncio
import datetime as dt
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("backfill_watch_minute_bars")

from sqlalchemy import select  # noqa: E402

from app.clients.kiwoom import KiwoomClient  # noqa: E402
from app.collectors.watch_minute_bars import backfill_code, watch_target_codes  # noqa: E402
from app.db import async_session_factory  # noqa: E402
from app.models import Stock  # noqa: E402

PAGE_TRADING_DAYS = 2.4  # 한 페이지가 덮는 거래일 수(실측)


async def run(codes: list[str] | None, days: int, dry_run: bool) -> None:
    since = dt.date.today() - dt.timedelta(days=days)
    max_pages = int(days * 5 / 7 / PAGE_TRADING_DAYS) + 5  # 달력일 -> 거래일 -> 페이지 + 여유
    async with async_session_factory() as session:
        if codes is None:
            codes, no_master = await watch_target_codes(session)
            if no_master:
                logger.warning("stocks 마스터에 없어 건너뜀: %s", ",".join(no_master))
        else:
            known = set((await session.execute(select(Stock.code).where(Stock.code.in_(codes)))).scalars().all())
            for c in codes:
                if c not in known:
                    logger.warning("%s stocks 마스터에 없어 건너뜀", c)
            codes = [c for c in codes if c in known]
        logger.info("대상 %d종목 %s, since=%s, max_pages=%d, dry_run=%s", len(codes), codes, since, max_pages, dry_run)
        async with KiwoomClient() as client:
            for code in codes:
                try:
                    r = await backfill_code(session, client, code, since, max_pages, dry_run)
                    logger.info("%s: %s", code, r)
                except Exception as e:  # noqa: BLE001 - 종목 하나의 실패가 나머지를 막지 않게
                    logger.error("%s 실패(건너뜀): %s", code, e)
                    await session.rollback()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codes", type=str, default=None, help="쉼표 구분 종목코드(기본: watch_item 전체, 기존 잡 담당 코드 제외)")
    parser.add_argument("--days", type=int, default=120, help="거슬러 올라갈 달력일 수(기본 120)")
    parser.add_argument("--dry-run", action="store_true", help="조회만 하고 DB에 쓰지 않는다")
    args = parser.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else None
    asyncio.run(run(codes, args.days, args.dry_run))


if __name__ == "__main__":
    main()
