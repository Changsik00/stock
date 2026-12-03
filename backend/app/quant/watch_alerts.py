"""모니터 탭 알림 판정 — 순수 함수(DB·네트워크·시계 없음, Phase 5.141 1단계).

``evaluate``는 (종목 이전 상태, 현재 시세, 종목 설정, 52주 고저, 현재 시각)을 받아
(발생한 알림 리스트, 새 상태)를 돌려준다. 시계는 호출자가 ``now``로 넣는다(가짜 시계 테스트용).

알림 종류
- ``target_up`` / ``target_down``: 사용자 목표가 교차. 직전 가격 < 목표 <= 현재(위), 직전 > 목표 >= 현재(아래).
  **그날 첫 관측은 교차로 치지 않는다**(직전 가격이 없음 — 프로세스 재시작·날짜 전환 직후 포함).
  반복 가능하되 쿨다운(10분)이 걸린다.
- ``surge`` / ``plunge``: 전일 대비 등락률이 처음 +3% / +5%(−3% / −5%) 이상이 될 때. 단계마다 하루 1회.
  3%를 건너뛰고 바로 5%를 넘으면 5% 알림 하나만 내고 3% 단계도 소진 처리한다.
- ``fast_move``: 최근 5분 변동 |Δ| >= 1.5%. 종목별 (시각, 가격) 링버퍼(약 6분 보관)를 쓴다.
  5분 창은 ``now - 300초`` 이후(경계 포함) 표본 중 가장 오래된 것을 기준으로 한다.
- ``limit_near``: 현재가 >= 상한가×0.97 또는 <= 하한가×1.03. 방향별 하루 1회.
- ``new_high_52w`` / ``new_low_52w``: 오늘 고가 > 52주 고가(오늘 제외), 오늘 저가 < 52주 저가. 하루 1회.
  52주 자료가 없으면(거래일 120일 미만) 호출자가 None을 넘기고 이 판정은 건너뛴다.
- 쿨다운: 같은 종목 + 같은 알림 키(``kind[:단계]``)는 ``COOLDOWN_MIN``(10분) 안에 반복하지 않는다.
  키에 단계를 넣은 이유: 3% 알림 직후 5분 안에 5%를 넘어도 놓치지 않기 위해서다.

상태(dict, JSON 직렬화 가능)::

    {"day": "YYYY-MM-DD", "last_price": float|None, "samples": [[epoch초, 가격], ...],
     "fired": {"surge_3": True, ...}, "last_alert": {"fast_move": epoch초, ...}}

날짜가 바뀌면(KST) 하루 단위 플래그·직전 가격·표본이 모두 초기화된다.
"""

from __future__ import annotations

import datetime as dt
import json

KST = dt.timezone(dt.timedelta(hours=9))

COOLDOWN_MIN = 10
SURGE_STEPS = (3.0, 5.0)
FAST_MOVE_PCT = 1.5
FAST_MOVE_WINDOW_SEC = 300
SAMPLE_KEEP_SEC = 360  # 링버퍼 보관(5분 창 + 여유 1분)
LIMIT_NEAR_UP = 0.97
LIMIT_NEAR_DOWN = 1.03

KIND_LABELS = {
    "target_up": "목표가 도달(위)",
    "target_down": "목표가 도달(아래)",
    "surge": "급등",
    "plunge": "급락",
    "fast_move": "단기 급변",
    "limit_near": "상·하한가 근접",
    "new_high_52w": "52주 신고가",
    "new_low_52w": "52주 신저가",
}


def _aware(now: dt.datetime) -> dt.datetime:
    return now if now.tzinfo else now.replace(tzinfo=KST)


def new_state(day: str) -> dict:
    return {"day": day, "last_price": None, "samples": [], "fired": {}, "last_alert": {}}


def _fmt_price(p: float) -> str:
    return f"{p:,.0f}" if float(p).is_integer() else f"{p:,.2f}"


def change_5m_pct(samples: list, now: dt.datetime, price: float) -> float | None:
    """최근 5분 변동률(%). 창 안에 기준 표본이 없거나 기준가가 0 이하면 None."""
    ts_now = _aware(now).timestamp()
    cutoff = ts_now - FAST_MOVE_WINDOW_SEC
    ref = None
    for t, p in samples:
        if t >= cutoff:
            ref = p
            break  # samples는 시간순 — 창 안의 가장 오래된 표본
    if ref is None or ref <= 0:
        return None
    return (price - ref) / ref * 100.0


def _alert(kind: str, key: str, flag: str | None, message: str, price: float, **detail) -> dict:
    return {
        "kind": kind,
        "key": key,
        "flag": flag,
        "message": message,
        "price": price,
        "detail": {"key": key, "flag": flag, **detail},
    }


def evaluate(
    state: dict | None,
    quote: dict,
    item: dict,
    hi52: float | None,
    lo52: float | None,
    now: dt.datetime,
) -> tuple[list[dict], dict]:
    """알림 판정. ``quote``는 ``parse_watch_quotes`` 한 행, ``item``은 {name, target_up, target_down}."""
    now = _aware(now).astimezone(KST)
    day = now.date().isoformat()
    ts_now = now.timestamp()
    st = state if state and state.get("day") == day else new_state(day)
    fired: dict = dict(st["fired"])
    last_alert: dict = dict(st["last_alert"])
    prev_price = st["last_price"]

    price = quote.get("price")
    name = item.get("name") or quote.get("name") or quote.get("code")
    if price is None or price <= 0:
        return [], {**st, "fired": fired, "last_alert": last_alert}

    # 링버퍼: 현재 표본 추가 후 6분 넘은 것 제거
    samples = [s for s in st["samples"] if s[0] >= ts_now - SAMPLE_KEEP_SEC]
    chg5 = change_5m_pct(samples, now, price)  # 현재 표본을 넣기 전 기준(자기 자신과 비교 방지)
    samples.append([ts_now, price])

    alerts: list[dict] = []

    def emit(a: dict) -> None:
        """쿨다운 통과 시에만 알림을 내고 플래그/시각을 기록한다."""
        last = last_alert.get(a["key"])
        if last is not None and ts_now - last < COOLDOWN_MIN * 60:
            return
        last_alert[a["key"]] = ts_now
        if a["flag"]:
            fired[a["flag"]] = True
        alerts.append(a)

    # 1) 목표가 교차 — 직전 가격이 있어야 한다
    tu, td = item.get("target_up"), item.get("target_down")
    if prev_price is not None:
        if tu is not None and prev_price < tu <= price:
            emit(_alert("target_up", "target_up", None,
                        f"{name} 목표가 {_fmt_price(tu)}원 도달(위) · 현재 {_fmt_price(price)}원", price, target=float(tu)))
        if td is not None and prev_price > td >= price:
            emit(_alert("target_down", "target_down", None,
                        f"{name} 목표가 {_fmt_price(td)}원 도달(아래) · 현재 {_fmt_price(price)}원", price, target=float(td)))

    # 2) 급등·급락 — 단계별 하루 1회, 높은 단계 우선
    flu = quote.get("flu_rt")
    if flu is None and quote.get("base_price"):
        flu = (price - quote["base_price"]) / quote["base_price"] * 100.0
    if flu is not None:
        for kind, sign in (("surge", 1), ("plunge", -1)):
            hit = [s for s in SURGE_STEPS if sign * flu >= s]
            if not hit:
                continue
            top = max(hit)
            flag = f"{kind}_{int(top)}"
            if fired.get(flag):
                continue
            # 낮은 단계는 건너뛰었어도 소진 처리
            for s in hit:
                fired[f"{kind}_{int(s)}"] = True
            word = "상승" if sign > 0 else "하락"
            emit(_alert(kind, f"{kind}:{int(top)}", flag,
                        f"{name} 전일 대비 {flu:+.2f}% {word} (±{int(top)}% 넘음) · 현재 {_fmt_price(price)}원",
                        price, flu_rt=round(flu, 2), step=int(top)))

    # 3) 5분 급변
    if chg5 is not None and abs(chg5) >= FAST_MOVE_PCT:
        word = "상승" if chg5 > 0 else "하락"
        emit(_alert("fast_move", "fast_move", None,
                    f"{name} 최근 5분 {chg5:+.2f}% {word} · 현재 {_fmt_price(price)}원", price, change_5m=round(chg5, 2)))

    # 4) 상·하한가 근접
    upl, lst = quote.get("upl"), quote.get("lst")
    if upl and price >= upl * LIMIT_NEAR_UP and not fired.get("limit_up"):
        emit(_alert("limit_near", "limit_near:up", "limit_up",
                    f"{name} 상한가({_fmt_price(upl)}원) 근접 · 현재 {_fmt_price(price)}원", price, side="up"))
    if lst and price <= lst * LIMIT_NEAR_DOWN and not fired.get("limit_down"):
        emit(_alert("limit_near", "limit_near:down", "limit_down",
                    f"{name} 하한가({_fmt_price(lst)}원) 근접 · 현재 {_fmt_price(price)}원", price, side="down"))

    # 5) 52주 신고가·신저가 — 52주 자료가 있을 때만
    day_high, day_low = quote.get("high"), quote.get("low")
    if hi52 is not None and day_high is not None and day_high > hi52 and not fired.get("new_high"):
        emit(_alert("new_high_52w", "new_high_52w", "new_high",
                    f"{name} 52주 신고가 {_fmt_price(day_high)}원 (이전 {_fmt_price(hi52)}원)", price, hi52=hi52))
    if lo52 is not None and day_low is not None and 0 < day_low < lo52 and not fired.get("new_low"):
        emit(_alert("new_low_52w", "new_low_52w", "new_low",
                    f"{name} 52주 신저가 {_fmt_price(day_low)}원 (이전 {_fmt_price(lo52)}원)", price, lo52=lo52))

    new = {"day": day, "last_price": price, "samples": samples, "fired": fired, "last_alert": last_alert}
    return alerts, new


def rebuild_state_from_events(events: list[dict], day: str) -> dict:
    """오늘의 알림 기록(한 종목분)으로 하루 1회 플래그·쿨다운 시각을 복원한다(프로세스 재시작용).

    ``events``: [{"ts": aware datetime, "detail": JSON문자열|dict|None}, ...]. 직전 가격·표본은
    복원하지 않는다(그래서 재시작 직후 첫 관측은 교차로 치지 않는다)."""
    st = new_state(day)
    for ev in events:
        d = ev.get("detail")
        if isinstance(d, str):
            try:
                d = json.loads(d)
            except ValueError:
                d = None
        if not isinstance(d, dict):
            continue
        if d.get("flag"):
            st["fired"][d["flag"]] = True
        if d.get("key"):
            t = _aware(ev["ts"]).timestamp()
            st["last_alert"][d["key"]] = max(st["last_alert"].get(d["key"], 0), t)
    return st
