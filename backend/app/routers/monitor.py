"""모니터 탭 API (PLAN.md Phase 5.141 1단계 — 표시·알림만, 주문 없음).

- ``GET/POST /api/monitor/watchlist``, ``PATCH/DELETE /api/monitor/watchlist/{code}``: 관심 종목(최대 20).
  시세는 ``collectors/watch_monitor``의 인메모리 캐시(10초 루프가 채움)를 합쳐 돌려준다 — 이 라우터는 키움을 부르지 않는다.
- ``GET /api/monitor/alerts``, ``POST /api/monitor/alerts/read``: 알림함.
- 종목 검색은 기존 ``GET /api/stocks/search``를 그대로 쓴다(중복 엔드포인트를 만들지 않는다).
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..collectors import watch_monitor
from ..db import get_session
from ..freshness import KST, LIVE_LOOPS, judge_live
from ..models import AlertEvent, Stock, WatchItem

router = APIRouter(prefix="/api/monitor", tags=["monitor"])

_LOOP = next(l for l in LIVE_LOOPS if l.key == "watch_monitor")


class WatchAdd(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class WatchPatch(BaseModel):
    target_up: float | None = Field(default=None, gt=0)
    target_down: float | None = Field(default=None, gt=0)
    sort_order: int | None = None


class AlertsRead(BaseModel):
    ids: list[int] | None = None
    all: bool = False


def _num(v) -> float | None:
    return float(v) if v is not None else None


def _quote_time(cntr_tm: str | None) -> str | None:
    if cntr_tm and len(cntr_tm) >= 6:
        return f"{cntr_tm[0:2]}:{cntr_tm[2:4]}:{cntr_tm[4:6]}"
    return None


def _item_view(it: WatchItem, q: dict | None, stale: bool) -> dict:
    q = q or {}
    return {
        "code": it.code,
        "name": it.name,
        "market": it.market,
        "sort_order": it.sort_order,
        "target_up": _num(it.target_up),
        "target_down": _num(it.target_down),
        "price": q.get("price"),
        "flu_rt": q.get("flu_rt"),
        "change": q.get("change"),
        "change_5m_pct": q.get("change_5m"),
        "trde_prica": q.get("trde_prica"),  # 백만원 — 화면에서 억으로 변환
        "cntr_str": q.get("cntr_str"),
        "high": q.get("high"),
        "low": q.get("low"),
        "upl": q.get("upl"),
        "lst": q.get("lst"),
        "quote_time": _quote_time(q.get("cntr_tm")),
        "stale": stale or not q,
    }


def _alert_view(a: AlertEvent) -> dict:
    return {
        "id": a.id,
        "ts": a.ts.astimezone(KST).isoformat() if a.ts else None,
        "code": a.code,
        "name": a.name,
        "kind": a.kind,
        "message": a.message,
        "price": _num(a.price),
        "read": a.read,
    }


@router.get("/watchlist")
async def get_watchlist(session: AsyncSession = Depends(get_session)):
    items = (
        await session.execute(select(WatchItem).order_by(WatchItem.sort_order, WatchItem.created_at))
    ).scalars().all()
    quotes, fetched_at = watch_monitor.get_cache()
    now = dt.datetime.now(KST)
    status = judge_live(_LOOP, now, fetched_at)
    stale = status != "ok"
    return {
        "items": [_item_view(i, quotes.get(i.code), stale) for i in items],
        "count": len(items),
        "max": watch_monitor.MAX_WATCH_ITEMS,
        "fetched_at": fetched_at.astimezone(KST).isoformat() if fetched_at else None,
        "market_open": watch_monitor.in_session(now),
        "interval_sec": _LOOP.interval_sec,
    }


@router.post("/watchlist", status_code=201)
async def add_watch(body: WatchAdd, session: AsyncSession = Depends(get_session)):
    code = body.code.strip()
    stock = await session.get(Stock, code)
    if stock is None:
        raise HTTPException(404, "종목 마스터에 없는 코드입니다")
    if await session.get(WatchItem, code) is not None:
        raise HTTPException(409, "이미 관심 종목에 있습니다")
    count, max_order = (
        await session.execute(select(func.count(), func.coalesce(func.max(WatchItem.sort_order), -1)))
    ).one()
    if count >= watch_monitor.MAX_WATCH_ITEMS:
        raise HTTPException(409, f"관심 종목은 최대 {watch_monitor.MAX_WATCH_ITEMS}개입니다")
    it = WatchItem(code=code, name=stock.name, market=stock.market, sort_order=max_order + 1)
    session.add(it)
    await session.commit()
    return _item_view(it, None, True)


@router.patch("/watchlist/{code}")
async def patch_watch(code: str, body: WatchPatch, session: AsyncSession = Depends(get_session)):
    it = await session.get(WatchItem, code)
    if it is None:
        raise HTTPException(404, "관심 종목에 없습니다")
    sent = body.model_fields_set  # 명시적으로 보낸 필드만 반영 — null은 해제
    if "target_up" in sent:
        it.target_up = body.target_up
    if "target_down" in sent:
        it.target_down = body.target_down
    if "sort_order" in sent and body.sort_order is not None:
        it.sort_order = body.sort_order
    await session.commit()
    await session.refresh(it)
    quotes, _ = watch_monitor.get_cache()
    return _item_view(it, quotes.get(code), False)


@router.delete("/watchlist/{code}", status_code=204)
async def delete_watch(code: str, session: AsyncSession = Depends(get_session)):
    it = await session.get(WatchItem, code)
    if it is None:
        raise HTTPException(404, "관심 종목에 없습니다")
    await session.delete(it)
    await session.commit()
    watch_monitor._QUOTES.pop(code, None)
    watch_monitor._STATES.pop(code, None)


@router.get("/alerts")
async def get_alerts(
    since_id: int | None = Query(None, ge=0),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(AlertEvent).order_by(AlertEvent.id.desc()).limit(limit)
    if since_id is not None:
        stmt = stmt.where(AlertEvent.id > since_id)
    rows = (await session.execute(stmt)).scalars().all()
    unread = (
        await session.execute(select(func.count()).select_from(AlertEvent).where(AlertEvent.read.is_(False)))
    ).scalar_one()
    return {"items": [_alert_view(a) for a in rows], "unread_count": unread}


@router.post("/alerts/read")
async def mark_alerts_read(body: AlertsRead, session: AsyncSession = Depends(get_session)):
    if not body.all and not body.ids:
        raise HTTPException(422, "ids 또는 all=true가 필요합니다")
    stmt = update(AlertEvent).where(AlertEvent.read.is_(False))
    if not body.all:
        stmt = stmt.where(AlertEvent.id.in_(body.ids))
    res = await session.execute(stmt.values(read=True))
    await session.commit()
    return {"updated": res.rowcount}
