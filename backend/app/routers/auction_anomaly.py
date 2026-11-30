"""GET /api/markets/auction-anomaly — 동시호가 이상징후 모니터 (PLAN.md Phase 5.135). 표시 전용, 매매 신호 아님.

index_intraday_bar(001 코스피 / 101 코스닥)의 0900·1400~1530 분봉으로 종가 동시호가 변동·거래량 배수와
시가 갭을 계산하고(quant/auction_anomaly.py, 순수 함수) 직전 60거래일 95퍼센타일과 비교한다.
외부 호출 없음. 응답은 60초 메모리 캐시.

시간 처리: 1530 분봉은 15:40 확정 실행 전엔 미확정이라, 오늘 종가 동시호가는 now_kst >= 15:41 일 때만 쓴다.
(그 전의 오늘은 시가 갭만 09:01 이후 ``today_open`` 으로 따로 내려준다.)
"""

from __future__ import annotations

import asyncio
import datetime as dt
import time

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..market_hours import KST
from ..models import IndexIntradayBar, IndexOhlcv, MarketFlow
from ..quant import auction_anomaly as aa

router = APIRouter()

CACHE_TTL_SECONDS = 60
CLOSE_FINAL_TIME = dt.time(15, 41)  # 15:40 분봉 확정 실행 직후
OPEN_VALID_TIME = dt.time(9, 1)
MAX_FLAGGED = 20
MAX_DAYS = 120
INDEXES = {"kospi": ("001", "kospi"), "kosdaq": ("101", "kosdaq")}

_cache: dict[str, object] = {"ts": 0.0, "days": None, "data": None}
_lock = asyncio.Lock()


def _now_kst() -> dt.datetime:
    """현재 KST 시각 — 테스트에서 가짜 시계로 바꾼다."""
    return dt.datetime.now(KST)


async def _load_index(session: AsyncSession, code: str, daily_market: str, today: dt.date, final_now: bool, limit_dates: int) -> list[dict]:
    """한 지수의 일별 입력(build_series용). 날짜 오름차순."""
    date_rows = (
        await session.execute(
            select(IndexIntradayBar.date).where(IndexIntradayBar.code == code).distinct().order_by(IndexIntradayBar.date.desc()).limit(limit_dates)
        )
    ).scalars().all()
    if not date_rows:
        return []
    dates = sorted(date_rows)
    bar_rows = (
        await session.execute(
            select(IndexIntradayBar.date, IndexIntradayBar.time, IndexIntradayBar.open, IndexIntradayBar.close, IndexIntradayBar.volume).where(
                IndexIntradayBar.code == code,
                IndexIntradayBar.date >= dates[0],
                (IndexIntradayBar.time == "0900") | (IndexIntradayBar.time >= "1400"),
            )
        )
    ).all()
    bars: dict[dt.date, list[dict]] = {}
    for d, t, o, c, v in bar_rows:
        bars.setdefault(d, []).append({"time": t, "open": o, "close": c, "volume": v})
    daily = {
        d: float(c)
        for d, c in (
            await session.execute(select(IndexOhlcv.date, IndexOhlcv.close).where(IndexOhlcv.market == daily_market, IndexOhlcv.close.isnot(None)))
        ).all()
    }
    out: list[dict] = []
    prev_date: dt.date | None = None
    prev_1530: float | None = None
    for d in dates:
        bl = bars.get(d, [])
        by_t = {b["time"]: b for b in bl}
        b0900, b1530 = by_t.get("0900"), by_t.get("1530")
        final = d < today or (d == today and final_now)
        c1530 = float(b1530["close"]) if (final and b1530 and b1530["close"] is not None) else None
        # 종가: 확정된 1530 분봉 종가, 없으면 일봉 종가
        close = c1530 if c1530 is not None else (daily.get(d) if final else None)
        out.append(
            {
                "date": d,
                "open0900": float(b0900["open"]) if b0900 and b0900["open"] is not None else None,
                "prev_close_intraday": prev_1530,
                "prev_close_daily": daily.get(prev_date) if prev_date else None,
                "bars": bl,
                "final": final,
                "close": close,
            }
        )
        prev_date = d
        prev_1530 = c1530
    return out


async def _flows(session: AsyncSession, dates: list[dt.date]) -> dict[dt.date, dict]:
    rows = (
        await session.execute(
            select(MarketFlow.date, MarketFlow.market, MarketFlow.net_value).where(
                MarketFlow.investor == "외국인",
                MarketFlow.market.in_(("kospi", "kosdaq", "k200_futures")),
                MarketFlow.date.in_(dates),
            )
        )
    ).all()
    out: dict[dt.date, dict] = {}
    for d, m, v in rows:
        out.setdefault(d, {})[m] = int(v) if v is not None else None
    return out


def _metric_payload(r: dict, ft: dict | None = None) -> dict:
    j = r["judge"]
    p = {
        "close_jump_pct": r["close_jump_pct"],
        "close_vol_ratio": r["close_vol_ratio"],
        "open_gap_pct": r["open_gap_pct"],
        "c1520": r["c1520"],
        "c1530": r["c1530"],
        "v1530": r["v1530"],
        "flags": {m: j[m]["flagged"] for m in aa.METRICS},
        "top_pct": {m: j[m]["top_pct"] for m in aa.METRICS},
        "history_days": {m: j[m]["n"] for m in aa.METRICS},
    }
    if ft is not None:
        p["follow"] = ft
    return p


async def _compute(session: AsyncSession, days: int) -> dict:
    now = _now_kst()
    today = now.date()
    final_now = now.time() >= CLOSE_FINAL_TIME
    limit_dates = days + aa.WINDOW + 5
    thresholds = {"pctl": aa.PCTL, "window_days": aa.WINDOW, "min_history_days": aa.MIN_HISTORY}
    series: dict[str, list[dict]] = {}
    for key, (code, daily_market) in INDEXES.items():
        inp = await _load_index(session, code, daily_market, today, final_now, limit_dates)
        series[key] = aa.build_series(inp)
    empty = {"asof_date": None, "latest": None, "flagged": [], "today_open": None, "thresholds": thresholds}
    if not series["kospi"]:
        return empty

    # 최신 확정일: 1530 분봉이 있고(오늘이면 15:41 이후) 종가 동시호가 지표가 계산된 마지막 날
    def latest_idx(rows: list[dict]) -> int | None:
        for i in range(len(rows) - 1, -1, -1):
            if rows[i]["close_jump_pct"] is not None:
                return i
        return None

    ki = latest_idx(series["kospi"])
    if ki is None:
        return empty
    asof = series["kospi"][ki]["date"]
    all_dates = sorted({r["date"] for rows in series.values() for r in rows})
    trading_dates = set(all_dates)
    flow_by_date = await _flows(session, all_dates)

    def context(d: dt.date) -> dict:
        f = flow_by_date.get(d, {})
        return {
            "foreign_kospi": f.get("kospi"),
            "foreign_kosdaq": f.get("kosdaq"),
            "foreign_futures": f.get("k200_futures"),
            "tags": aa.calendar_tags(d, trading_dates),
        }

    def by_date(rows: list[dict]) -> dict[dt.date, int]:
        return {r["date"]: i for i, r in enumerate(rows)}

    idx = {k: by_date(v) for k, v in series.items()}
    latest = {"date": asof.isoformat(), **context(asof)}
    for key, rows in series.items():
        i = idx[key].get(asof)
        latest[key] = _metric_payload(rows[i], aa.follow_through(rows, i)) if i is not None else None

    ref_dates = [r["date"] for r in series["kospi"] if r["date"] <= asof][-days:]
    flagged = []
    for d in sorted(ref_dates, reverse=True):
        item = {"date": d.isoformat(), **context(d)}
        any_flag = False
        for key, rows in series.items():
            i = idx[key].get(d)
            if i is None:
                item[key] = None
                continue
            any_flag = any_flag or rows[i]["flagged_any"]
            item[key] = _metric_payload(rows[i], aa.follow_through(rows, i))
        if any_flag:
            flagged.append(item)
        if len(flagged) >= MAX_FLAGGED:
            break

    # 오늘 시가 갭(장중 09:01 이후, 종가 동시호가 확정 전): 최신 확정일이 오늘이 아닐 때만
    today_open = None
    if today > asof and now.time() >= OPEN_VALID_TIME:
        cand = {}
        for key, rows in series.items():
            r = rows[-1] if rows else None
            if r and r["date"] == today and r["open_gap_pct"] is not None:
                cand[key] = {
                    "open_gap_pct": r["open_gap_pct"],
                    "flag": r["judge"]["open_gap_pct"]["flagged"],
                    "top_pct": r["judge"]["open_gap_pct"]["top_pct"],
                }
        if cand:
            today_open = {"date": today.isoformat(), **cand}
    return {
        "asof_date": asof.isoformat(),
        "latest": latest,
        "flagged": flagged,
        "today_open": today_open,
        "thresholds": thresholds,
    }


@router.get("/api/markets/auction-anomaly")
async def auction_anomaly(days: int = Query(60, ge=10, le=MAX_DAYS), session: AsyncSession = Depends(get_session)) -> dict:
    """동시호가 이상징후(종가 동시호가 변동·거래량 배수·시가 갭 vs 직전 60거래일 95퍼센타일). 참고용."""
    async with _lock:
        now = time.monotonic()
        if _cache["data"] is not None and _cache["days"] == days and now - _cache["ts"] < CACHE_TTL_SECONDS:
            return _cache["data"]  # type: ignore[return-value]
        data = await _compute(session, days)
        _cache.update(ts=now, days=days, data=data)
        return data
