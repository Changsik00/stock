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

from .signals import moving_average_cross, volume_spike

KST = dt.timezone(dt.timedelta(hours=9))

COOLDOWN_MIN = 10
SURGE_STEPS = (3.0, 5.0)
FAST_MOVE_PCT = 1.5
FAST_MOVE_WINDOW_SEC = 300
SAMPLE_KEEP_SEC = 360  # 링버퍼 보관(5분 창 + 여유 1분)
LIMIT_NEAR_UP = 0.97
LIMIT_NEAR_DOWN = 1.03
# 2단계(Phase 5.141): 보유 수익률 단계(%, 크기 기준). 각 단계 종목당 하루 1회.
HOLD_UP_STEPS = (3.0, 5.0, 10.0)
HOLD_DOWN_STEPS = (3.0, 5.0)
# 1분봉 알림에 필요한 최소 완성 봉 수 — moving_average_cross(long 20 + 직전 시점 1)와 같은 기준.
# 09:00 첫 봉부터 세면 약 09:21 이후에야 판정이 시작된다.
MIN_BARS = 21

KIND_LABELS = {
    "target_up": "목표가 도달(위)",
    "target_down": "목표가 도달(아래)",
    "surge": "급등",
    "plunge": "급락",
    "fast_move": "단기 급변",
    "limit_near": "상·하한가 근접",
    "new_high_52w": "52주 신고가",
    "new_low_52w": "52주 신저가",
    "volume_spike": "거래량 급증",
    "ma_golden": "골든크로스(1분 5/20)",
    "ma_dead": "데드크로스(1분 5/20)",
    "holding_profit": "보유 수익률(이익)",
    "holding_loss": "보유 수익률(손실)",
}

# 텔레그램 문구 앞 종류별 이모지(2026-12-03 사용자 요청 — 메시지가 비슷해 구분이 어렵다). 종류마다 서로 달라야 한다.
KIND_EMOJI = {
    # 긍정 시그널(사용자 지정 세트: 🚀 🌟 🎉 👍 🔥)
    "surge": "🚀",
    "new_high_52w": "🌟",
    "holding_profit": "🎉",
    "direct_buy": "👍",
    "ma_golden": "🔥",
    # 부정 시그널(사용자 지정 세트: ⚠️ 💀 💥 🚨)
    "ma_dead": "⚠️",
    "new_low_52w": "💀",
    "plunge": "💥",
    "holding_loss": "🚨",
    # 중립(방향이 상황마다 다르거나 사실 통지)
    "target_up": "⬆️",
    "target_down": "⬇️",
    "fast_move": "⚡",
    "limit_near": "📢",
    "volume_spike": "📊",
    "direct_sell": "💵",
    "direct_fail": "❌",
}
_EXTRA_LABELS = {"direct_buy": "직접 매수", "direct_sell": "직접 매도", "direct_fail": "직접 매매 실패"}


def telegram_text(kind: str, message: str, source: str) -> str:
    """텔레그램 본문: 첫 줄 '이모지 종류 · 출처', 둘째 줄 메시지. 모르는 종류는 🔔."""
    emoji = KIND_EMOJI.get(kind, "🔔")
    label = KIND_LABELS.get(kind) or _EXTRA_LABELS.get(kind) or kind
    return f"{emoji} {label} · {source}\n{message}"


def _aware(now: dt.datetime) -> dt.datetime:
    return now if now.tzinfo else now.replace(tzinfo=KST)


def new_state(day: str) -> dict:
    return {"day": day, "last_price": None, "samples": [], "fired": {}, "last_alert": {}, "bar_last": None}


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

    new = {**st, "day": day, "last_price": price, "samples": samples, "fired": fired, "last_alert": last_alert}
    return alerts, new


def _cooldown_emitter(state: dict, ts_now: float):
    """상태(fired·last_alert)를 복사해 쿨다운 통과 시에만 알림을 모으는 emit 함수를 만든다."""
    fired: dict = dict(state["fired"])
    last_alert: dict = dict(state["last_alert"])
    alerts: list[dict] = []

    def emit(a: dict) -> bool:
        last = last_alert.get(a["key"])
        if last is not None and ts_now - last < COOLDOWN_MIN * 60:
            return False
        last_alert[a["key"]] = ts_now
        if a["flag"]:
            fired[a["flag"]] = True
        alerts.append(a)
        return True

    return emit, alerts, fired, last_alert


def completed_bars(bars: list[dict], now: dt.datetime, as_of: dt.datetime | None = None) -> list[dict]:
    """오늘(KST) 날짜이고 이미 끝난 1분봉만 — 어제 봉(휴장일·장 시작 전 조회)과 진행 중인 현재 분 봉은 제외.

    ka10080의 봉 시각(``time`` HHMM)은 봉 **시작** 분이다(2026-12-03 12:03:03에 마지막 봉 '1203', 거래량이
    직전 봉의 3% 수준 — 진행 중 봉). 따라서 ``time < 기준 HHMM``인 봉만 완성으로 본다.
    ``as_of``는 봉 데이터를 실제로 받은 시각(60초 캐시라 ``now``보다 과거일 수 있다). 캐시된 옛 데이터의
    진행 중 봉을 분이 바뀌었다는 이유만으로 완성으로 오판하지 않으려고 기준을 ``as_of``로 둔다."""
    now = _aware(now).astimezone(KST)
    ref = _aware(as_of).astimezone(KST) if as_of else now
    today = now.strftime("%Y%m%d")
    hhmm = ref.strftime("%H%M") if ref.date() == now.date() else "0000"
    return [b for b in bars if b.get("date") == today and str(b.get("time") or "") < hhmm]


def bar_status(bars: list[dict], now: dt.datetime, as_of: dt.datetime | None = None) -> dict | None:
    """화면용 1분봉 상태: 마지막 완성 봉 시각과 그 봉 거래량 / 직전 20봉 평균(volume_spike의 ratio). 봉이 없으면 None."""
    cb = completed_bars(bars, now, as_of)
    if not cb:
        return None
    sp = volume_spike(cb)
    t = str(cb[-1]["time"])
    return {"bar_time": f"{t[:2]}:{t[2:4]}", "vol_ratio": sp["ratio"], "zscore": sp["zscore"], "n_bars": len(cb)}


MAX_CATCHUP_BARS = 3  # 폴링 지연으로 놓친 봉을 소급 판정하는 최대 개수
# 모니터 거래량 급증 알림 기준(z-score). 계산은 자동매매와 같은 signals.volume_spike지만 기준만 높인다 —
# 2026-12-03 실측: 자동매매 기준 z≥2는 10분 쿨다운 뒤에도 종목당 하루 약 14건(20종목 ≈ 280건)이라 소음이 크고,
# z≥3이면 약 절반. PLAN 5.141 계획표의 값. 자동매매 진입 기준(2.0)은 바꾸지 않는다.
MONITOR_SPIKE_Z = 3.0
# 2026-12-03 사용자 지적 "소액으로 움직이는데 감지돼 불필요한 알림" — 1분봉 알림에 거래대금 조건을 더한다.
# 실측(12-03 09:00~12:10, 005930·000660·196170·0167A0): 기존 규칙 알림 후보 63건 → 아래 조건 9건.
BAR_VALUE_MIN_KRW = 500_000_000  # 봉 거래대금(종가 x 거래량) 최소 5억
SPIKE_MEDIAN_X = 3.0  # 급증 봉 거래대금 >= 오늘 완성 1분봉 거래대금 중앙값 x 3
CROSS_CONFIRM_BARS = 3  # 교차 봉 포함 3봉 안에 거래량 확인이 나와야 한다
CROSS_VOL_RATIO = 1.5  # 확인 봉 거래량 >= 직전 20봉 평균 x 1.5
CROSS_GAP_PCT = 0.2  # 확인 봉 종가가 20MA에서 교차 방향으로 0.2% 이상 벌어짐


def _bar_value(b: dict) -> float:
    """봉 거래대금(원) 근사 = 종가 x 거래량."""
    return float(b.get("close") or 0) * float(b.get("volume") or 0)


def _median(xs: list[float]) -> float:
    ys = sorted(xs)
    n = len(ys)
    if n == 0:
        return 0.0
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2


def _eok(krw: float) -> str:
    return f"{krw / 1e8:,.0f}억" if krw >= 1e9 else f"{krw / 1e8:,.1f}억"


def _recent_cross(sub: list[dict]) -> dict | None:
    """마지막 봉 포함 최근 CROSS_CONFIRM_BARS봉 안에서 가장 최근의 5/20 교차 {time, state}. 없으면 None."""
    n = len(sub)
    for j in range(n, max(MIN_BARS, n - CROSS_CONFIRM_BARS + 1) - 1, -1):
        st = moving_average_cross(sub[:j])["state"]
        if st in ("golden", "dead"):
            return {"time": str(sub[j - 1]["time"]), "state": st}
    return None


def evaluate_bars(
    state: dict | None, name: str, bars: list[dict], now: dt.datetime, as_of: dt.datetime | None = None
) -> tuple[list[dict], dict]:
    """1분봉 알림(거래량 급증·이평 교차) 판정. ``bars``는 ka10080 파싱 결과(오름차순).

    - 오늘 날짜의 완성 봉만 쓴다(``completed_bars``). 완성 봉이 ``MIN_BARS``(21) 미만이면 판정하지 않는다.
    - ``state["bar_last"]``(마지막으로 판정한 봉 시각 HHMM)보다 새로운 봉만 판정한다 — 같은 봉은 두 번 알리지 않는다.
      첫 판정(``bar_last`` 없음)은 가장 최근 봉 하나만, 이후엔 놓친 봉을 최대 ``MAX_CATCHUP_BARS``개까지
      오래된 순으로 판정한다. 각 봉 판정은 그 봉까지의 봉 목록에 자동매매와 같은 함수
      ``volume_spike(bars, threshold=MONITOR_SPIKE_Z)``(z≥3)·``moving_average_cross(bars)``(기본 5/20)를 적용한다.
    - 거래대금 조건(12-03 사용자 지적): 급증은 봉 거래대금 ≥ 5억이고 오늘 1분봉 중앙값의 3배 이상일 때만.
      교차는 교차 봉 포함 3봉 안에 거래량 1.5배·거래대금 5억·20MA 대비 0.2% 이격이 확인될 때 그 교차를 1회만.
    - 쿨다운(10분)은 종목+알림 키 단위로 시세 알림과 같은 상태를 쓴다.
    """
    now = _aware(now).astimezone(KST)
    day = now.date().isoformat()
    ts_now = now.timestamp()
    st = state if state and state.get("day") == day else new_state(day)
    cb = completed_bars(bars, now, as_of)
    if len(cb) < MIN_BARS:
        return [], {**st}

    last_done = st.get("bar_last")
    idxs = [i for i, b in enumerate(cb) if last_done is None or b["time"] > last_done]
    if not idxs:
        return [], {**st}
    idxs = idxs[-1:] if last_done is None else idxs[-MAX_CATCHUP_BARS:]

    emit, alerts, fired, last_alert = _cooldown_emitter(st, ts_now)
    crossed: list = list(st.get("cross_alerted") or [])  # 오늘 이미 알린 교차 봉 시각(HHMM)
    for i in idxs:
        sub = cb[: i + 1]
        if len(sub) < MIN_BARS:
            continue
        t = str(sub[-1]["time"])
        hhmm = f"{t[:2]}:{t[2:4]}"
        close = sub[-1].get("close")
        val = _bar_value(sub[-1])
        sp = volume_spike(sub, threshold=MONITOR_SPIKE_Z)
        med = _median([_bar_value(x) for x in sub])
        if sp["is_spike"] and val >= BAR_VALUE_MIN_KRW and val >= SPIKE_MEDIAN_X * med:
            emit(_alert("volume_spike", "volume_spike", None,
                        f"{name} 1분 거래량 급증 {sp['ratio']}배 · 거래대금 {_eok(val)} (z {sp['zscore']}) · {hhmm} 봉",
                        close, bar_time=hhmm, ratio=sp["ratio"], zscore=sp["zscore"], bar_value=val))
        # 이평 교차는 거래량 확인이 붙을 때만: 교차 봉 포함 최근 CROSS_CONFIRM_BARS봉 안의 교차를 찾고,
        # 이번 봉이 거래량·거래대금·20MA 이격 조건을 채우면 그 교차를 한 번만 알린다.
        cross = _recent_cross(sub)
        if cross and cross["time"] not in crossed:
            ratio = volume_spike(sub)["ratio"] or 0
            lm = moving_average_cross(sub)["long_ma"]
            gap = (close / lm - 1) * 100 if lm and close else 0.0
            side_ok = gap >= CROSS_GAP_PCT if cross["state"] == "golden" else gap <= -CROSS_GAP_PCT
            if ratio >= CROSS_VOL_RATIO and val >= BAR_VALUE_MIN_KRW and side_ok:
                kind = "ma_golden" if cross["state"] == "golden" else "ma_dead"
                word = "골든크로스" if cross["state"] == "golden" else "데드크로스"
                ct = cross["time"]
                if emit(_alert(kind, kind, None,
                               f"{name} 1분봉 5/20 {word}({ct[:2]}:{ct[2:4]}) + 거래량 {ratio:.1f}배·{_eok(val)} 확인"
                               f" · {hhmm} 봉 (20MA 대비 {gap:+.2f}%)",
                               close, bar_time=hhmm, cross_time=f"{ct[:2]}:{ct[2:4]}", ratio=ratio, gap_pct=gap,
                               bar_value=val)):
                    crossed.append(cross["time"])
    new = {**st, "fired": fired, "last_alert": last_alert, "bar_last": str(cb[-1]["time"]), "cross_alerted": crossed}
    return alerts, new


def evaluate_holding(
    state: dict | None, holding: dict, now: dt.datetime
) -> tuple[list[dict], dict]:
    """보유 종목 수익률 알림. ``holding``은 ``parse_account_holdings`` 한 행.

    이익은 ``HOLD_UP_STEPS``, 손실은 ``HOLD_DOWN_STEPS``(크기 기준) 단계를 넘을 때 종목당 단계별 하루 1회.
    경계는 포함(정확히 +3.00%도 발생). 낮은 단계를 건너뛰고 바로 높은 단계를 넘으면 높은 단계 하나만 알리고
    낮은 단계도 소진 처리한다. 수익률이 None이면 판정하지 않는다."""
    now = _aware(now).astimezone(KST)
    day = now.date().isoformat()
    ts_now = now.timestamp()
    st = state if state and state.get("day") == day else new_state(day)
    pnl = holding.get("pnl_pct")
    emit, alerts, fired, last_alert = _cooldown_emitter(st, ts_now)
    if pnl is None:
        return [], {**st}
    name = holding.get("name") or holding.get("code")
    cur = holding.get("cur_price")
    for kind, flag_pfx, steps, sign in (
        ("holding_profit", "hold_up", HOLD_UP_STEPS, 1),
        ("holding_loss", "hold_down", HOLD_DOWN_STEPS, -1),
    ):
        hit = [x for x in steps if sign * pnl >= x]
        if not hit:
            continue
        top = max(hit)
        flag = f"{flag_pfx}_{int(top)}"
        if fired.get(flag):
            continue
        for x in hit:
            fired[f"{flag_pfx}_{int(x)}"] = True
        word = "이익" if sign > 0 else "손실"
        sgn = "+" if sign > 0 else "−"
        emit(_alert(kind, f"{kind}:{int(top)}", flag,
                    f"보유 {name} 수익률 {pnl:+.2f}% ({sgn}{int(top)}% {word} 단계 넘음)"
                    + (f" · 현재 {_fmt_price(cur)}원" if cur else ""),
                    cur, pnl_pct=round(pnl, 2), step=int(top), qty=holding.get("qty"),
                    avg_price=holding.get("avg_price")))
    return alerts, {**st, "fired": fired, "last_alert": last_alert}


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
        if d.get("cross_time"):  # 이미 알린 교차(재시작 후 같은 교차 재알림 방지)
            hhmm = str(d["cross_time"]).replace(":", "")
            st.setdefault("cross_alerted", [])
            if hhmm not in st["cross_alerted"]:
                st["cross_alerted"].append(hhmm)
    return st
