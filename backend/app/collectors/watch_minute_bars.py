"""모니터 관심 종목(watch_item) 1분봉 일별 적재 (PLAN.md Phase 5.155) — 연구용 표본 축적, 매매 입력 아님.

**목적**: 진입 전략 연구가 1분봉 표본 부족(ETF 3종목·60~108일)으로 막혔다. 모니터 관심 종목(최대 20개)의
1분봉을 매일 ``stock_intraday_bar``에 쌓아 표본을 늘린다.

**재사용(새 TR 로직 없음)**: ``market_minute_bars._collect_one``(ka10080 + ``parse_all_days`` + upsert)을
그대로 쓴다. 한 콜 900행(약 2.4거래일, 하루 382봉 09:00~15:35)이라 첫 페이지에 그날 전체가 들어온다.
DB에 이미 있는 일자까지 닿으면 1페이지로 끝나고, 새로 추가된 종목·공백이 있으면 ``cont-yn``/``next-key``로
최대 ``WATCH_MAX_PAGES``페이지(약 12거래일)까지 자동 소급한다.

**제외**: 0167A0(``stock_intraday_history``)·069500·229200(``market_minute_bars``)은 기존 잡이 담당.
**레이트리밋**: ``KiwoomClient``의 TR별 토큰버킷(1 req/s)이 종목 사이 간격을 보장한다(별도 sleep 없음).
**격리**: 종목 하나의 실패(키움 오류 등)는 로그 후 rollback하고 다음 종목으로. ``stocks`` 마스터에 없는
코드는 FK 위반이라 건너뛰고 로그만 남긴다. 휴장일(``is_krx_closed``)엔 키움을 부르지 않고 0행.

**스케줄**: scheduler.py 전용 크론(평일 15:50 / 16:20 보정). 18:00 본배치 제외. 15:50은 market_minute_bars
마지막 실행(15:40)·15:35 마감 봉 뒤이고 18:00 본배치·20:00 accumulation_screener와 겹치지 않는다.
"""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..clients.kiwoom import KiwoomClient
from ..krx_calendar import is_krx_closed
from ..models import Stock, StockIntradayBar, WatchItem
from .base import REGISTRY
from .market_minute_bars import ETF_CODES, _collect_one, _upsert, parse_all_days, to_rows

logger = logging.getLogger(__name__)

# 기존 잡이 이미 1분봉을 쌓는 코드(0167A0=stock_intraday_history, ETF=market_minute_bars)
EXCLUDED_CODES = frozenset({"0167A0", *ETF_CODES})
WATCH_MAX_PAGES = 5  # 평소 1페이지로 끝, 신규 종목·공백일 때만 최대 ~12거래일 소급


async def watch_target_codes(session: AsyncSession) -> tuple[list[str], list[str]]:
    """(적재 대상 코드, stocks 마스터에 없어 건너뛸 코드). 중복·제외 코드 제거, sort_order 순."""
    codes = (
        await session.execute(select(WatchItem.code).order_by(WatchItem.sort_order, WatchItem.code))
    ).scalars().all()
    uniq = [c for c in dict.fromkeys(codes) if c not in EXCLUDED_CODES]
    if not uniq:
        return [], []
    known = set((await session.execute(select(Stock.code).where(Stock.code.in_(uniq)))).scalars().all())
    return [c for c in uniq if c in known], [c for c in uniq if c not in known]


async def collect_watch_minute_bars(session: AsyncSession, target_date: dt.date) -> tuple[int, str | None]:
    """관심 종목 1분봉 upsert. 반환=(쓴 행 수 합, 메시지). 종목별 실패는 격리."""
    if is_krx_closed(target_date):
        return 0, "휴장일"
    codes, no_master = await watch_target_codes(session)
    for c in no_master:
        logger.warning("watch_minute_bars: %s stocks 마스터에 없어 건너뜀", c)
    if not codes:
        return 0, "대상 없음"
    total, failed = 0, []
    async with KiwoomClient() as client:
        for code in codes:
            try:
                n = await _collect_one(session, client, code, False, WATCH_MAX_PAGES)
                total += n
                logger.info("watch_minute_bars: %s %d행 upsert", code, n)
            except Exception as e:  # noqa: BLE001 - 종목 하나의 실패가 나머지에 번지지 않게
                failed.append(code)
                logger.warning("watch_minute_bars: %s 실패(무시): %s", code, e)
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001
                    pass
    msg_parts = []
    if failed:
        msg_parts.append("실패 " + ",".join(failed))
    if no_master:
        msg_parts.append("마스터 없음 " + ",".join(no_master))
    return total, (" / ".join(msg_parts) or None)


async def backfill_code(
    session: AsyncSession,
    client: KiwoomClient,
    code: str,
    since: dt.date,
    max_pages: int,
    dry_run: bool = False,
) -> dict:
    """한 종목을 ``since`` 일자까지(또는 키움이 더 안 줄 때까지) 거슬러 upsert — scripts/backfill_watch_minute_bars.py용.

    ``_collect_one``과 달리 DB 최신 일자에서 멈추지 않는다(과거 구멍도 채움). 멱등 upsert.
    dry_run이면 조회만 하고 쓰지 않는다. 반환: code/pages/rows/days/oldest/newest."""
    cont_yn, next_key = None, None
    rows_total, pages, days = 0, 0, set()
    oldest = newest = None
    for _ in range(max_pages):
        data, headers = await client.stock_minute_chart(code, "1", cont_yn=cont_yn, next_key=next_key)
        bars = parse_all_days(data, "ka10080")
        if not bars:
            break
        pages += 1
        rows = [r for r in to_rows(code, bars) if r["date"] >= since]
        if rows:
            if not dry_run:
                await _upsert(session, StockIntradayBar, rows)
            rows_total += len(rows)
            days.update(r["date"] for r in rows)
            lo, hi = min(r["date"] for r in rows), max(r["date"] for r in rows)
            oldest = lo if oldest is None else min(oldest, lo)
            newest = hi if newest is None else max(newest, hi)
        if min(b["date"] for b in bars) < since.strftime("%Y%m%d"):
            break  # 목표 일자 이전까지 도달
        if headers.get("cont-yn") != "Y" or not headers.get("next-key"):
            break  # 키움이 더 이상 과거를 주지 않음
        cont_yn, next_key = "Y", headers["next-key"]
    if not dry_run:
        await session.commit()
    return {"code": code, "pages": pages, "rows": rows_total, "days": len(days), "oldest": oldest, "newest": newest}


REGISTRY["watch_minute_bars"] = collect_watch_minute_bars
