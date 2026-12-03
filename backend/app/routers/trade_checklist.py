"""GET /api/trade-checklist/{code} — 수동매매 '매수 환경 체크리스트' (Phase 5.149B).

항목별 신호등만 돌려주고 총점은 없다(``quant/buy_checklist.py`` docstring 참고). 참고용 · 수익 연관성 검증 안 됨.
데이터 출처: 등락 종목수(markets._warm_breadth_live 60초 캐시) · 시장 수급(intraday_sample, DB) · 지수 1분봉
(index_intraday_bar, 5분 주기 적재 — 코스피 001/코스닥 101) · 종목 1분봉(stocks._warm_stock_intraday 60초 캐시,
모니터 종목이면 모니터가 이미 채운 캐시를 그대로 쓰므로 추가 키움 호출이 없다. 캐시 TTL 60초 + 프런트 30초 갱신이라
종목당 키움 호출은 분당 1회 이하).

``record_snapshot``은 주문 성공 직후 그 시점 항목을 ``buy_checklist_snapshot``에 남긴다 — **어떤 실패도 주문 결과에
영향을 주지 않는다**(자체 세션 + 타임아웃 + 예외 삼킴).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..collectors import intraday_snapshot
from ..db import async_session_factory, get_session
from ..freshness import KST, is_trading_day
from ..models import BuyChecklistSnapshot, IndexIntradayBar, Stock
from ..quant.buy_checklist import NOTE, SESSION_START, build_checklist
from . import markets as markets_router
from . import stocks as stocks_router

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/trade-checklist", tags=["trade-checklist"])

SNAPSHOT_TIMEOUT_SEC = 8.0  # 기록이 주문 응답을 오래 붙잡지 않도록
_INDEX_CODE = {"KOSPI": "001", "KOSDAQ": "101"}
_FETCH_TIMEOUT_SEC = 10.0


def _now() -> dt.datetime:
    return dt.datetime.now(KST)


def _parse_iso(raw: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


async def _index_bars(session: AsyncSession, market: str, today: dt.date) -> list[dict]:
    rows = (
        await session.execute(
            select(IndexIntradayBar.time, IndexIntradayBar.open, IndexIntradayBar.close)
            .where(IndexIntradayBar.code == _INDEX_CODE[market], IndexIntradayBar.date == today)
            .order_by(IndexIntradayBar.time)
        )
    ).all()
    return [{"time": t, "open": float(o) if o is not None else None, "close": float(c)} for t, o, c in rows if c is not None]


async def build_payload(session: AsyncSession, code: str, now: dt.datetime | None = None) -> dict:
    """체크리스트 payload 조립. 소스 하나가 실패해도 그 항목만 na가 된다(예외를 밖으로 내지 않음). 종목이 없으면 404."""
    now = now or _now()
    stock = await session.get(Stock, code)
    if stock is None:
        raise HTTPException(404, f"종목을 찾을 수 없습니다: {code}")
    market = "KOSDAQ" if (stock.market or "").upper() == "KOSDAQ" else "KOSPI"
    mkey = market.lower()
    today = now.date()
    notes: list[str] = []

    breadth = flow = index_bars = stock_bars = bars_as_of = None
    try:
        payload = await markets_router._warm_breadth_live(session)
        # 장 밖(마감 후·개장 전)에는 캐시가 전 거래일 값이라 '지금' 판단 근거가 아니다 — 제외한다.
        if payload.get("market_closed"):
            notes.append("장 시간이 아니어서 등락 종목수는 제외(전 거래일 값)")
        else:
            breadth = payload.get(mkey)
    except Exception as e:  # noqa: BLE001 - 소스 장애는 해당 항목 na
        notes.append(f"등락 종목수 조회 실패: {str(e)[:80]}")
    try:
        series = await intraday_snapshot.get_flow_series(session, days=1)
        flow = series["series"][mkey]
    except Exception as e:  # noqa: BLE001
        notes.append(f"시장 수급 조회 실패: {str(e)[:80]}")
    try:
        index_bars = await _index_bars(session, market, today)
    except Exception as e:  # noqa: BLE001
        notes.append(f"지수 분봉 조회 실패: {str(e)[:80]}")
    if is_trading_day(today) and now.time() >= SESSION_START:
        try:
            data = await asyncio.wait_for(stocks_router._warm_stock_intraday(code, 1), _FETCH_TIMEOUT_SEC)
            stock_bars = data.get("bars") or []
            bars_as_of = _parse_iso(data.get("cached_at"))
        except Exception as e:  # noqa: BLE001 - HTTPException(502) 포함
            notes.append(f"1분봉 조회 실패: {str(getattr(e, 'detail', e))[:80]}")

    items = build_checklist(
        market=market, now=now, breadth=breadth, flow=flow, index_bars=index_bars,
        stock_bars=stock_bars, bars_as_of=bars_as_of,
    )
    return {
        "code": code, "name": stock.name, "market": market, "asof": now.isoformat(),
        "items": items, "note": NOTE, **({"source_errors": notes} if notes else {}),
    }


@router.get("/{code}")
async def get_trade_checklist(code: str, session: AsyncSession = Depends(get_session)) -> dict:
    return await build_payload(session, code.strip())


async def record_snapshot(code: str, source: str, ref_id: int | None = None, now: dt.datetime | None = None) -> None:
    """주문 성공 시점의 체크리스트를 저장한다. 실패해도 예외를 던지지 않는다(경고 로그만) — 주문을 막지 않는다."""
    try:
        async def _run() -> None:
            async with async_session_factory() as s:
                payload = await build_payload(s, code, now)
                s.add(BuyChecklistSnapshot(code=code, source=source, ref_id=ref_id, items=payload["items"]))
                await s.commit()

        await asyncio.wait_for(_run(), SNAPSHOT_TIMEOUT_SEC)
    except Exception as e:  # noqa: BLE001 - CancelledError는 BaseException이라 그대로 전파된다
        logger.warning("매수 환경 체크리스트 기록 실패(주문은 정상) code=%s source=%s: %r", code, source, e)


_pending: set[asyncio.Task] = set()


def schedule_snapshot(code: str, source: str, ref_id: int | None = None) -> None:
    """백그라운드로 기록한다 — 호출부가 락(자동매매 ``_position_lock``)을 쥔 채 최대 수 초를 기다리지 않도록."""
    task = asyncio.create_task(record_snapshot(code, source, ref_id))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def drain() -> None:
    """진행 중인 백그라운드 기록을 기다린다(테스트용)."""
    if _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
