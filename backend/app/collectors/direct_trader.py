"""직접 매매(모니터 종목) — 매수 · 종목별 포지션 · 손절/익절 감시 (Phase 5.142 2단계, **실주문 경로**).

모니터 관심 종목(``WatchItem``)을 사용자가 매매 탭에서 골라 직접 사고, 그 포지션을 사용자 청산 조건
(``quant/exit_rules``의 기존 수동 조건 모델·판정 ``decide_manual_exit``)으로 감시해 판다.

**자동매매(0167A0)와의 분리 — 이 모듈은 아래를 절대 하지 않는다.**
- ``AutoTradeState``를 쓰지 않는다(읽기만: 자동매매 1회 매수 금액 ``order_amount_krw``를 '비워 둘 돈'으로 계산).
  킬스위치 ``enabled``·``auto_trade_rules.py``·0167A0 진입/청산 로직은 건드리지 않는다.
- 자동매매의 ``_position_lock``을 잡지 않는다. 이 모듈 전용 잠금(전체 매수 1개 + 종목별)만 쓴다.
- ``auto_trade_log``에 기록하지 않는다(자동매매 성과 집계 보호). 전용 ``direct_trade_log``를 쓴다.
- 0167A0은 매수·매도 모두 거부한다(자동매매가 계좌 실보유 수량으로 체결을 확인하므로 수량이 섞인다).

**안전 규칙(사용자 승인, 2026-12-03)**
- 별도 스위치 ``DirectTradeState.enabled``(기본 꺼짐, 자동으로 켜지 않음). 꺼지면 매수 409, 청산 감시는 아무것도 안 한다.
  (수동 '지금 팔기'는 스위치와 무관하게 허용 — 팔기는 항상 막지 않는다는 이 저장소 원칙. 단 주문 시간대는 지킨다.)
- 주문 시간대: KRX 거래일 09:00:30 <= 지금 < 15:19:30 (시가·종가 동시호가 구간 제외).
- 한도: 1건 30만원, 하루 매수 합계 100만원, 계좌 주문가능금액에서 자동매매 1회 매수 금액(``effective_order_amount``)을
  뺀 나머지 안에서만 산다. 키움 하드 캡 ``MAX_ORDER_NOTIONAL_KRW``는 ``place_buy_order``가 그대로 적용한다.
- 중복 금지: 같은 종목의 열린 직접 포지션이 있거나 계좌가 이미 그 종목을 보유하면 매수하지 않는다(수량 혼동 방지).
- 체결 확인은 계좌 실보유 수량(kt00018)으로 한다(5.122 ``classify_*``, ``_settle_*`` 재사용). 최대 ``FILL_WAIT_SEC``(30초)
  기다린 뒤 미체결 잔량은 취소하고, 전량/부분/0주로 포지션을 기록한다.
- 장 마감 후에도 포지션은 유지한다(강제 청산 없음). 청산 감시는 모니터 10초 시세 틱에 얹어(ka10095 한 번, 보유 직접
  종목 코드도 같은 호출에 포함) 주문 시간대 안에서만 판다.
- 한 포지션에 동시에 매도 주문은 하나만(``closing`` 상태 + 프로세스 내 ``_INFLIGHT``). 매도 실패 시 같은 포지션을 자동으로
  다시 파는 간격은 최소 ``SELL_RETRY_GAP_SEC``(60초).

``avg_price``·``exit_price``는 지정가 주문가(실제 체결 평균은 아님), ``pnl``은 원 단위 추정(수수료·세금 미반영).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import math
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..clients.kiwoom import MAX_ORDER_NOTIONAL_KRW, KiwoomClient
from ..db import async_session_factory
from ..freshness import KST
from ..krx_calendar import is_krx_closed
from ..models import (
    AlertEvent,
    AutoTradeLog,
    AutoTradeState,
    DirectPosition,
    DirectTradeLog,
    DirectTradeState,
    Stock,
    WatchItem,
)
from ..notify.telegram import send_telegram
from ..quant import exit_rules as exit_rules_mod
from ..quant.auto_trade_rules import krx_tick_size
from ..quant.watch_alerts import telegram_text
from .auto_trader import (
    STATE_ID,
    TARGET_CODE,
    _best_fill_price,
    _read_holdings_qty,
    _settle_buy_fill,
    _settle_sell_fill,
    effective_order_amount,
)
from ..routers.stocks import _warm_stock_intraday

logger = logging.getLogger(__name__)

SWITCH_ID = 1
DIRECT_MAX_ORDER_KRW = 300_000  # 1건 상한 기본값(사용자 설정이 없을 때)
DIRECT_DAILY_BUY_KRW = 1_000_000  # 하루 매수 합계 상한 기본값
DIRECT_HARD_CAP_KRW = 1_000_000  # 설정과 무관한 절대 상한(1건·하루 모두) — 어떤 경우에도 넘지 않는다
DIRECT_MIN_ORDER_KRW = 10_000  # 1건 한도 설정 하한
ORDER_OPEN = dt.time(9, 0, 30)
ORDER_CLOSE = dt.time(15, 19, 30)  # 미포함
PRICE_BAND_PCT = 10.0  # 지정가는 현재가 ±10% 이내
FILL_POLL_DELAYS: tuple[float, ...] = (0.0,) + (3.0,) * 10  # 합계 30초
FILL_WAIT_SEC = sum(FILL_POLL_DELAYS)
SELL_RETRY_GAP_SEC = 60
STUCK_AFTER_SEC = 120  # 이 시간 넘게 opening/closing이고 이 프로세스에서 진행 중이 아니면 계좌와 대조해 복구
RECONCILE_GAP_SEC = 60
CASH_CACHE_SEC = 30
QUOTE_FRESH_SEC = 60
STATUS_LIVE = ("opening", "open", "closing")
# 매수 화면의 기본 청산 조건(Phase 5.161). 익절 상한 없이 +3% 도달 후 고점 대비 -1.5%로 따라가며 지킨다 —
# 갭상승 시가에서 익절 상한에 걸려 바로 팔리던 문제(2026-12-10 삼성전자) 대응. 화면은 state.default_rules를 쓴다.
DEFAULT_RULES: list[dict] = [
    {"kind": "stop_loss_pct", "value": 2.0},
    {"kind": "trail_pct", "value": 1.5, "activate_pct": 3.0},
]

# ---- 인메모리 상태(이 프로세스 한정, 테스트는 reset_memory) ----
_INFLIGHT: set[int] = set()  # 주문 진행 중인 포지션 id(매수 opening / 매도 closing)
_LAST_SELL_TRY: dict[int, dt.datetime] = {}
_DEFER_ALERTED: set[tuple[int, dt.date]] = set()
_LAST_RECONCILE: dt.datetime | None = None
_CASH_CACHE: dict = {"at": None, "value": None}
_locks: dict = {"buy": None, "codes": {}}
_pending: set[asyncio.Task] = set()


def reset_memory() -> None:
    """인메모리 상태 초기화 — 프로세스 재시작 재현·이벤트 루프 교체(테스트)용."""
    global _LAST_RECONCILE
    _INFLIGHT.clear()
    _LAST_SELL_TRY.clear()
    _DEFER_ALERTED.clear()
    _LAST_RECONCILE = None
    _CASH_CACHE.update({"at": None, "value": None})
    _locks.update({"buy": None, "codes": {}})


async def _sleep(sec: float) -> None:
    """체결 대기용 sleep — 테스트가 이 함수를 바꿔 끼운다."""
    await asyncio.sleep(sec)


def _now() -> dt.datetime:
    """현재 시각(KST) — 테스트가 가짜 시계로 바꿔 끼운다."""
    return dt.datetime.now(KST)


def _buy_lock() -> asyncio.Lock:
    if _locks["buy"] is None:
        _locks["buy"] = asyncio.Lock()
    return _locks["buy"]


def _code_lock(code: str) -> asyncio.Lock:
    return _locks["codes"].setdefault(code, asyncio.Lock())


class DirectTradeError(Exception):
    """요청을 거부한다(주문은 나가지 않았거나, 나간 뒤의 실패). ``status_code``는 HTTP 응답 코드."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class BuyRequest:
    code: str
    qty: int | None = None
    amount: int | None = None
    max: bool = False  # 최대 매수(qty·amount와 배타) — 한도·쓸 수 있는 돈 중 가장 작은 값
    price_mode: str = "best"  # best | limit
    limit_price: int | None = None
    rules: list[dict] | None = None


# ------------------------------------------------------------------ 순수·보조


def _kst(now: dt.datetime) -> dt.datetime:
    return now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)


def window_open(now: dt.datetime) -> bool:
    """주문 시간대 — KRX 거래일 09:00:30 <= t < 15:19:30."""
    now = _kst(now)
    return (not is_krx_closed(now.date())) and ORDER_OPEN <= now.time() < ORDER_CLOSE


WINDOW_TEXT = "주문 가능 시간은 거래일 09:00:30~15:19:30입니다."


def _day_start(now: dt.datetime) -> dt.datetime:
    n = _kst(now)
    return dt.datetime.combine(n.date(), dt.time(0, 0), tzinfo=KST)


def manwon(v: float) -> str:
    v = int(v)
    return f"{v // 10000:,}만원" if v % 10000 == 0 else f"{v:,}원"


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def load_rules(pos: DirectPosition) -> list[dict]:
    try:
        v = json.loads(pos.rules) if pos.rules else []
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def analyze_direct_rules(
    raw: list | None,
    ref_price: float | None,
    entry_price: float | None = None,
    peak: float | None = None,
    stats: dict | None = None,
) -> dict:
    """기존 ``exit_rules.analyze_rules``를 그대로 쓰되, 자동매매 엔진 전용 문구(15:10 강제청산·외인 반전·30초 감시)와
    시나리오(15:10 강제청산 가정)는 직접 매매에 해당하지 않으므로 직접 매매 기준으로 바꾼다."""
    res = exit_rules_mod.analyze_rules(raw, ref_price, entry_price=entry_price, peak=peak, stats=stats)
    warnings = [w for w in res["warnings"] if not w.startswith("손절 조건이 없습니다")]
    if not res["errors"]:
        if not res["rules"]:
            warnings.insert(
                0,
                "청산 조건이 없습니다. 가격이 얼마나 변해도 자동으로 팔리지 않으며, 장 마감 후에도 보유가 유지됩니다.",
            )
        elif not exit_rules_mod.has_stop(res["rules"]):
            warnings.insert(
                0,
                "손절 조건이 없습니다. 가격이 떨어져도 자동으로 팔리지 않으며, 장 마감 후에도 보유가 유지됩니다.",
            )
    infos = []
    if res["rules"] and not res["errors"]:
        infos.append(
            "직접 매매 감시는 약 10초마다 가격을 확인합니다. 급변할 때는 조건 가격보다 불리하게 체결될 수 있고, "
            "주문 시간대(09:00:30~15:19:30) 밖에서는 팔지 않습니다."
        )
    return {**res, "warnings": warnings, "infos": infos, "scenarios": []}


# ------------------------------------------------------------------ 상태·조회


async def get_enabled(session: AsyncSession) -> bool:
    row = await session.get(DirectTradeState, SWITCH_ID)
    return bool(row and row.enabled)


async def set_enabled(session: AsyncSession, enabled: bool, now: dt.datetime | None = None) -> bool:
    now = now or _now()
    row = await session.get(DirectTradeState, SWITCH_ID)
    before = bool(row and row.enabled)
    if row is None:
        row = DirectTradeState(id=SWITCH_ID, enabled=enabled)
        session.add(row)
    else:
        row.enabled = enabled
        row.updated_at = now
    session.add(
        DirectTradeLog(
            ts=now, code="-", event_type="switch",
            reason=f"직접 매매 스위치 {'켜짐' if before else '꺼짐'} -> {'켜짐' if enabled else '꺼짐'}",
        )
    )
    await session.commit()
    return enabled


async def auto_reserve_krw(session: AsyncSession) -> int:
    """자동매매가 1회 매수용으로 비워 두는 돈 — 읽기 전용(``AutoTradeState``를 바꾸지 않는다)."""
    row = await session.get(AutoTradeState, STATE_ID)
    amount = effective_order_amount(getattr(row, "order_amount_krw", None) if row is not None else None)
    fixed = getattr(row, "order_fixed_qty", None) if row is not None else None
    if fixed is None:
        return amount
    # Phase 5.146 — 수량 고정 모드(검증 기간): 비워 둘 돈 = 고정 주수 × 0167A0 최근 1분봉 종가(캐시).
    # 시세를 못 얻으면 금액 모드 값으로 대체한다(보수적으로 더 많이 비워 둠).
    try:
        intraday = await _warm_stock_intraday(TARGET_CODE, 1)
        bars = intraday.get("bars") if intraday else None
        price = float(bars[-1]["close"]) if bars else 0.0
    except Exception:  # noqa: BLE001 - 시세 실패는 대체값으로
        return amount
    if price <= 0:
        return amount
    return int(math.ceil(int(fixed) * price))


def validate_size_choice(qty, amount, max_buy) -> None:
    """수량·금액·최대 중 정확히 하나만 — 직접 매매와 0167A0 수동 매수가 함께 쓴다. 위반은 ``DirectTradeError(400)``."""
    if int(qty is not None) + int(amount is not None) + int(bool(max_buy)) != 1:
        raise DirectTradeError(400, "수량·금액·최대 중 하나만 선택하세요.")
    if qty is not None:
        _positive_int(qty, "수량")
    if amount is not None:
        _positive_int(amount, "금액")


def fit_buy_qty(price: int, *, qty, amount, max_buy, caps: list[tuple[str, int]]) -> dict:
    """입력(수량/금액/최대)을 한도 후보(``caps`` = [(이름, 금액 상한)])에 맞춰 수량을 정한다(순수 함수, Phase 5.151·5.152).

    한도를 넘는 입력은 거부하지 않고 허용 최대 수량으로 줄인다(``limited_by`` = 가장 작은 상한의 이름; 동률이면 앞쪽 우선).
    0주가 되는 경우의 거부는 호출부가 ``zero_qty_message``로 처리한다. 금액 입력이 1주 값보다 작으면 ``DirectTradeError``."""
    limit_name, limit_amt = min(caps, key=lambda c: c[1])
    max_qty = math.floor(limit_amt / price)
    if max_buy:
        return {
            "qty": max_qty, "max_qty": max_qty, "limit_name": limit_name, "limit_amt": limit_amt,
            "requested_qty": None, "requested_notional": None, "limited_by": limit_name,
        }
    requested_qty = qty if qty is not None else math.floor(amount / price)
    if requested_qty < 1:
        raise DirectTradeError(400, f"입력한 금액으로는 1주도 살 수 없습니다(1주 {price:,}원).")
    requested_notional = amount if amount is not None else requested_qty * price
    return {
        "qty": min(requested_qty, max_qty), "max_qty": max_qty, "limit_name": limit_name, "limit_amt": limit_amt,
        "requested_qty": requested_qty, "requested_notional": requested_notional,
        "limited_by": limit_name if requested_qty > max_qty else None,
    }


def zero_qty_message(fit: dict, price: int, *, per_order: int, daily: int, remaining: int, used: int, cash_text: str) -> str:
    """맞춘 결과가 0주일 때의 거부 사유(어떤 한도 때문인지). ``cash_text``는 호출부별 '돈' 문구."""
    why = {
        "hard_cap": f"절대 상한 {manwon(fit['limit_amt'])}",
        "per_order": f"1건 한도 {manwon(per_order)}",
        "daily": f"오늘 남은 한도 {remaining:,}원(하루 {manwon(daily)}, 오늘 {used:,}원 사용)",
        "cash": cash_text,
    }[fit["limit_name"]]
    return f"{why}이라 1주(1주 {price:,}원)도 살 수 없습니다."


def adjusted_view(fit: dict, price: int, *, amount_input: bool, per_order: int, remaining: int, usable: int) -> dict | None:
    """입력이 한도에 맞춰 줄었으면 화면용 안내(``adjusted``), 아니면 None. 최대 모드(requested 없음)는 None."""
    if not fit["limited_by"] or fit["requested_qty"] is None:
        return None
    qty = fit["qty"]
    notional = qty * price
    label = {
        "per_order": f"1건 한도 {manwon(per_order)}",
        "daily": f"오늘 남은 한도 {manwon(remaining)}",
        "cash": f"쓸 수 있는 돈 {manwon(usable)}",
        "hard_cap": f"절대 상한 {manwon(DIRECT_HARD_CAP_KRW)}",
    }[fit["limited_by"]]
    req_text = f"{manwon(fit['requested_notional'])}" if amount_input else f"{fit['requested_qty']}주"
    return {
        "requested_qty": fit["requested_qty"],
        "requested_notional": fit["requested_notional"],
        "qty": qty,
        "notional": notional,
        "limited_by": fit["limited_by"],
        "text": f"입력 {req_text} → {label}에 맞춰 {qty}주({notional:,}원)로 줄였습니다.",
    }


async def get_limits(session: AsyncSession) -> tuple[int, int]:
    """(1건 한도, 하루 한도) — DB 설정값, 없거나 NULL이면 기본값. 항상 하드캡 이하로 깎아서 돌려준다(이중 방어)."""
    row = await session.get(DirectTradeState, SWITCH_ID)
    per = row.max_order_krw if row and row.max_order_krw else DIRECT_MAX_ORDER_KRW
    daily = row.daily_buy_krw if row and row.daily_buy_krw else DIRECT_DAILY_BUY_KRW
    per = min(per, DIRECT_HARD_CAP_KRW)
    daily = min(daily, DIRECT_HARD_CAP_KRW)
    return per, daily


async def set_limits(
    session: AsyncSession, max_order_krw, daily_buy_krw, now: dt.datetime | None = None
) -> dict:
    """한도 설정 저장(스위치·포지션은 건드리지 않는다). 검증 실패는 ``DirectTradeError(400)``."""
    now = now or _now()
    for v, label in ((max_order_krw, "1건 한도"), (daily_buy_krw, "하루 한도")):
        if isinstance(v, bool) or not isinstance(v, int):
            raise DirectTradeError(400, f"{label}은(는) 정수(원)여야 합니다.")
    if not (DIRECT_MIN_ORDER_KRW <= max_order_krw <= DIRECT_HARD_CAP_KRW):
        raise DirectTradeError(
            400, f"1건 한도는 {DIRECT_MIN_ORDER_KRW:,}원 이상 {DIRECT_HARD_CAP_KRW:,}원 이하여야 합니다."
        )
    if not (max_order_krw <= daily_buy_krw <= DIRECT_HARD_CAP_KRW):
        raise DirectTradeError(
            400, f"하루 한도는 1건 한도 이상, {DIRECT_HARD_CAP_KRW:,}원 이하여야 합니다."
        )
    before = await get_limits(session)
    row = await session.get(DirectTradeState, SWITCH_ID)
    if row is None:
        row = DirectTradeState(id=SWITCH_ID, enabled=False, max_order_krw=max_order_krw, daily_buy_krw=daily_buy_krw)
        session.add(row)
    else:
        row.max_order_krw, row.daily_buy_krw, row.updated_at = max_order_krw, daily_buy_krw, now
    session.add(
        DirectTradeLog(
            ts=now, code="-", event_type="limits",
            reason=f"직접 매매 한도 변경: 1건 {before[0]:,}원 -> {max_order_krw:,}원, 하루 {before[1]:,}원 -> {daily_buy_krw:,}원",
        )
    )
    await session.commit()
    return {"per_order": max_order_krw, "daily": daily_buy_krw, "hard_cap": DIRECT_HARD_CAP_KRW}


async def used_today(session: AsyncSession, now: dt.datetime) -> int:
    """오늘 수동 매수 합계(원) — Phase 5.152부터 두 경로를 합친다.

    ① 직접 매매: 체결 로그(buy_filled) + 아직 확정 안 된 opening 주문 금액.
    ② 0167A0 수동 매수: 오늘 `auto_trade_log`의 `manual_entry`(수량은 signal_snapshot.qty — 실제 체결 수량) × 주문가.
    사용자가 정한 수동 매매 하루 한도는 이 합계로 지킨다(자동매매 엔진의 자동 진입은 포함하지 않는다)."""
    start = _day_start(now)
    filled = (
        await session.execute(
            select(func.coalesce(func.sum(DirectTradeLog.qty * DirectTradeLog.price), 0)).where(
                DirectTradeLog.event_type == "buy_filled", DirectTradeLog.ts >= start
            )
        )
    ).scalar_one()
    opening = (
        await session.execute(
            select(func.coalesce(func.sum(DirectPosition.qty * DirectPosition.avg_price), 0)).where(
                DirectPosition.status == "opening", DirectPosition.entry_at >= start
            )
        )
    ).scalar_one()
    auto_manual = 0.0
    rows = (
        await session.execute(
            select(AutoTradeLog.price, AutoTradeLog.signal_snapshot).where(
                AutoTradeLog.event_type == "manual_entry", AutoTradeLog.ts >= start
            )
        )
    ).all()
    for price, snap in rows:
        try:
            q = int(json.loads(snap or "{}").get("qty") or 0)
        except (ValueError, TypeError, AttributeError):
            q = 0
        auto_manual += q * float(price or 0)
    return int(round(float(filled) + float(opening) + auto_manual))


async def open_position_codes(session: AsyncSession) -> list[str]:
    """시세 조회에 함께 넣을 보유 직접 종목 코드(open·closing)."""
    rows = await session.execute(
        select(DirectPosition.code).where(DirectPosition.status.in_(("open", "closing"))).distinct()
    )
    return sorted(r[0] for r in rows)


def _cached_quote(code: str) -> dict | None:
    from . import watch_monitor  # 순환 import 방지

    return watch_monitor.get_quote(code)


def _cached_price(code: str, now: dt.datetime | None = None) -> float | None:
    q = _cached_quote(code)
    return float(q["price"]) if q and q.get("price") else None


async def _current_price(client, code: str, now: dt.datetime) -> float | None:
    """현재가 — 모니터 시세 캐시가 신선(60초 이내)하면 그것, 아니면 ka10095 1회 조회."""
    from . import watch_monitor

    _, fetched_at = watch_monitor.get_cache()
    p = _cached_price(code)
    if p is not None and fetched_at is not None and (now - fetched_at).total_seconds() <= QUOTE_FRESH_SEC:
        return p
    try:
        qs = await client.get_watch_quotes([code])
    except Exception as e:  # noqa: BLE001 - 현재가 조회 실패는 호출부가 판단
        logger.warning("direct-trade: 현재가 조회 실패: %s", e)
        return p
    for q in qs:
        if q.get("code") == code and q.get("price"):
            return float(q["price"])
    return p


async def _orderable_cash(client, now: dt.datetime, use_cache: bool = False) -> int:
    at = _CASH_CACHE["at"]
    if use_cache and at is not None and (now - at).total_seconds() < CASH_CACHE_SEC:
        return _CASH_CACHE["value"]
    v = int(await client.get_orderable_cash())
    _CASH_CACHE.update({"at": now, "value": v})
    return v


def _position_view(pos: DirectPosition) -> dict:
    q = _cached_quote(pos.code)
    price = float(q["price"]) if q and q.get("price") else None
    avg = float(pos.avg_price)
    rules = load_rules(pos)
    pnl_pct = (price / avg - 1) * 100 if price and avg else None
    return {
        "id": pos.id,
        "code": pos.code,
        "name": pos.name,
        "status": pos.status,
        "qty": pos.qty,
        "avg_price": avg,
        "entry_at": pos.entry_at.astimezone(KST).isoformat() if pos.entry_at else None,
        "peak_price": float(pos.peak_price) if pos.peak_price is not None else None,
        "rules": rules,
        "rules_text": exit_rules_mod.describe_rules(rules),
        "has_stop": exit_rules_mod.has_stop(rules),
        "current_price": price,
        "pnl_pct": round(pnl_pct, 2) if pnl_pct is not None else None,
        "pnl_krw": round((price - avg) * pos.qty) if price else None,
        "exit_at": pos.exit_at.astimezone(KST).isoformat() if pos.exit_at else None,
        "exit_price": float(pos.exit_price) if pos.exit_price is not None else None,
        "exit_reason": pos.exit_reason,
        "pnl": float(pos.pnl) if pos.pnl is not None else None,
    }


def _log_view(r: DirectTradeLog) -> dict:
    return {
        "id": r.id,
        "ts": r.ts.astimezone(KST).isoformat() if r.ts else None,
        "code": r.code,
        "event_type": r.event_type,
        "qty": r.qty,
        "price": float(r.price) if r.price is not None else None,
        "reason": r.reason,
    }


async def build_state(session: AsyncSession, now: dt.datetime | None = None) -> dict:
    """``GET /state`` 본문 — 주문가능금액은 키움 읽기 조회 1회(30초 캐시), 실패하면 null과 오류 문구."""
    now = now or _now()
    enabled = await get_enabled(session)
    reserve = await auto_reserve_krw(session)
    used = await used_today(session, now)
    per_order, daily = await get_limits(session)
    cash: dict = {"orderable": None, "auto_reserve": reserve, "usable": None, "error": None}
    try:
        async with KiwoomClient() as client:
            orderable = await _orderable_cash(client, now, use_cache=True)
        cash.update(orderable=orderable, usable=max(0, orderable - reserve))
    except Exception as e:  # noqa: BLE001
        cash["error"] = f"주문가능금액 조회 실패: {e}"
    live = (
        await session.execute(
            select(DirectPosition).where(DirectPosition.status.in_(STATUS_LIVE)).order_by(DirectPosition.id)
        )
    ).scalars().all()
    recent_closed = (
        await session.execute(
            select(DirectPosition)
            .where(DirectPosition.status.in_(("closed", "failed")))
            .order_by(DirectPosition.id.desc())
            .limit(10)
        )
    ).scalars().all()
    logs = (
        await session.execute(select(DirectTradeLog).order_by(DirectTradeLog.id.desc()).limit(30))
    ).scalars().all()
    remaining_today = max(0, daily - used)
    max_buy = (
        min(cash["usable"], per_order, remaining_today, DIRECT_HARD_CAP_KRW) if cash["usable"] is not None else None
    )
    # 0167A0 수동 매수는 엔진 슬롯 자체를 쓰므로 자동매매 몫(reserve)을 빼지 않는다(Phase 5.152).
    max_buy_auto = (
        min(cash["orderable"], per_order, remaining_today, DIRECT_HARD_CAP_KRW, MAX_ORDER_NOTIONAL_KRW)
        if cash["orderable"] is not None
        else None
    )
    return {
        "enabled": enabled,
        "window_open": window_open(now),
        "window_text": WINDOW_TEXT,
        "limits": {
            "per_order": per_order,
            "daily": daily,
            "used_today": used,
            "remaining_today": remaining_today,
            "hard_cap": DIRECT_HARD_CAP_KRW,
            "min_order": DIRECT_MIN_ORDER_KRW,
            "max_buy_krw": max_buy,
            "max_buy_auto_krw": max_buy_auto,
        },
        "cash": cash,
        "positions": [_position_view(p) for p in live],
        "recent_closed": [_position_view(p) for p in recent_closed],
        "log": [_log_view(r) for r in logs],
        "default_rules": DEFAULT_RULES,
    }


# ------------------------------------------------------------------ 기록·알림


def _spawn_send(send: Callable | None, text: str) -> None:
    fn = send or send_telegram  # 호출 시점에 모듈 전역을 읽어 테스트 대체가 먹는다
    task = asyncio.create_task(fn(text))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def drain() -> None:
    """진행 중인 백그라운드 작업(청산 매도·텔레그램)을 기다린다(테스트·종료용)."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)


async def _record(
    session: AsyncSession,
    now: dt.datetime,
    *,
    code: str,
    name: str,
    event_type: str,
    reason: str,
    qty: int | None = None,
    price: float | None = None,
    order_response: dict | None = None,
    alert_kind: str | None = None,
    alert_msg: str | None = None,
    send: Callable | None = None,
) -> None:
    """감사 로그(+ 알림함 AlertEvent + 텔레그램)를 한 번에 남긴다. 커밋까지 한다."""
    session.add(
        DirectTradeLog(
            ts=now, code=code, event_type=event_type, qty=qty, price=price, reason=reason,
            order_response=_j(order_response) if order_response is not None else None,
        )
    )
    if alert_kind:
        session.add(
            AlertEvent(
                ts=now, code=code, name=name, kind=alert_kind, message=alert_msg or reason, price=price,
                detail=_j({"source": "direct_trade", "event": event_type, "qty": qty}), read=False,
            )
        )
    await session.commit()
    if alert_kind:
        _spawn_send(send, telegram_text(alert_kind, alert_msg or reason, source="직접매매"))


# ------------------------------------------------------------------ 체결 대기


async def _wait_holdings(client, code: str, expected: int) -> bool:
    """실보유 수량이 ``expected``가 될 때까지 최대 ``FILL_WAIT_SEC``초 기다린다(주기 조회). 일치하면 True."""
    for delay in FILL_POLL_DELAYS:
        if delay:
            await _sleep(delay)
        if await _read_holdings_qty(client, code) == expected:
            return True
    return False


# ------------------------------------------------------------------ 매수


def _positive_int(v, label: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        raise DirectTradeError(400, f"{label}은(는) 1 이상의 정수여야 합니다.")
    return v


async def _plan_buy(session: AsyncSession, client, req: BuyRequest, now: dt.datetime) -> dict:
    """매수 검증·산출(주문 없음). 위반이면 ``DirectTradeError``. 읽기 조회만 한다."""
    code = req.code.strip()
    if not await get_enabled(session):
        raise DirectTradeError(409, "직접 매매 스위치가 꺼져 있어 매수할 수 없습니다. 먼저 스위치를 켜세요.")
    if code == TARGET_CODE:
        raise DirectTradeError(400, f"{TARGET_CODE}은(는) 자동매매 전용 종목이라 직접 매매로 거래할 수 없습니다.")
    item = await session.get(WatchItem, code)
    if item is None:
        raise DirectTradeError(400, "모니터 관심 종목에 있는 종목만 살 수 있습니다. 모니터 탭에서 먼저 추가하세요.")
    if not window_open(now):
        raise DirectTradeError(409, f"지금은 주문 시간이 아닙니다. {WINDOW_TEXT}")
    validate_size_choice(req.qty, req.amount, req.max)
    if req.price_mode not in ("best", "limit"):
        raise DirectTradeError(400, "가격 방식은 best(매도1호가) 또는 limit(지정가)입니다.")
    if req.price_mode == "limit":
        _positive_int(req.limit_price, "지정가")

    dup = (
        await session.execute(
            select(DirectPosition.id).where(DirectPosition.code == code, DirectPosition.status.in_(STATUS_LIVE)).limit(1)
        )
    ).first()
    if dup:
        raise DirectTradeError(409, "이미 이 종목의 직접 매매 포지션이 있어 추가로 살 수 없습니다.")

    try:
        holdings = await client.get_account_holdings()
    except Exception as e:  # noqa: BLE001
        raise DirectTradeError(502, f"계좌 보유 조회에 실패해 중복 보유를 확인할 수 없어 주문하지 않습니다: {e}") from e
    if any(h.get("code") == code and (h.get("qty") or 0) > 0 for h in holdings):
        raise DirectTradeError(409, "계좌가 이미 이 종목을 보유하고 있어 직접 매수할 수 없습니다(수량 혼동 방지).")

    try:
        orderable = await _orderable_cash(client, now)
    except Exception as e:  # noqa: BLE001
        raise DirectTradeError(502, f"주문가능금액 조회에 실패해 주문하지 않습니다: {e}") from e
    reserve = await auto_reserve_krw(session)
    usable = max(0, orderable - reserve)

    try:
        best_ask = await _best_fill_price(client, code, "buy")
    except Exception as e:  # noqa: BLE001
        raise DirectTradeError(502, f"호가 조회에 실패해 주문가를 정할 수 없습니다: {e}") from e
    current = await _current_price(client, code, now)
    ref = current or best_ask
    warnings: list[str] = []
    if req.price_mode == "best":
        if best_ask is None:
            raise DirectTradeError(502, "매도 1호가를 확인할 수 없어 주문가를 정할 수 없습니다.")
        price = int(best_ask)
        if current and abs(price / current - 1) * 100 > 2.0:
            warnings.append(
                f"매도 1호가 {price:,}원이 현재가 {int(current):,}원과 2% 넘게 차이납니다. 호가가 얇을 수 있습니다."
            )
    else:
        price = int(req.limit_price)
        if not ref:
            raise DirectTradeError(502, "현재가를 확인할 수 없어 지정가 범위를 검증할 수 없습니다.")
        dev = (price / ref - 1) * 100
        if abs(dev) > PRICE_BAND_PCT + 1e-9:
            raise DirectTradeError(
                400, f"지정가 {price:,}원은 현재가 {int(ref):,}원 대비 {dev:+.1f}%로 ±{PRICE_BAND_PCT:g}% 범위를 벗어납니다."
            )
        stock = await session.get(Stock, code)
        tick = krx_tick_size(price, etf=bool(stock and stock.is_etf))
        if price % tick != 0:
            lo = price // tick * tick
            raise DirectTradeError(400, f"지정가 {price:,}원이 호가 단위({tick:,}원)에 맞지 않습니다(예: {lo:,}원 또는 {lo + tick:,}원).")
        if best_ask is not None and price < best_ask:
            warnings.append(
                f"지정가 {price:,}원이 매도 1호가 {int(best_ask):,}원보다 낮아 바로 체결되지 않습니다. "
                f"{int(FILL_WAIT_SEC)}초 안에 체결되지 않으면 주문이 취소되고 포지션이 생기지 않습니다."
            )

    # Phase 5.151 — 한도를 넘는 입력은 거부하지 않고 허용 최대 수량으로 맞춘다. 0주가 되면 그때만 거부.
    per_order, daily = await get_limits(session)
    used = await used_today(session, now)
    remaining = max(0, daily - used)
    caps = [  # (이름, 금액 상한) — 하드캡·키움 캡은 설정과 별개로 항상 포함
        ("hard_cap", min(DIRECT_HARD_CAP_KRW, MAX_ORDER_NOTIONAL_KRW)),
        ("per_order", per_order),
        ("daily", remaining),
        ("cash", usable),
    ]  # 동률이면 앞(하드캡>1건>하루>돈) 우선
    fit = fit_buy_qty(price, qty=req.qty, amount=req.amount, max_buy=req.max, caps=caps)
    qty, limited_by = fit["qty"], fit["limited_by"]
    if qty < 1:
        raise DirectTradeError(
            400,
            zero_qty_message(
                fit, price, per_order=per_order, daily=daily, remaining=remaining, used=used,
                cash_text=(
                    f"자동매매 1회 매수 금액 {manwon(reserve)}을 비워 두어 직접 매매에 쓸 수 있는 돈이 {usable:,}원"
                    f"(계좌 주문가능금액 {orderable:,}원)"
                ),
            ),
        )
    notional = qty * price
    # 하드캡·키움 캡 이중 방어(위 맞춤과 별개로 최종 금액을 다시 검사)
    if notional > DIRECT_HARD_CAP_KRW or notional > MAX_ORDER_NOTIONAL_KRW:
        raise DirectTradeError(400, f"주문 금액 {notional:,}원이 절대 상한을 넘습니다.")
    adjusted = adjusted_view(
        fit, price, amount_input=req.amount is not None, per_order=per_order, remaining=remaining, usable=usable
    )
    max_info = {"limited_by": limited_by, "qty": qty, "notional": notional} if req.max else None

    stats = None
    try:
        from ..routers.auto_trade import _recent_range_stats  # 일봉 변동 통계(보조 정보)

        stats = await _recent_range_stats(session, code)
    except Exception:  # noqa: BLE001
        stats = None
    analysis = analyze_direct_rules(req.rules or [], ref, stats=stats)
    if analysis["errors"]:
        raise DirectTradeError(400, " / ".join(analysis["errors"]))
    warnings = analysis["warnings"] + warnings
    return {
        "code": code,
        "name": item.name,
        "qty": qty,
        "price": price,
        "price_mode": req.price_mode,
        "notional": notional,
        "current_price": current,
        "best_ask": best_ask,
        "orderable_cash": orderable,
        "auto_reserve": reserve,
        "usable_cash": usable,
        "used_today": used,
        "remaining_today": remaining,
        "remaining_after": remaining - notional,
        "adjusted": adjusted,
        "max_buy": max_info,
        "rules": analysis["rules"],
        "rules_text": exit_rules_mod.describe_rules(analysis["rules"]),
        "warnings": warnings,
        "infos": analysis["infos"],
        "window_text": WINDOW_TEXT,
    }


async def _execute_buy(session: AsyncSession, client, plan: dict, now: dt.datetime, send: Callable | None) -> dict:
    code, name, qty, price = plan["code"], plan["name"], plan["qty"], plan["price"]
    pos = DirectPosition(
        code=code, name=name, qty=qty, avg_price=price, entry_at=now,
        rules=_j(plan["rules"]), status="opening",
    )
    session.add(pos)
    await session.commit()
    await session.refresh(pos)
    pid = pos.id
    _INFLIGHT.add(pid)
    try:
        await _record(
            session, now, code=code, name=name, event_type="buy_order", qty=qty, price=price,
            reason=f"매수 주문 시도: 지정가 {price:,}원 × {qty}주 = {plan['notional']:,}원"
            f"({'매도1호가' if plan['price_mode'] == 'best' else '직접 지정가'}), 청산 조건: {plan['rules_text']}",
        )
        order_response: dict = {}
        try:
            order_response = await client.place_buy_order(code, qty, int(price))
        except Exception as e:  # noqa: BLE001 - 주문 자체 실패: 포지션 없음
            pos.status, pos.qty, pos.exit_reason = "failed", 0, f"주문 실패: {e}"
            await _record(
                session, now, code=code, name=name, event_type="buy_error", qty=qty, price=price,
                reason=f"매수 주문 실패: {e}", alert_kind="direct_fail",
                alert_msg=f"{name} 매수 주문 실패 — {e}", send=send,
            )
            raise DirectTradeError(502, f"매수 주문 실패: {e}") from e
        order_no = str(order_response.get("ord_no")) if order_response.get("ord_no") else None
        try:
            confirmed = await _wait_holdings(client, code, qty)
            kind, filled = await _settle_buy_fill(client, code, order_no, qty, confirmed)
        except Exception as e:  # noqa: BLE001 - 주문은 나갔는데 확인 중 오류: 계좌 대조 전까지 opening 유지
            await _record(
                session, now, code=code, name=name, event_type="buy_unknown", qty=qty, price=price,
                reason=f"매수 주문 제출 후 체결 확인 중 오류: {e}", order_response=order_response,
                alert_kind="direct_fail",
                alert_msg=f"{name} 매수 주문은 제출됐지만 체결 확인 중 오류가 났습니다. 증권사 계좌를 직접 확인하세요.",
                send=send,
            )
            raise DirectTradeError(502, "매수 주문은 제출됐지만 체결 확인 중 오류가 났습니다. 계좌를 직접 확인하세요.") from e

        if kind in ("full", "partial") and filled > 0:
            pos.qty, pos.status, pos.entry_order_no = filled, "open", order_no
            partial = f", 부분 체결 {filled}/{qty}주(잔량 취소)" if kind == "partial" else ""
            await _record(
                session, now, code=code, name=name, event_type="buy_filled", qty=filled, price=price,
                reason=f"매수 체결{partial}: 지정가 {price:,}원 × {filled}주 — 청산 조건: {plan['rules_text']}",
                order_response=order_response, alert_kind="direct_buy",
                alert_msg=f"{name} {filled}주 매수 체결(지정가 {price:,}원{partial}) · 청산 조건 {plan['rules_text']}",
                send=send,
            )
            return {"outcome": kind, "position_id": pid, "ordered_qty": qty, "filled_qty": filled, "price": price,
                    "message": f"{name} {filled}주 매수 체결" + (f"(주문 {qty}주 중 일부, 잔량 취소)" if kind == "partial" else "")}
        pos.status, pos.qty = "failed", 0
        pos.exit_reason = "체결 확인 안 됨(주문 취소)"
        await _record(
            session, now, code=code, name=name, event_type="buy_failed", qty=qty, price=price,
            reason=f"매수 체결 확인 안 됨(실보유 0주): 지정가 {price:,}원 × {qty}주 — 미체결 주문 취소 시도",
            order_response=order_response, alert_kind="direct_fail",
            alert_msg=f"{name} 매수가 체결되지 않아 주문을 취소했습니다(지정가 {price:,}원 × {qty}주). 포지션이 생기지 않았습니다.",
            send=send,
        )
        return {"outcome": "failed", "position_id": pid, "ordered_qty": qty, "filled_qty": 0, "price": price,
                "message": f"{name} 매수가 체결되지 않아 취소했습니다. 포지션이 생기지 않았습니다."}
    finally:
        _INFLIGHT.discard(pid)


async def buy(
    session: AsyncSession, req: BuyRequest, *, execute: bool, now: dt.datetime | None = None, send: Callable | None = None
) -> dict:
    """``execute=False``면 검증·미리보기만(주문 없음), True면 같은 검증을 잠금 안에서 다시 한 뒤 주문한다."""
    now = now or _now()
    if not execute:
        async with KiwoomClient() as client:
            return {"preview": await _plan_buy(session, client, req, now)}
    async with _buy_lock():  # 하루 한도·주문가능금액 경합 방지: 직접 매수는 한 번에 하나
        async with _code_lock(req.code.strip()):
            async with KiwoomClient() as client:
                plan = await _plan_buy(session, client, req, now)
                if not window_open(now):  # 검증 이후 시간이 지나도 시간대 재확인
                    raise DirectTradeError(409, f"지금은 주문 시간이 아닙니다. {WINDOW_TEXT}")
                return await _execute_buy(session, client, plan, now, send)


# ------------------------------------------------------------------ 매도


async def plan_sell(session: AsyncSession, position_id: int, now: dt.datetime) -> tuple[DirectPosition, dict]:
    """수동 매도 검증·미리보기 값(주문 없음)."""
    pos = await session.get(DirectPosition, position_id)
    if pos is None:
        raise DirectTradeError(404, "포지션을 찾을 수 없습니다.")
    if pos.code == TARGET_CODE:
        raise DirectTradeError(400, f"{TARGET_CODE}은(는) 자동매매 전용 종목이라 직접 매매로 거래할 수 없습니다.")
    if pos.status != "open" or pos.id in _INFLIGHT:
        raise DirectTradeError(409, f"이 포지션은 지금 팔 수 없는 상태입니다(상태 {pos.status}).")
    if not window_open(now):
        raise DirectTradeError(409, f"지금은 주문 시간이 아닙니다. {WINDOW_TEXT}")
    try:
        async with KiwoomClient() as client:
            bid = await _best_fill_price(client, pos.code, "sell")
    except Exception as e:  # noqa: BLE001
        raise DirectTradeError(502, f"호가 조회에 실패했습니다: {e}") from e
    if bid is None:
        raise DirectTradeError(502, "매수 1호가를 확인할 수 없어 주문가를 정할 수 없습니다.")
    avg = float(pos.avg_price)
    return pos, {
        "position_id": pos.id,
        "code": pos.code,
        "name": pos.name,
        "qty": pos.qty,
        "price": int(bid),
        "notional": int(bid) * pos.qty,
        "avg_price": avg,
        "est_pnl_krw": round((bid - avg) * pos.qty),
        "est_pnl_pct": round((bid / avg - 1) * 100, 2) if avg else None,
        "window_text": WINDOW_TEXT,
    }


async def begin_sell(session: AsyncSession, position_id: int, reason: str, now: dt.datetime) -> DirectPosition | None:
    """포지션을 open -> closing으로 원자적으로 전환한다. 이미 진행 중이거나 open이 아니면 None(중복 매도 방지)."""
    pos = await session.get(DirectPosition, position_id)
    if pos is None:
        return None
    async with _code_lock(pos.code):
        await session.refresh(pos)
        if pos.status != "open" or pos.id in _INFLIGHT:
            return None
        pos.status, pos.exit_at, pos.exit_reason = "closing", now, reason
        await session.commit()
        _INFLIGHT.add(pos.id)
        _LAST_SELL_TRY[pos.id] = now
        return pos


async def run_sell(
    session: AsyncSession, position_id: int, reason: str, now: dt.datetime, send: Callable | None = None
) -> dict:
    """``begin_sell`` 이후 실제 매도(매수1호가 지정가 -> 체결 확인 -> 잔량 취소 -> 기록)."""
    pos = await session.get(DirectPosition, position_id)
    code, name, held = pos.code, pos.name, int(pos.qty)
    avg = float(pos.avg_price)
    order_placed = False
    try:
        async with _code_lock(code):
            async with KiwoomClient() as client:
                try:
                    price = await _best_fill_price(client, code, "sell")
                    if price is None:
                        raise RuntimeError("매수 1호가를 확인할 수 없어 주문가를 정할 수 없음")
                    price = int(price)
                    order_response = await client.place_sell_order(code, held, price)
                    order_placed = True
                except Exception as e:  # noqa: BLE001 - 주문 전/주문 자체 실패: 포지션은 open으로 되돌린다
                    pos.status, pos.exit_at, pos.exit_reason = "open", None, None
                    await _record(
                        session, now, code=code, name=name, event_type="sell_error", qty=held,
                        reason=f"매도 주문 실패({reason}): {e}", alert_kind="direct_fail",
                        alert_msg=f"{name} 매도 주문 실패 — {e}. 포지션은 유지됩니다.", send=send,
                    )
                    return {"outcome": "error", "message": f"매도 주문 실패: {e}"}
                order_no = str(order_response.get("ord_no")) if order_response.get("ord_no") else None
                confirmed = await _wait_holdings(client, code, 0)
                kind, remaining = await _settle_sell_fill(client, code, order_no, held, confirmed)
    except Exception as e:  # noqa: BLE001
        if order_placed:  # 주문은 제출됨 — 되돌리지 않고 계좌 대조(reconcile)에 맡긴다
            await _record(
                session, now, code=code, name=name, event_type="sell_unknown", qty=held,
                reason=f"매도 주문 제출 후 체결 확인 중 오류({reason}): {e}", alert_kind="direct_fail",
                alert_msg=f"{name} 매도 주문은 제출됐지만 체결 확인 중 오류가 났습니다. 증권사 계좌를 직접 확인하세요.", send=send,
            )
            return {"outcome": "unknown", "message": "매도 주문은 제출됐지만 체결 확인 중 오류가 났습니다. 계좌를 확인하세요."}
        # 주문 전 단계(클라이언트 연결 등)에서 난 오류 — 주문은 나가지 않았으니 open으로 되돌린다
        pos.status, pos.exit_at, pos.exit_reason = "open", None, None
        await _record(
            session, now, code=code, name=name, event_type="sell_error", qty=held,
            reason=f"매도 주문 준비 중 오류({reason}): {e}", alert_kind="direct_fail",
            alert_msg=f"{name} 매도 준비 중 오류 — {e}. 포지션은 유지됩니다.", send=send,
        )
        return {"outcome": "error", "message": f"매도 주문 실패: {e}"}
    finally:
        _INFLIGHT.discard(position_id)

    if kind == "full":
        pnl = (price - avg) * held
        pos.status, pos.exit_at, pos.exit_price, pos.pnl, pos.exit_reason = "closed", now, price, pnl, reason
        await _record(
            session, now, code=code, name=name, event_type="sell_filled", qty=held, price=price,
            reason=f"매도 체결: 지정가 {price:,}원 × {held}주 — {reason} (추정 손익 {pnl:+,.0f}원, 수수료·세금 미반영)",
            order_response=order_response, alert_kind="direct_sell",
            alert_msg=f"{name} {held}주 매도 체결(지정가 {price:,}원) · 추정 손익 {pnl:+,.0f}원 · {reason}", send=send,
        )
        return {"outcome": "full", "price": price, "pnl": pnl, "message": f"{name} {held}주 매도 체결"}
    if kind == "partial":
        sold = held - remaining
        pos.status, pos.qty, pos.exit_at, pos.exit_reason = "open", int(remaining), None, None
        await _record(
            session, now, code=code, name=name, event_type="sell_partial", qty=sold, price=price,
            reason=f"매도 일부 체결: {sold}/{held}주(지정가 {price:,}원), 잔량 {remaining}주 유지(미체결분 취소) — {reason}",
            order_response=order_response, alert_kind="direct_sell",
            alert_msg=f"{name} 매도가 일부만 체결됐습니다({sold}/{held}주). 잔량 {remaining}주는 유지됩니다.", send=send,
        )
        return {"outcome": "partial", "sold_qty": sold, "remaining_qty": int(remaining), "price": price,
                "message": f"{name} 일부만 체결({sold}/{held}주), 잔량 유지"}
    pos.status, pos.exit_at, pos.exit_reason = "open", None, None
    await _record(
        session, now, code=code, name=name, event_type="sell_failed", qty=held, price=price,
        reason=f"매도 체결 확인 안 됨(실보유 변화 없음): 지정가 {price:,}원 × {held}주 — 미체결 주문 취소 시도, 포지션 유지 — {reason}",
        order_response=order_response, alert_kind="direct_fail",
        alert_msg=f"{name} 매도가 체결되지 않아 주문을 취소했습니다. 포지션은 유지됩니다.", send=send,
    )
    return {"outcome": "failed", "message": f"{name} 매도가 체결되지 않아 취소했습니다. 포지션은 유지됩니다."}


async def manual_sell(
    session: AsyncSession, position_id: int, *, now: dt.datetime | None = None, send: Callable | None = None
) -> dict:
    now = now or _now()
    await plan_sell(session, position_id, now)  # 검증(예외면 주문 없음)
    pos = await begin_sell(session, position_id, "사용자가 '지금 팔기'를 실행함", now)
    if pos is None:
        raise DirectTradeError(409, "이미 매도가 진행 중이거나 팔 수 없는 상태입니다.")
    return await run_sell(session, position_id, "사용자가 '지금 팔기'를 실행함", now, send)


async def update_rules(
    session: AsyncSession, position_id: int, raw_rules: list[dict], acknowledge: bool, now: dt.datetime | None = None
) -> dict:
    now = now or _now()
    pos = await session.get(DirectPosition, position_id)
    if pos is None:
        raise DirectTradeError(404, "포지션을 찾을 수 없습니다.")
    if pos.status != "open":
        raise DirectTradeError(409, f"보유 중(open)인 포지션만 조건을 바꿀 수 있습니다(상태 {pos.status}).")
    ref = _cached_price(pos.code)
    analysis = analyze_direct_rules(
        raw_rules, ref, entry_price=float(pos.avg_price),
        peak=float(pos.peak_price) if pos.peak_price is not None else None,
    )
    if analysis["errors"]:
        raise DirectTradeError(400, " / ".join(analysis["errors"]))
    if analysis["warnings"] and not acknowledge:
        raise DirectTradeError(409, "확인이 필요한 주의 사항이 있습니다: " + " / ".join(analysis["warnings"]))
    before = exit_rules_mod.describe_rules(load_rules(pos))
    pos.rules = _j(analysis["rules"])
    text = exit_rules_mod.describe_rules(analysis["rules"])
    await _record(
        session, now, code=pos.code, name=pos.name, event_type="rules_update",
        reason=f"청산 조건 수정: {before} -> {text}",
    )
    return {"position": _position_view(pos), "warnings": analysis["warnings"]}


# ------------------------------------------------------------------ 청산 감시(모니터 틱)


async def _sell_task(position_id: int, reason: str, now: dt.datetime, send: Callable | None) -> None:
    """백그라운드 청산 매도 — 틱(10초)을 막지 않도록 별도 세션·태스크로 돈다. 예외는 삼키고 기록한다."""
    try:
        async with async_session_factory() as s:
            await run_sell(s, position_id, reason, now, send)
    except Exception:  # noqa: BLE001
        logger.exception("direct-trade: 청산 매도 태스크 오류(포지션 %s)", position_id)


async def reconcile_stuck(session: AsyncSession, now: dt.datetime, send: Callable | None = None) -> int:
    """재시작·오류로 opening/closing에 멈춘 포지션을 계좌 실보유와 대조해 정리한다(읽기 조회만, 주문 없음).
    이 프로세스에서 진행 중이 아니고 ``STUCK_AFTER_SEC`` 넘게 지난 것만 대상. 처리 건수를 돌려준다."""
    global _LAST_RECONCILE
    if _LAST_RECONCILE is not None and (now - _LAST_RECONCILE).total_seconds() < RECONCILE_GAP_SEC:
        return 0
    rows = (
        await session.execute(select(DirectPosition).where(DirectPosition.status.in_(("opening", "closing"))))
    ).scalars().all()
    stuck = []
    for p in rows:
        if p.id in _INFLIGHT:
            continue
        since = p.entry_at if p.status == "opening" else (p.exit_at or p.entry_at)
        if (now - since).total_seconds() >= STUCK_AFTER_SEC:
            stuck.append(p)
    if not stuck:
        return 0
    _LAST_RECONCILE = now
    try:
        async with KiwoomClient() as client:
            holdings = await client.get_account_holdings()
    except Exception as e:  # noqa: BLE001
        logger.warning("direct-trade: 멈춘 포지션 대조용 보유 조회 실패: %s", e)
        return 0
    held = {h["code"]: int(h.get("qty") or 0) for h in holdings}
    for p in stuck:
        qty = held.get(p.code, 0)
        if p.status == "closing":
            if qty == 0:
                p.status, p.exit_at = "closed", now
                p.exit_reason = (p.exit_reason or "") + " (매도 진행 중 중단 — 계좌 0주 확인으로 종료 처리, 체결가 미확인)"
                await _record(
                    session, now, code=p.code, name=p.name, event_type="reconcile_closed", qty=p.qty,
                    reason="매도 진행 중 멈춘 포지션: 계좌 실보유 0주 확인 -> closed(체결가·손익은 확인하지 못함)",
                    alert_kind="direct_sell", alert_msg=f"{p.name} 포지션을 계좌 0주 확인으로 종료 처리했습니다(체결가 미확인).",
                    send=send,
                )
            else:
                p.status, p.qty, p.exit_at, p.exit_reason = "open", qty, None, None
                await _record(
                    session, now, code=p.code, name=p.name, event_type="reconcile_reopen", qty=qty,
                    reason=f"매도 진행 중 멈춘 포지션: 계좌 실보유 {qty}주 확인 -> open 복구",
                    alert_kind="direct_fail", alert_msg=f"{p.name} 매도 상태를 복구했습니다. 계좌 보유 {qty}주로 다시 감시합니다.",
                    send=send,
                )
        else:  # opening
            if qty > 0:
                p.status, p.qty = "open", qty
                await _record(
                    session, now, code=p.code, name=p.name, event_type="reconcile_open", qty=qty,
                    reason=f"매수 진행 중 멈춘 포지션: 계좌 실보유 {qty}주 확인 -> open",
                    alert_kind="direct_buy", alert_msg=f"{p.name} 매수 포지션을 계좌 보유 {qty}주로 복구했습니다.", send=send,
                )
            else:
                p.status, p.qty, p.exit_reason = "failed", 0, "재시작·오류 후 계좌 0주 확인(매수 미체결)"
                await _record(
                    session, now, code=p.code, name=p.name, event_type="reconcile_failed",
                    reason="매수 진행 중 멈춘 포지션: 계좌 실보유 0주 -> failed",
                    alert_kind="direct_fail", alert_msg=f"{p.name} 매수 포지션이 체결되지 않은 것으로 정리했습니다.", send=send,
                )
    return len(stuck)


async def run_exit_watch(
    session: AsyncSession, quotes: dict[str, dict], now: dt.datetime, send: Callable | None = None
) -> dict:
    """모니터 틱에서 호출 — 보유 직접 포지션의 청산 조건을 이번 틱 시세로 판정하고 닿으면 백그라운드로 판다.

    스위치가 꺼져 있으면 아무것도 하지 않는다. ``quotes``는 이번 틱에 새로 받은 시세(없는 종목은 판정 건너뜀)."""
    now = _kst(now)
    out = {"checked": 0, "sold": 0, "deferred": 0, "reason": None}
    try:
        await reconcile_stuck(session, now, send)
    except Exception:  # noqa: BLE001 - 대조 실패가 청산 감시를 막지 않는다
        logger.exception("direct-trade: 멈춘 포지션 대조 오류")
    if not await get_enabled(session):
        out["reason"] = "off"
        return out
    positions = (
        await session.execute(select(DirectPosition).where(DirectPosition.status == "open").order_by(DirectPosition.id))
    ).scalars().all()
    dirty = False
    for pos in positions:
        q = quotes.get(pos.code)
        price = float(q["price"]) if q and q.get("price") else None
        if price is None or pos.id in _INFLIGHT:
            continue
        out["checked"] += 1
        d = exit_rules_mod.decide_manual_exit(
            load_rules(pos), float(pos.avg_price), float(pos.peak_price) if pos.peak_price is not None else None, price
        )
        if d["action"] in ("peak_update", "exit") and (
            pos.peak_price is None or d["new_peak_price"] > float(pos.peak_price) + 1e-9
        ):
            pos.peak_price = d["new_peak_price"]
            dirty = True
        if d["action"] != "exit":
            continue
        if not window_open(now):
            key = (pos.id, now.date())
            if key not in _DEFER_ALERTED:
                _DEFER_ALERTED.add(key)
                out["deferred"] += 1
                if dirty:
                    await session.commit()
                    dirty = False
                await _record(
                    session, now, code=pos.code, name=pos.name, event_type="exit_deferred", qty=pos.qty, price=price,
                    reason=f"청산 조건 도달({d['reason']})했지만 주문 시간이 아니라 팔지 않음 — 다음 장에서 다시 판단",
                    alert_kind="direct_fail",
                    alert_msg=f"{pos.name} 청산 조건에 도달했지만 장 시간이 아닙니다(주문 가능 09:00:30~15:19:30). 다음 장에서 판단합니다. {d['reason']}",
                    send=send,
                )
            continue
        last = _LAST_SELL_TRY.get(pos.id)
        if last is not None and (now - last).total_seconds() < SELL_RETRY_GAP_SEC:
            continue
        if dirty:
            await session.commit()
            dirty = False
        begun = await begin_sell(session, pos.id, d["reason"], now)
        if begun is None:
            continue
        out["sold"] += 1
        task = asyncio.create_task(_sell_task(pos.id, d["reason"], now, send))
        _pending.add(task)
        task.add_done_callback(_pending.discard)
    if dirty:
        await session.commit()
    return out
