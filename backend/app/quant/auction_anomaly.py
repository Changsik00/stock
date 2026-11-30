"""동시호가 이상징후 모니터 — 순수 함수 (PLAN.md Phase 5.135). 표시·증거 수집 전용, 매매 입력 아님.

종가 동시호가: 1520 분봉이 단일가 직전 가격, 1530 분봉이 단일가(가격·거래량).
  close_jump_pct = c1530 / c1520 - 1,  close_vol_ratio = v1530 / mean(14:00~15:19 분봉 거래량)
시가 동시호가: open_gap_pct = 0900 분봉 시가 / 직전 거래일 종가 - 1.
이상 판정: 직전 WINDOW 거래일(당일 제외) |값|의 95퍼센타일 이상이면 flagged (이력 MIN_HISTORY일 미만이면 판정 안 함).
DB를 모르는 순수 함수라 평범한 리스트·dict로 테스트한다.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Callable

from ..krx_calendar import is_krx_closed

WINDOW = 60  # 비교 구간(직전 거래일 수)
MIN_HISTORY = 20  # 판정에 필요한 최소 이력 일수
PCTL = 95.0
VOL_FROM, VOL_TO = "1400", "1519"  # 거래량 배수 분모 구간(분봉 time, 양끝 포함)
MIN_VOL_BARS = 30  # 분모 평균에 필요한 최소 분봉 수
METRICS = ("close_jump_pct", "close_vol_ratio", "open_gap_pct")
# 이상 목록(flagged_any) 기준은 마감 동시호가 지표만 — 시가 갭은 밤사이 뉴스로 흔히 커져 목록을 흐린다(5.135 검토)
LIST_METRICS = ("close_jump_pct", "close_vol_ratio")
MSCI_MONTHS = (2, 5, 8, 11)


def percentile(values: list[float], pct: float) -> float:
    """선형 보간 퍼센타일(numpy 기본과 동일). values 비어 있으면 ValueError."""
    s = sorted(values)
    if not s:
        raise ValueError("empty")
    k = (len(s) - 1) * pct / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def judge_value(value: float | None, history: list[float | None]) -> dict:
    """|value|를 직전 이력의 |값| 분포와 비교. history는 None 포함 가능(제외).

    반환: flagged(bool|None — 이력 부족이면 None), threshold, top_pct(이력 중 |값|이 이 값 이상인 비율, 최소 1), n.
    """
    hist = [abs(h) for h in history if h is not None]
    if value is None or len(hist) < MIN_HISTORY:
        return {"flagged": None if value is not None else False, "threshold": None, "top_pct": None, "n": len(hist)}
    thr = percentile(hist, PCTL)
    a = abs(value)
    ge = sum(1 for h in hist if h >= a)
    return {
        "flagged": a >= thr,
        "threshold": thr,
        "top_pct": max(1, round(ge / len(hist) * 100)),
        "n": len(hist),
    }


def close_metrics(bars: list[dict]) -> dict:
    """하루치 분봉 [{time, open, close, volume}] → 종가 동시호가 지표. 값이 없으면 None."""
    by_time = {b["time"]: b for b in bars}
    b1520, b1530 = by_time.get("1520"), by_time.get("1530")
    out = {"c1520": None, "c1530": None, "v1530": None, "close_jump_pct": None, "close_vol_ratio": None}
    if b1520 and b1520.get("close"):
        out["c1520"] = float(b1520["close"])
    if b1530 and b1530.get("close"):
        out["c1530"] = float(b1530["close"])
        out["v1530"] = float(b1530["volume"]) if b1530.get("volume") is not None else None
    if out["c1520"] and out["c1530"]:
        out["close_jump_pct"] = (out["c1530"] / out["c1520"] - 1) * 100
    vols = [float(b["volume"]) for b in bars if VOL_FROM <= b["time"] <= VOL_TO and b.get("volume") is not None]
    if out["v1530"] is not None and len(vols) >= MIN_VOL_BARS:
        avg = sum(vols) / len(vols)
        if avg > 0:
            out["close_vol_ratio"] = out["v1530"] / avg
    return out


def open_gap_pct(open0900: float | None, prev_close_intraday: float | None, prev_close_daily: float | None) -> float | None:
    """시가 갭(%). 기준가는 직전 거래일 1530 분봉 종가, 없으면 일봉 종가."""
    prev = prev_close_intraday or prev_close_daily
    if not open0900 or not prev:
        return None
    return (float(open0900) / float(prev) - 1) * 100


def _second_thursday(d: dt.date) -> bool:
    return d.weekday() == 3 and 8 <= d.day <= 14


def is_last_trading_day_of_month(
    d: dt.date, trading_dates: set[dt.date], closed: Callable[[dt.date], bool] = is_krx_closed
) -> bool:
    """d가 그 달 마지막 거래일인가. 데이터 마지막 날 이후는 휴장일 달력(closed)으로 판정."""
    last_data = max(trading_dates) if trading_dates else d
    cur = d + dt.timedelta(days=1)
    while cur.month == d.month:
        if cur in trading_dates:
            return False
        if cur > last_data and not closed(cur):
            return False
        cur += dt.timedelta(days=1)
    return True


def calendar_tags(d: dt.date, trading_dates: set[dt.date], closed: Callable[[dt.date], bool] = is_krx_closed) -> list[str]:
    """옵션만기(둘째 목요일) / 월말 / MSCI 정기변경(추정: 2·5·8·11월 마지막 거래일)."""
    tags: list[str] = []
    if _second_thursday(d):
        tags.append("옵션만기")
    if is_last_trading_day_of_month(d, trading_dates, closed):
        tags.append("월말")
        if d.month in MSCI_MONTHS:
            tags.append("MSCI 정기변경(추정)")
    return tags


def build_series(days: list[dict]) -> list[dict]:
    """날짜 오름차순 days → 일별 지표 + 판정.

    입력 day: {date, open0900, prev_close_intraday, prev_close_daily, bars:[...], close(종가, 팔로스루용), final(bool: 종가 동시호가 확정)}
    final=False(장 마감 전)이면 종가 동시호가 지표는 비운다(미확정 값 사용 금지).
    반환 각 항목: date, 지표 3개, ``judge`` {metric: judge_value 결과}, flagged_any(bool), close.
    판정 이력은 직전 WINDOW개 항목(당일 제외)의 해당 지표 값.
    """
    rows: list[dict] = []
    for d in days:
        cm = close_metrics(d.get("bars") or []) if d.get("final", True) else close_metrics([])
        rows.append(
            {
                "date": d["date"],
                **cm,
                "open_gap_pct": open_gap_pct(d.get("open0900"), d.get("prev_close_intraday"), d.get("prev_close_daily")),
                "close": d.get("close"),
                "open": d.get("open0900"),
            }
        )
    for i, r in enumerate(rows):
        prev = rows[max(0, i - WINDOW) : i]
        r["judge"] = {m: judge_value(r[m], [p[m] for p in prev]) for m in METRICS}
        r["flagged_any"] = any(r["judge"][m]["flagged"] is True for m in LIST_METRICS)
    return rows


def follow_through(rows: list[dict], i: int) -> dict:
    """rows[i] 이후 흐름: 다음 거래일 시가 갭·종가 변화, 3거래일 뒤 종가 변화(%). 아직 없으면 None."""
    base = rows[i].get("close")

    def chg(a, b):
        return (float(a) / float(b) - 1) * 100 if a and b else None

    nxt = rows[i + 1] if i + 1 < len(rows) else None
    d3 = rows[i + 3] if i + 3 < len(rows) else None
    return {
        "next_open_gap_pct": chg(nxt["open"], base) if nxt else None,
        "next_close_pct": chg(nxt["close"], base) if nxt else None,
        "close_3d_pct": chg(d3["close"], base) if d3 else None,
    }
