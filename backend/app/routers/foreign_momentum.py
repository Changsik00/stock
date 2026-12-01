"""GET /api/markets/foreign-momentum — 외국인 지금 흐름 (PLAN.md Phase 5.137). 표시 전용, 매매 입력 아님.

intraday_sample의 외국인 누적 순매수(코스피·코스닥 현물, 선물)를 읽어 최근 10/30분 증감과 5분 버킷 증감을 만든다
(quant/foreign_momentum.py, 순수 함수). 외부 호출 없음. 응답은 30초 메모리 캐시.

시간 처리: KST 09:00 이전 표본(전일 잔여·사전 노이즈)은 세 시리즈 모두 버린다(선물도 일관성을 위해 동일).
오늘 표본이 없으면(09:00 전·휴장·주말) 표본이 있는 가장 최근 이전 날짜를 쓰고 is_today=false.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import time

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..market_hours import KST
from ..models import IntradaySample
from ..quant import foreign_momentum as fm

router = APIRouter()

CACHE_TTL_SECONDS = 30
SERIES_KEYS = {"kospi": "flow_kospi_외국인", "kosdaq": "flow_kosdaq_외국인", "futures": "futures_외국인"}

_cache: dict[str, object] = {"ts": 0.0, "data": None}
_lock = asyncio.Lock()


def _now_kst() -> dt.datetime:
    """현재 KST 시각 — 테스트에서 가짜 시계로 바꾼다."""
    return dt.datetime.now(KST)


async def _load(session: AsyncSession, now: dt.datetime) -> tuple[dt.date, dict[str, list[fm.Point]]]:
    """대상 날짜와 시리즈별 09:00 이후 표본. 오늘 표본이 없으면 직전 표본 있는 날짜."""
    today = now.date()
    start = dt.datetime.combine(today, dt.time(0, 0), tzinfo=KST) - dt.timedelta(days=10)
    rows = (
        await session.execute(
            select(IntradaySample.series_key, IntradaySample.time, IntradaySample.value)
            .where(IntradaySample.series_key.in_(list(SERIES_KEYS.values())), IntradaySample.time >= start, IntradaySample.time <= now)  # 현재 시각 이후 표본은 아직 없는 것으로 본다
            .order_by(IntradaySample.time)
        )
    ).all()
    by_day: dict[dt.date, dict[str, list[fm.Point]]] = {}
    for key, ts, val in rows:
        t = ts.astimezone(KST)
        if t.time() < fm.SESSION_OPEN or val is None:
            continue
        by_day.setdefault(t.date(), {}).setdefault(key, []).append((t, float(val)))
    if not by_day:
        return today, {}
    day = max(by_day)
    return day, by_day[day]


async def _compute(session: AsyncSession) -> dict:
    now = _now_kst()
    today = now.date()
    day, series_pts = await _load(session, now)
    series = {name: fm.summarize(series_pts.get(key, [])) for name, key in SERIES_KEYS.items()}
    last_times = [s["last_time"] for s in series.values() if s]
    return {
        "date": day.isoformat(),
        "is_today": day == today and bool(series_pts),
        "as_of": max(last_times) if last_times else None,
        "series": series,
        "thresholds": {"neutral_band_million": fm.NEUTRAL_BAND_MILLION, "bucket_minutes": fm.BUCKET_MINUTES},
    }


@router.get("/api/markets/foreign-momentum")
async def foreign_momentum(session: AsyncSession = Depends(get_session)) -> dict:
    """외국인 지금 흐름(최근 10/30분 증감·5분 버킷). 참고용."""
    async with _lock:
        now = time.monotonic()
        if _cache["data"] is not None and now - _cache["ts"] < CACHE_TTL_SECONDS:
            return _cache["data"]  # type: ignore[return-value]
        data = await _compute(session)
        _cache.update(ts=now, data=data)
        return data
