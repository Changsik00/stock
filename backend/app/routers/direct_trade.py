"""GET/POST/PUT /api/direct-trade/* — 직접 매매(모니터 종목) (Phase 5.142 2단계, **실주문 경로**).

로직은 ``collectors/direct_trader.py``에 있고 이 라우터는 요청 검증·응답 변환만 한다. 자동매매(0167A0)와 완전히 분리돼 있다
(자동매매 상태·킬스위치·``_position_lock`` 미사용 — 모듈 docstring 참고).

- ``GET /state``: 스위치·주문 시간대·한도·쓸 수 있는 돈·보유 포지션·최근 기록.
- ``PUT /limits {max_order_krw, daily_buy_krw}``: 1건·하루 한도 설정(Phase 5.151).
- ``POST /toggle {enabled}``: 직접 매매 스위치(기본 꺼짐, 자동으로 켜지 않는다).
- ``POST /buy``: ``acknowledge`` 없이 부르면 **주문 없이 미리보기만** 돌려주고(200 ``{"preview": ...}``), ``acknowledge: true``면 주문한다.
- ``POST /sell``: 같은 미리보기/실행 패턴. 스위치와 무관하게 허용(팔기는 막지 않음), 주문 시간대는 지킨다.
- ``PUT /positions/{id}/rules``: 보유 포지션 청산 조건 수정.
- ``POST /rules/analyze``: 청산 조건 분석(주문 없음, 시세 캐시만 사용).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..collectors import direct_trader as dt_mod
from ..db import get_session
from .auto_trade import ExitRuleIn, _recent_range_stats, _rules_payload
from .trade_checklist import schedule_snapshot

router = APIRouter(prefix="/api/direct-trade", tags=["direct-trade"])


class ToggleBody(BaseModel):
    enabled: bool


class BuyBody(BaseModel):
    code: str
    qty: int | None = None
    amount: int | None = None
    max: bool = False  # 최대 매수 — qty·amount와 배타
    price_mode: Literal["best", "limit"] = "best"
    limit_price: int | None = None
    rules: list[ExitRuleIn] | None = None
    acknowledge: bool = False


class LimitsBody(BaseModel):
    max_order_krw: int
    daily_buy_krw: int


class SellBody(BaseModel):
    position_id: int
    acknowledge: bool = False


class RulesBody(BaseModel):
    rules: list[ExitRuleIn]
    acknowledge: bool = False


class AnalyzeBody(BaseModel):
    code: str | None = None
    rules: list[ExitRuleIn]
    entry_price: float | None = None
    peak: float | None = None


def _raise(e: dt_mod.DirectTradeError) -> None:
    raise HTTPException(status_code=e.status_code, detail=e.message) from e


@router.get("/state")
async def get_direct_state(session: AsyncSession = Depends(get_session)) -> dict:
    return await dt_mod.build_state(session)


@router.post("/toggle")
async def toggle_direct(body: ToggleBody, session: AsyncSession = Depends(get_session)) -> dict:
    await dt_mod.set_enabled(session, body.enabled)
    return {"enabled": await dt_mod.get_enabled(session)}


@router.put("/limits")
async def put_direct_limits(body: LimitsBody, session: AsyncSession = Depends(get_session)) -> dict:
    """수동매매 한도 설정(1건·하루, 절대 상한 100만원). 스위치·포지션은 건드리지 않는다."""
    try:
        return await dt_mod.set_limits(session, body.max_order_krw, body.daily_buy_krw)
    except dt_mod.DirectTradeError as e:
        _raise(e)


@router.post("/buy")
async def buy_direct(body: BuyBody, session: AsyncSession = Depends(get_session)) -> dict:
    req = dt_mod.BuyRequest(
        code=body.code,
        qty=body.qty,
        amount=body.amount,
        max=body.max,
        price_mode=body.price_mode,
        limit_price=body.limit_price,
        rules=_rules_payload(body.rules),
    )
    try:
        result = await dt_mod.buy(session, req, execute=body.acknowledge)
    except dt_mod.DirectTradeError as e:
        _raise(e)
    # Phase 5.149B — 실제 체결된 주문이면 그 시점 매수 환경 체크리스트를 기록(실패해도 주문 응답에 영향 없음).
    if body.acknowledge and result.get("outcome") in ("full", "partial"):
        schedule_snapshot(req.code.strip(), "direct", result.get("position_id"))  # 백그라운드 — 주문 응답을 늦추지 않는다
    return result


@router.post("/sell")
async def sell_direct(body: SellBody, session: AsyncSession = Depends(get_session)) -> dict:
    try:
        if not body.acknowledge:
            _, preview = await dt_mod.plan_sell(session, body.position_id, dt_mod._now())
            return {"preview": preview}
        return await dt_mod.manual_sell(session, body.position_id)
    except dt_mod.DirectTradeError as e:
        _raise(e)


@router.put("/positions/{position_id}/rules")
async def put_position_rules(position_id: int, body: RulesBody, session: AsyncSession = Depends(get_session)) -> dict:
    try:
        return await dt_mod.update_rules(session, position_id, _rules_payload(body.rules), body.acknowledge)
    except dt_mod.DirectTradeError as e:
        _raise(e)


@router.post("/rules/analyze")
async def analyze_direct_rules(body: AnalyzeBody, session: AsyncSession = Depends(get_session)) -> dict:
    """청산 조건 분석(순수 분석, 키움 호출·주문 없음). 기준가는 모니터 시세 캐시(없으면 null)."""
    code = (body.code or "").strip()
    ref = dt_mod._cached_price(code) if code else None
    stats = await _recent_range_stats(session, code) if code else None
    res = dt_mod.analyze_direct_rules(
        _rules_payload(body.rules), ref, entry_price=body.entry_price, peak=body.peak, stats=stats
    )
    res["reference_price"] = ref
    return res
