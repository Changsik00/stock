"""외국인 지금 흐름 — 누적 순매수 시계열의 최근 기울기 계산 (PLAN.md Phase 5.137). 표시 전용, 매매 입력 아님.

입력은 한 시리즈의 (KST datetime, 누적값[백만원]) 목록(시간 오름차순). DB·시계에 의존하지 않는 순수 함수다.
09:00 시가 동시호가 물량은 그날 첫 표본에 이미 들어 있으므로, 첫 표본을 기준점으로 삼아 증감·막대에서 뺀다.
"""

from __future__ import annotations

import datetime as dt

# 관망 판정 밴드(백만원) = 100억. 첫 값이며 아직 검증하지 않았다(2026-12-22경 적정성 검토, PLAN Phase 5.137 후속).
NEUTRAL_BAND_MILLION = 10000.0
BUCKET_MINUTES = 5
WINDOWS_MINUTES = (10, 30)
SESSION_OPEN = dt.time(9, 0)

Point = tuple[dt.datetime, float]


def value_at(points: list[Point], t: dt.datetime) -> float | None:
    """t 시각 이전(포함) 가장 최근 표본값. 그런 표본이 없으면 None."""
    found: float | None = None
    for ts, v in points:
        if ts <= t:
            found = v
        else:
            break
    return found


def delta_over(points: list[Point], minutes: int) -> float | None:
    """마지막 표본 − (마지막 시각 − minutes분) 이전 가장 최근 표본.

    규칙: 그 시각 이전(포함) 표본이 하나도 없으면(= 장 시작 후 아직 minutes분이 안 지남) None.
    첫 표본으로 대신 채우지 않는다 — UI가 delta_since_first(= since_open)로 따로 보여 준다.
    """
    if not points:
        return None
    last_t, last_v = points[-1]
    base = value_at(points, last_t - dt.timedelta(minutes=minutes))
    return None if base is None else last_v - base


def build_buckets(points: list[Point], bucket_minutes: int = BUCKET_MINUTES) -> list[dict]:
    """09:00 정렬 N분 버킷별 증감. 마지막 버킷은 진행 중(partial)일 수 있다.

    버킷은 (시작, 끝] 구간이며 delta = value_at(끝) − value_at(시작).
    시작 이전 표본이 없는 첫 버킷은 첫 표본값을 시작값으로 써서 시가 동시호가 물량을 뺀다.
    마지막 버킷의 끝값은 마지막 표본이다(끝 시각이 아직 안 지났으면 partial=True).
    """
    if not points:
        return []
    first_v = points[0][1]
    last_t = points[-1][0]
    open_t = dt.datetime.combine(last_t.date(), SESSION_OPEN, tzinfo=last_t.tzinfo)
    step = dt.timedelta(minutes=bucket_minutes)
    # (시작, 끝] 규칙: 끝 시각 정각 표본은 앞 버킷에 속한다. 09:00 이전은 첫 버킷으로 본다.
    elapsed = (last_t - open_t) / step
    last_idx = max(0, int(-(-elapsed // 1)) - 1)
    out: list[dict] = []
    for i in range(last_idx + 1):
        start = open_t + i * step
        end = start + step
        start_v = value_at(points, start)
        if start_v is None:
            start_v = first_v
        end_v = value_at(points, end)
        partial = last_t < end
        if end_v is None:  # 끝 이전 표본 없음(전부 이후) — 첫 표본 기준이라 증감 0
            end_v = first_v
        out.append({"start": start.strftime("%H:%M"), "delta": float(end_v - start_v), "partial": partial})
    return out


def classify(delta_30m: float | None, band: float = NEUTRAL_BAND_MILLION) -> str:
    """30분 증감으로 buying/selling/neutral, 값이 없으면 insufficient. 경계(±band 정확히)는 방향으로 본다."""
    if delta_30m is None:
        return "insufficient"
    if delta_30m >= band:
        return "buying"
    if delta_30m <= -band:
        return "selling"
    return "neutral"


def summarize(points: list[Point]) -> dict | None:
    """한 시리즈의 요약. 표본이 없으면 None."""
    if not points:
        return None
    last_t, cum = points[-1]
    open_value = points[0][1]
    since_open = cum - open_value
    d10 = delta_over(points, 10)
    d30 = delta_over(points, 30)
    return {
        "last_time": last_t.strftime("%H:%M"),
        "cum": float(cum),
        "open_value": float(open_value),
        "since_open": float(since_open),
        "delta_since_first": float(since_open),
        "delta_10m": d10,
        "delta_30m": d30,
        "per_min": None if d30 is None else d30 / 30,
        "state": classify(d30),
        "buckets": build_buckets(points),
    }
