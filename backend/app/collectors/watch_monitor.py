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
- **2단계(1분봉·보유)**: 같은 틱에서 ① 1분봉 알림(Phase 5.145: 오늘 기준 추세 전환·오늘 고가/저가 — 건별 거래량·교차·5분 급변 알림은 폐지) — ka10080은 자동매매(1회/분)·지수 분봉
  잡과 버킷을 공유하므로 틱당 최대 ``BARS_PER_TICK``(4)종목만, 마지막 실호출이 오래된 종목부터 라운드로빈으로 읽는다
  (20종목 ≈ 60초에 한 바퀴, 분당 최대 24회). 종목당 최소 ``BAR_MIN_GAP_SEC``(55초) 간격이고, 데이터는
  ``routers.stocks._warm_stock_intraday``(60초 캐시, 자동매매와 같은 소스)라 캐시 적중은 API 비용이 없다.
  ② 보유 종목 수익률 — kt00018(읽기 전용) ``HOLDINGS_POLL_SEC``(60)초마다 1회. 보유 종목은 관심 목록에 없어도 알린다.
  1분봉·보유 오류는 해당 종목/틱만 건너뛴다. **주문은 일절 내지 않는다.**
- **묶음(Phase 5.145)**: 한 틱에서 같은 종목의 시세·1분봉·보유 알림은 ``bundle_alerts``로 AlertEvent 1행·텔레그램 1통에 묶는다.
  1분봉 추세 상태가 없는 종목(재시작·신규)의 첫 평가는 오늘 봉을 조용히 리플레이해 알림이 쏟아지지 않는다.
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
from . import direct_trader
from ..freshness import KST, is_trading_day
from ..models import AlertEvent, WatchItem
from ..notify.telegram import send_telegram
from ..quant.watch_alerts import (
    bar_status,
    bundle_alerts,
    change_5m_pct,
    evaluate,
    evaluate_bars,
    evaluate_holding,
    rebuild_state_from_events,
    telegram_text,
)

logger = logging.getLogger(__name__)

MAX_WATCH_ITEMS = 20
SESSION_START = dt.time(9, 0, 0)
SESSION_END = dt.time(15, 30, 59)
MIN_52W_DAYS = 120
BARS_PER_TICK = 4  # 틱(10초)당 1분봉을 읽는 최대 종목 수 — ka10080 공유 버킷 보호
BAR_MIN_GAP_SEC = 55  # 같은 종목 1분봉 실호출 최소 간격(캐시 TTL 60초보다 약간 짧게, 틱 지터 흡수)
HOLDINGS_POLL_SEC = 60
HOLDINGS_POLL_TOLERANCE_SEC = 2  # 스케줄러 지터로 60초가 59.98초가 돼도 한 틱 밀리지 않게

# ---- 인메모리 상태 (이 프로세스 한정) ----
_QUOTES: dict[str, dict] = {}  # code -> 시세 dict(+ change_5m)
_EXTRA_QUOTES: dict[str, dict] = {}  # 관심 종목이 아닌 보유 직접 매매 종목 시세(Phase 5.142 2단계)
_FETCHED_AT: dt.datetime | None = None  # 마지막 성공 시각
_STATES: dict[str, dict] = {}
_REBUILT_DAY: dt.date | None = None
_HL52: dict = {"day": None, "data": {}}  # data: code -> (hi, lo) | None
_pending: set[asyncio.Task] = set()
# 2단계 상태
_BARS_INFO: dict[str, dict] = {}  # code -> {"bar_time","vol_ratio","zscore","n_bars","evaluated_at"}
_BAR_FETCHED: dict[str, dt.datetime] = {}  # code -> 마지막 1분봉 실호출(시도) 시각
_BAR_CACHED_AT: dict[str, str] = {}  # code -> 마지막으로 본 intraday payload의 cached_at(캐시 적중 판별)
_HOLDINGS: dict = {"items": [], "fetched_at": None}
_HOLD_LAST_POLL: dt.datetime | None = None
_EPOCH = dt.datetime(2000, 1, 1, tzinfo=KST)  # 정렬용 '아주 오래전'


def reset_memory() -> None:
    """인메모리 상태 초기화 — 프로세스 재시작 재현(테스트)용."""
    global _FETCHED_AT, _REBUILT_DAY, _HOLD_LAST_POLL
    _BARS_INFO.clear()
    _BAR_FETCHED.clear()
    _BAR_CACHED_AT.clear()
    _HOLDINGS.update({"items": [], "fetched_at": None})
    _HOLD_LAST_POLL = None
    _QUOTES.clear()
    _EXTRA_QUOTES.clear()
    _STATES.clear()
    _HL52.update({"day": None, "data": {}})
    _FETCHED_AT = None
    _REBUILT_DAY = None


def get_cache() -> tuple[dict[str, dict], dt.datetime | None]:
    return _QUOTES, _FETCHED_AT


def get_quote(code: str) -> dict | None:
    """종목 시세 — 관심 종목 캐시, 없으면 보유 직접 매매 종목 캐시."""
    return _QUOTES.get(code) or _EXTRA_QUOTES.get(code)


def get_bars_info() -> dict[str, dict]:
    return _BARS_INFO


def get_holdings() -> dict:
    return _HOLDINGS


def forget_code(code: str) -> None:
    """관심 종목 삭제 시 그 종목의 인메모리 상태를 지운다."""
    for d in (_QUOTES, _STATES, _BARS_INFO, _BAR_FETCHED, _BAR_CACHED_AT):
        d.pop(code, None)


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


async def _default_bars_source(code: str) -> dict:
    """자동매매와 같은 1분봉 소스(60초 캐시된 ka10080). 라우터 모듈은 순환 import를 피하려고 호출 시점에 가져온다."""
    from ..routers.stocks import _warm_stock_intraday

    return await _warm_stock_intraday(code, 1)


def _parse_cached_at(payload: dict) -> dt.datetime | None:
    raw = payload.get("cached_at")
    if not raw:
        return None
    try:
        t = dt.datetime.fromisoformat(raw)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _bundle_rows(now: dt.datetime, raw: list[tuple[str, str, dict]]) -> list[tuple[AlertEvent, bool]]:
    """(code, name, alert) 목록을 종목별로 묶어 (AlertEvent, 머리글 형식 여부) 목록으로. 종목 순서는 처음 나온 순."""
    by_code: dict[str, tuple[str, list[dict]]] = {}
    for code, name, a in raw:
        by_code.setdefault(code, (name, []))[1].append(a)
    out: list[tuple[AlertEvent, bool]] = []
    for code, (name, als) in by_code.items():
        b = bundle_alerts(name, als)
        if b is not None:
            out.append((_event_row(now, code, name, b), bool(b.get("headline"))))
    return out


def _event_row(now: dt.datetime, code: str, name: str, a: dict) -> AlertEvent:
    return AlertEvent(
        ts=now, code=code, name=name, kind=a["kind"], message=a["message"],
        price=a["price"], detail=json.dumps(a["detail"], ensure_ascii=False), read=False,
    )


async def _run_bars(items: list[WatchItem], now: dt.datetime, bars_source: Callable) -> list[tuple[str, str, dict]]:
    """1분봉 알림(추세 전환·오늘 고가/저가, 묶음 전 원본 (code, name, alert)) — 틱당 최대 BARS_PER_TICK종목, 실호출이 오래된 종목부터(없으면 먼저). 종목별 오류는 그 종목만 건너뛴다."""
    eligible = [
        it for it in items
        if it.code not in _BAR_FETCHED or (now - _BAR_FETCHED[it.code]).total_seconds() >= BAR_MIN_GAP_SEC
    ]
    eligible.sort(key=lambda it: _BAR_FETCHED.get(it.code, _EPOCH))
    rows: list[tuple[str, str, dict]] = []
    for it in eligible[:BARS_PER_TICK]:
        try:
            payload = await bars_source(it.code)
        except Exception as e:  # noqa: BLE001 - 429·네트워크·502 모두 이 종목만 건너뛴다
            _BAR_FETCHED[it.code] = now  # 실패해도 간격을 둔다(오류 중인 소스를 두드리지 않음)
            logger.warning("watch-monitor: %s 1분봉 조회 실패, 건너뜀: %s", it.code, e)
            continue
        cached_at_raw = payload.get("cached_at")
        if cached_at_raw is None or _BAR_CACHED_AT.get(it.code) != cached_at_raw:
            _BAR_FETCHED[it.code] = now  # 새로 받은 데이터 — 캐시 적중이면 갱신하지 않아 다음 틱에 다시 시도한다
        _BAR_CACHED_AT[it.code] = cached_at_raw
        bars = payload.get("bars") or []
        as_of = _parse_cached_at(payload) or now
        try:
            alerts, new_state = evaluate_bars(_STATES.get(it.code), it.name, bars, now, as_of)
        except Exception as e:  # noqa: BLE001
            logger.warning("watch-monitor: %s 1분봉 판정 실패, 건너뜀: %s", it.code, e)
            continue
        _STATES[it.code] = new_state
        info = bar_status(bars, now, as_of)
        if info:
            _BARS_INFO[it.code] = {**info, "evaluated_at": now, "trend": new_state.get("trend_snap")}
        for a in alerts:
            rows.append((it.code, it.name, a))
    return rows


async def _run_holdings(now: dt.datetime, client_factory: Callable) -> list[tuple[str, str, dict]]:
    """보유 종목(kt00018, 읽기 전용)을 60초마다 읽어 수익률 단계 알림을 낸다. 오류 시 이전 캐시 유지."""
    global _HOLD_LAST_POLL
    if _HOLD_LAST_POLL is not None and (
        (now - _HOLD_LAST_POLL).total_seconds() < HOLDINGS_POLL_SEC - HOLDINGS_POLL_TOLERANCE_SEC
    ):
        return []
    _HOLD_LAST_POLL = now  # 실패해도 다음 호출은 1분 뒤
    try:
        async with client_factory() as client:
            holdings = await client.get_account_holdings()
    except Exception as e:  # noqa: BLE001
        logger.warning("watch-monitor: 보유 종목 조회 실패, 이전 값 유지: %s", e)
        return []
    _HOLDINGS["items"] = holdings
    _HOLDINGS["fetched_at"] = now
    rows: list[tuple[str, str, dict]] = []
    for h in holdings:
        alerts, st = evaluate_holding(_STATES.get(h["code"]), h, now)
        _STATES[h["code"]] = st
        for a in alerts:
            rows.append((h["code"], h["name"], a))
    return rows


async def run_watch_tick(
    session: AsyncSession,
    client_factory: Callable = KiwoomClient,
    now: dt.datetime | None = None,
    send: Callable = send_telegram,
    bars_source: Callable | None = None,
) -> dict:
    """한 틱. 반환: {"ran": bool, "reason": str|None, "alerts": int} (테스트·로그용)."""
    global _FETCHED_AT
    now = now or dt.datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    if not in_session(now):
        return {"ran": False, "reason": "closed", "alerts": 0}
    bars_source = bars_source or _default_bars_source

    items = (
        await session.execute(select(WatchItem).order_by(WatchItem.sort_order, WatchItem.created_at))
    ).scalars().all()[:MAX_WATCH_ITEMS]
    codes = [i.code for i in items]
    day = now.date()
    raw_alerts: list[tuple[str, str, dict]] = []  # 묶기 전 알림(종목별로 한 건으로 묶는다)
    ran, reason = bool(items), None if items else "no_items"

    # Phase 5.142 2단계 — 보유 직접 매매 종목은 관심 종목이 아니어도 같은 조회에 넣는다(조회 횟수 증가 없음, 20종목씩 나눔)
    extra_codes = [c for c in await direct_trader.open_position_codes(session) if c not in codes]
    fetch_codes = codes + extra_codes
    quotes: list[dict] = []
    if fetch_codes:
        try:
            async with client_factory() as client:
                for i in range(0, len(fetch_codes), MAX_WATCH_ITEMS):
                    quotes += await client.get_watch_quotes(fetch_codes[i : i + MAX_WATCH_ITEMS])
        except Exception as e:  # noqa: BLE001 - 인증·네트워크·TR 오류 모두 이번 틱의 시세만 건너뛴다
            logger.warning("watch-monitor: 시세 조회 실패, 이번 틱 건너뜀: %s", e)
            quotes = []
            if items:
                ran, reason = False, "kiwoom_error"
    fresh = {q["code"]: q for q in quotes}  # 이번 틱에 새로 받은 시세(청산 감시용)
    for c in extra_codes:
        if c in fresh:
            _EXTRA_QUOTES[c] = fresh[c]
    for c in list(_EXTRA_QUOTES):
        if c not in extra_codes:
            _EXTRA_QUOTES.pop(c, None)

    await _rebuild_if_needed(session, day)

    if items and ran:
        await _load_52w(session, codes, day)
        by_code = {q["code"]: q for q in quotes}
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
                raw_alerts.append((it.code, it.name, a))
        _FETCHED_AT = now

    # 2단계 — 시세 실패와 무관하게 1분봉·보유를 각각 시도(서로 독립)
    if items:
        raw_alerts += await _run_bars(items, now, bars_source)
    raw_alerts += await _run_holdings(now, client_factory)

    bundled = _bundle_rows(now, raw_alerts)
    new_rows = [r for r, _ in bundled]
    if new_rows:
        session.add_all(new_rows)
        await session.commit()
        for r, headline in bundled:
            _spawn_notify(send, telegram_text(r.kind, r.message, source="모니터", headline=headline))

    # Phase 5.142 2단계 — 직접 매매 청산 감시(스위치 꺼짐이면 아무것도 안 한다). 실패해도 모니터 틱은 계속된다.
    try:
        await direct_trader.run_exit_watch(session, fresh, now, send)
    except Exception:  # noqa: BLE001
        logger.exception("watch-monitor: 직접 매매 청산 감시 오류")
    return {"ran": ran, "reason": reason, "alerts": len(new_rows)}
