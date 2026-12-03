"""모니터 탭 관심 종목 시세 루프 + 알림 (Phase 5.141 1단계 — 표시·알림만, 주문 없음).

``run_watch_tick``이 10초마다(``live_refresh.py``의 스케줄러, 자동매매 30초 감시와 같은 프로세스) 한 번 돈다.

- **시간 게이트**: KRX 거래일 09:00:00 ~ 15:30:59 KST. 15:30 동시호가 종가 단일가가 15:30:xx에 체결되므로
  :59초까지 포함한다. 그 밖에서는 키움을 부르지 않는다(마지막 시세는 인메모리 캐시에 남아 화면에 계속 보인다).
- 관심 종목(최대 20) 전체를 ka10095 한 번으로 조회한다(실측 20종목 0.44초, TR 독립 버킷이라 6회/분은 안전).
- 시세는 모듈 캐시(``_QUOTES``)에 ``fetched_at``과 함께 보관하고 라우터가 읽는다.
- 알림 판정은 ``quant/watch_alerts.evaluate``(순수). 상태는 인메모리이며, 프로세스가 재시작되면 오늘의
  ``alert_event``로 하루 1회 플래그·쿨다운을 복원해 같은 알림이 다시 나가지 않게 한다.
- 52주 고저는 ``stock_ohlcv``(오늘 제외 최근 365일, 고가/저가가 있는 거래일 120일 이상)에서 하루 한 번 계산해 캐시.
  일봉이 없거나 모자라면 신고가·신저가 판정을 건너뛴다(수집 대상 ``watchlist``에 없는 종목은 일봉이 없을 수 있다).
- 키움 오류는 경고 로그만 남기고 이번 틱을 건너뛴다(예외를 밖으로 내지 않는다).
- 텔레그램은 백그라운드 태스크로 보낸다(타임아웃 5초) — 틱을 막지 않는다.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Callable

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..clients.kiwoom import KiwoomClient
from ..freshness import KST, is_trading_day
from ..models import AlertEvent, WatchItem
from ..notify.telegram import send_telegram
from ..quant.watch_alerts import change_5m_pct, evaluate, rebuild_state_from_events

logger = logging.getLogger(__name__)

MAX_WATCH_ITEMS = 20
SESSION_START = dt.time(9, 0, 0)
SESSION_END = dt.time(15, 30, 59)
MIN_52W_DAYS = 120

# ---- 인메모리 상태 (이 프로세스 한정) ----
_QUOTES: dict[str, dict] = {}  # code -> 시세 dict(+ change_5m)
_FETCHED_AT: dt.datetime | None = None  # 마지막 성공 시각
_STATES: dict[str, dict] = {}
_REBUILT_DAY: dt.date | None = None
_HL52: dict = {"day": None, "data": {}}  # data: code -> (hi, lo) | None
_pending: set[asyncio.Task] = set()


def reset_memory() -> None:
    """인메모리 상태 초기화 — 프로세스 재시작 재현(테스트)용."""
    global _FETCHED_AT, _REBUILT_DAY
    _QUOTES.clear()
    _STATES.clear()
    _HL52.update({"day": None, "data": {}})
    _FETCHED_AT = None
    _REBUILT_DAY = None


def get_cache() -> tuple[dict[str, dict], dt.datetime | None]:
    return _QUOTES, _FETCHED_AT


async def drain_notifications() -> None:
    """진행 중인 백그라운드 전송을 기다린다(테스트·종료용)."""
    if _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)


def in_session(now: dt.datetime) -> bool:
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    return is_trading_day(now.date()) and SESSION_START <= now.time() <= SESSION_END


async def _load_52w(session: AsyncSession, codes: list[str], day: dt.date) -> None:
    """캐시에 없는 종목의 52주 고저를 채운다. 거래일 120일 미만이면 None."""
    if _HL52["day"] != day:
        _HL52.update({"day": day, "data": {}})
    missing = [c for c in codes if c not in _HL52["data"]]
    if not missing:
        return
    rows = await session.execute(
        text(
            "SELECT code, max(high), min(low), count(*) FROM stock_ohlcv "
            "WHERE code = ANY(:codes) AND date < :today AND date >= :since "
            "AND high IS NOT NULL AND low IS NOT NULL GROUP BY code"
        ),
        {"codes": missing, "today": day, "since": day - dt.timedelta(days=365)},
    )
    found = {r[0]: (float(r[1]), float(r[2]), int(r[3])) for r in rows}
    for c in missing:
        v = found.get(c)
        _HL52["data"][c] = (v[0], v[1]) if v and v[2] >= MIN_52W_DAYS else None


async def _rebuild_if_needed(session: AsyncSession, day: dt.date) -> None:
    """프로세스 시작 후(또는 날짜 전환 후) 첫 틱에 오늘의 알림 기록으로 하루 1회 플래그를 복원한다."""
    global _REBUILT_DAY
    if _REBUILT_DAY == day:
        return
    start = dt.datetime.combine(day, dt.time(0, 0), tzinfo=KST)
    rows = (
        await session.execute(
            select(AlertEvent.code, AlertEvent.ts, AlertEvent.detail).where(AlertEvent.ts >= start)
        )
    ).all()
    by_code: dict[str, list[dict]] = {}
    for code, ts, detail in rows:
        by_code.setdefault(code, []).append({"ts": ts, "detail": detail})
    for code, evs in by_code.items():
        _STATES[code] = rebuild_state_from_events(evs, day.isoformat())
    _REBUILT_DAY = day


def _spawn_notify(send: Callable, text_: str) -> None:
    task = asyncio.create_task(send(text_))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def run_watch_tick(
    session: AsyncSession,
    client_factory: Callable = KiwoomClient,
    now: dt.datetime | None = None,
    send: Callable = send_telegram,
) -> dict:
    """한 틱. 반환: {"ran": bool, "reason": str|None, "alerts": int} (테스트·로그용)."""
    global _FETCHED_AT
    now = now or dt.datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    if not in_session(now):
        return {"ran": False, "reason": "closed", "alerts": 0}

    items = (
        await session.execute(select(WatchItem).order_by(WatchItem.sort_order, WatchItem.created_at))
    ).scalars().all()
    if not items:
        return {"ran": False, "reason": "no_items", "alerts": 0}
    items = items[:MAX_WATCH_ITEMS]
    codes = [i.code for i in items]

    try:
        async with client_factory() as client:
            quotes = await client.get_watch_quotes(codes)
    except Exception as e:  # noqa: BLE001 - 인증·네트워크·TR 오류 모두 이번 틱만 건너뛴다
        logger.warning("watch-monitor: 시세 조회 실패, 이번 틱 건너뜀: %s", e)
        return {"ran": False, "reason": "kiwoom_error", "alerts": 0}

    day = now.date()
    await _rebuild_if_needed(session, day)
    await _load_52w(session, codes, day)

    by_code = {q["code"]: q for q in quotes}
    new_rows: list[AlertEvent] = []
    for it in items:
        q = by_code.get(it.code)
        if q is None:
            continue
        item = {
            "name": it.name,
            "target_up": float(it.target_up) if it.target_up is not None else None,
            "target_down": float(it.target_down) if it.target_down is not None else None,
        }
        hl = _HL52["data"].get(it.code)
        alerts, new_state = evaluate(
            _STATES.get(it.code), q, item, hl[0] if hl else None, hl[1] if hl else None, now
        )
        _STATES[it.code] = new_state
        # 직전 표본들 기준 5분 변화(방금 넣은 현재 표본 제외) — 화면용
        q = {**q, "change_5m": change_5m_pct(new_state["samples"][:-1], now, q["price"])}
        _QUOTES[it.code] = q
        for a in alerts:
            new_rows.append(
                AlertEvent(
                    ts=now, code=it.code, name=it.name, kind=a["kind"], message=a["message"],
                    price=a["price"], detail=json.dumps(a["detail"], ensure_ascii=False), read=False,
                )
            )
    _FETCHED_AT = now

    if new_rows:
        session.add_all(new_rows)
        await session.commit()
        for r in new_rows:
            _spawn_notify(send, f"[모니터] {r.message}")
    return {"ran": True, "reason": None, "alerts": len(new_rows)}
