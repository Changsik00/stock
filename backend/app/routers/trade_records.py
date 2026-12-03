"""GET /api/trade-records — 매매 탭 ③ 기록·성적(Phase 5.149). **읽기 전용**: 주문·상태 변경 없음.
자동매매 로그(auto_trade_log)와 직접매매 포지션(direct_position)을 읽어 `quant/trade_records`의 순수 함수로 합친다."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import AutoTradeLog, DirectPosition
from ..quant.auto_trade_performance import ENTRY_EVENT_TYPES, EXIT_EVENT_TYPES
from ..quant.auto_trade_rules import TARGET_NAME
from ..quant.trade_records import SCOPES, build_trade_records

router = APIRouter(prefix="/api/trade-records", tags=["trade-records"])


@router.get("")
async def get_trade_records(
    scope: str = Query("all"),
    limit: int = Query(100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if scope not in SCOPES:
        raise HTTPException(status_code=422, detail=f"scope는 {'/'.join(SCOPES)} 중 하나여야 합니다.")
    stmt = (
        select(
            AutoTradeLog.id, AutoTradeLog.ts, AutoTradeLog.event_type, AutoTradeLog.price,
            AutoTradeLog.code, AutoTradeLog.signal_snapshot, AutoTradeLog.reason,
        )
        .where(AutoTradeLog.event_type.in_(ENTRY_EVENT_TYPES | EXIT_EVENT_TYPES))
        .order_by(AutoTradeLog.ts)
    )
    # 기존 /api/auto-trade/performance와 같은 필터(가격 없는 행 제외)
    log_rows = [
        {
            "id": r.id, "ts": r.ts.isoformat(), "event_type": r.event_type, "price": float(r.price),
            "code": r.code, "signal_snapshot": r.signal_snapshot, "reason": r.reason,
        }
        for r in (await session.execute(stmt)).all()
        if r.price is not None
    ]
    pos_rows = (
        await session.execute(select(DirectPosition).where(DirectPosition.status == "closed").order_by(DirectPosition.exit_at))
    ).scalars().all()
    positions = [
        {
            "id": p.id, "code": p.code, "name": p.name, "qty": p.qty, "avg_price": float(p.avg_price),
            "entry_at": p.entry_at, "exit_at": p.exit_at,
            "exit_price": float(p.exit_price) if p.exit_price is not None else None,
            "exit_reason": p.exit_reason, "pnl": float(p.pnl) if p.pnl is not None else None, "status": p.status,
        }
        for p in pos_rows
    ]
    return build_trade_records(log_rows, positions, scope=scope, limit=limit, auto_name=TARGET_NAME)
