"""모니터 탭 알림 판정 — 순수 함수(DB·네트워크·시계 없음, Phase 5.141 1단계).

``evaluate``는 (종목 이전 상태, 현재 시세, 종목 설정, 52주 고저, 현재 시각)을 받아
(발생한 알림 리스트, 새 상태)를 돌려준다. 시계는 호출자가 ``now``로 넣는다(가짜 시계 테스트용).

알림 종류
- ``target_up`` / ``target_down``: 사용자 목표가 교차. 직전 가격 < 목표 <= 현재(위), 직전 > 목표 >= 현재(아래).
  **그날 첫 관측은 교차로 치지 않는다**(직전 가격이 없음 — 프로세스 재시작·날짜 전환 직후 포함).
  반복 가능하되 쿨다운(10분)이 걸린다.
- ``surge`` / ``plunge``: 전일 대비 등락률이 처음 +3% / +5%(−3% / −5%) 이상이 될 때. 단계마다 하루 1회.
  3%를 건너뛰고 바로 5%를 넘으면 5% 알림 하나만 내고 3% 단계도 소진 처리한다.
- (Phase 5.145에서 ``fast_move``(5분 급변)·``volume_spike``·``ma_golden``·``ma_dead``는 더 이상 발생시키지 않는다.
  그 정보는 오늘 기준 추세 전환 알림 문구 안에 들어간다. 라벨·이모지는 과거 기록 표시용으로 남긴다.
  (시각, 가격) 링버퍼와 ``change_5m_pct``는 화면의 '5분' 열용으로 계속 쓴다.)
- ``trend_up`` / ``trend_down`` / ``day_high`` / ``day_low``: 1분봉 기반 ``evaluate_bars`` (아래 '추세 전환' 절).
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
FAST_MOVE_WINDOW_SEC = 300
SAMPLE_KEEP_SEC = 360  # 링버퍼 보관(5분 창 + 여유 1분)
LIMIT_NEAR_UP = 0.97
LIMIT_NEAR_DOWN = 1.03
# 2단계(Phase 5.141): 보유 수익률 단계(%, 크기 기준). 각 단계 종목당 하루 1회.
HOLD_UP_STEPS = (3.0, 5.0, 10.0)
HOLD_DOWN_STEPS = (3.0, 5.0)

KIND_LABELS = {
    "target_up": "목표가 도달(위)",
    "target_down": "목표가 도달(아래)",
    "surge": "급등",
    "plunge": "급락",
    "limit_near": "상·하한가 근접",
    "new_high_52w": "52주 신고가",
    "new_low_52w": "52주 신저가",
    "trend_up": "상승 전환",
    "trend_down": "하락 전환",
    "day_high": "오늘 고가 갱신",
    "day_low": "오늘 저가 갱신",
    "holding_profit": "보유 수익률(이익)",
    "holding_loss": "보유 수익률(손실)",
    # 폐지(Phase 5.145) — 과거 기록 표시용
    "fast_move": "단기 급변",
    "volume_spike": "거래량 급증",
    "ma_golden": "골든크로스(1분 5/20)",
    "ma_dead": "데드크로스(1분 5/20)",
}

# 폐지된 종류 — 더 이상 발생하지 않는다(과거 AlertEvent 행 표시용 라벨·이모지만 유지)
RETIRED_KINDS = ("fast_move", "volume_spike", "ma_golden", "ma_dead")
# 발생 가능한 종류(직접 매매 3종 포함). 이모지는 이 안에서 서로 달라야 한다.
ACTIVE_KINDS = tuple(k for k in KIND_LABELS if k not in RETIRED_KINDS) + ("direct_buy", "direct_sell", "direct_fail")

# 텔레그램 문구 앞 종류별 이모지(2026-12-03 사용자 요청 — 메시지가 비슷해 구분이 어렵다). 활성 종류마다 서로 달라야 한다.
KIND_EMOJI = {
    # 긍정 시그널(사용자 지정 세트: 🚀 🌟 🎉 👍 🔥)
    "trend_up": "🚀",
    "surge": "🔥",
    "day_high": "🌟",
    "holding_profit": "🎉",
    "direct_buy": "👍",
    "new_high_52w": "🏆",
    # 부정 시그널(사용자 지정 세트: ⚠️ 💀 💥 🚨)
    "trend_down": "💥",
    "plunge": "🚨",
    "day_low": "💀",
    "holding_loss": "⚠️",
    "new_low_52w": "☠️",
    # 중립(방향이 상황마다 다르거나 사실 통지)
    "target_up": "⬆️",
    "target_down": "⬇️",
    "limit_near": "📢",
    "direct_sell": "💵",
    "direct_fail": "❌",
    # 폐지된 종류(과거 기록용)
    "volume_spike": "📊",
    "ma_golden": "✨",
    "ma_dead": "🌧️",
    "fast_move": "⚡",
}
_EXTRA_LABELS = {"direct_buy": "직접 매수", "direct_sell": "직접 매도", "direct_fail": "직접 매매 실패"}


def telegram_text(kind: str, message: str, source: str, headline: bool = False) -> str:
    """텔레그램 본문.

    - 일반(``headline=False``): 첫 줄 '이모지 종류 · 출처', 둘째 줄 메시지. 모르는 종류는 🔔. (직접 매매도 이 형식)
    - 묶음/추세(``headline=True``): ``message``의 첫 줄이 이미 '이모지 종목 · 내용' 머리글이므로
      그 줄 끝에 ' · 출처'만 붙이고 나머지 줄은 그대로 잇는다."""
    if headline:
        first, _, rest = message.partition("\n")
        return f"{first} · {source}" + (f"\n{rest}" if rest else "")
    emoji = KIND_EMOJI.get(kind, "🔔")
    label = KIND_LABELS.get(kind) or _EXTRA_LABELS.get(kind) or kind
    return f"{emoji} {label} · {source}\n{message}"


def _aware(now: dt.datetime) -> dt.datetime:
    return now if now.tzinfo else now.replace(tzinfo=KST)


def new_state(day: str) -> dict:
    return {"day": day, "last_price": None, "samples": [], "fired": {}, "last_alert": {},
            "trend": None, "trend_alerted": None, "trend_snap": None}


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


# ---------------------------------------------------------------- 추세 전환 (Phase 5.145, 2026-12-03 사용자 합의)
# 사용자 지적: "메시지가 너무 단순하고 따로 온다 / 같은 분에 일어난 일은 한 통으로 / 방향이 안 바뀌면 다시 보내지 마라 /
# 오늘 데이터를 기준으로, 최근 10분·자기 이동평균으로". 건별 1분봉 알림(거래량 급증·5/20 교차·5분 급변)을 없애고
# 오늘 완성된 1분봉 전체로 종목별 '추세 상태'를 굴려 방향이 바뀔 때만 알린다. 12-03 실데이터(09:00~14:30) 프로토타입을
# 그대로 옮겼다(삼성전자 9·SK하이닉스 11·알테오젠 5건, 고가 30분 묶음 적용 전 수치).
TREND_MIN_PCT = 0.3  # 10분 변화율 하한(%) — 적응형 임계값의 바닥
TREND_K = 1.5  # 적응형 임계값 = max(0.3, K x 오늘 |10분 변화율| 중앙값)
TREND_CONFIRM = 2  # 같은 새 상태가 연속 2봉이어야 확정
TREND_MIN_BARS = 13  # 판정 시작 봉 수(인덱스 12부터: 10봉 전 종가 + 직전 10봉 이동평균 비교)
TREND_HIST_MIN = 10  # 적응형 임계값에 필요한 최소 이력 개수
DAY_HL_SILENCE_MIN = 30  # 같은 쪽 고가/저가 갱신이 직전 30분 안에 있었으면 알리지 않고 구간 카운터만 올린다
DAY_HL_START = "0930"  # 이 시각 이전의 갱신은 알리지 않는다(장 초반은 갱신이 연속)
SPIKE_THRESHOLD_Z = 3.0  # 구간 중 거래량 급증 카운트 기준(z) — 자동매매 진입 기준(2.0)은 그대로
BAR_VALUE_MIN_KRW = 500_000_000  # 급증 카운트에 필요한 봉 거래대금(종가 x 거래량) 5억


def _bar_value(b: dict) -> float:
    """봉 거래대금(원) 근사 = 종가 x 거래량."""
    return float(b.get("close") or 0) * float(b.get("volume") or 0)


def _median(xs: list[float]) -> float:
    ys = sorted(xs)
    n = len(ys)
    if n == 0:
        return 0.0
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2


def _hhmm(t: str) -> str:
    t = str(t)
    return f"{t[:2]}:{t[2:4]}"


def _minutes(t: str) -> int:
    t = str(t)
    return int(t[:2]) * 60 + int(t[2:4])


def analyze_trend(cb: list[dict]) -> dict:
    """오늘 완성 봉 ``cb``(오름차순) 전체를 봉 단위로 훑어 추세 상태를 계산한다(순수, 상태 없음).

    반환 dict: rows[i] = {p10, thr, raw, state, vwap_gap, ratio}, confirms = [(i, 새 확정 상태)],
    spike[i](구간 급증 카운트용), cross[i]('golden'|'dead'|None), hl[i]('high'|'low'|None),
    hl_emit[i](고가/저가 알림 대상 여부 — 09:30 이후 + 같은 쪽 직전 30분 갱신 없음), since[i](상태 시작 봉 인덱스).
    같은 입력이면 항상 같은 결과이므로 재시작 시 전체를 다시 훑어(리플레이) 상태를 복원할 수 있다."""
    n = len(cb)
    closes = [float(b.get("close") or 0) for b in cb]
    vols = [float(b.get("volume") or 0) for b in cb]
    values = [c * v for c, v in zip(closes, vols)]
    rows: list[dict] = []
    confirms: list[tuple[int, str]] = []
    spike = [False] * n
    cross: list[str | None] = [None] * n
    hl: list[str | None] = [None] * n
    hl_emit = [False] * n
    since = [0] * n

    cum_pv = cum_v = cum_val = 0.0
    abs_p10: list[float] = []  # 인덱스 10 이상의 |10분 변화율| 이력
    state, pend, cnt, st_since = "flat", None, 0, 0
    run_hi = run_lo = None
    last_break = {"high": None, "low": None}  # 직전 갱신 분(분 단위)
    for i in range(n):
        c = closes[i]
        cum_pv += c * vols[i]
        cum_v += vols[i]
        cum_val += values[i]
        vwap = cum_pv / cum_v if cum_v else None
        row = {"p10": None, "thr": TREND_MIN_PCT, "raw": "flat", "state": state,
               "vwap_gap": ((c / vwap - 1) * 100) if vwap else None,
               "ratio": (values[i] / (cum_val / (i + 1))) if cum_val else None}
        # 오늘 고가/저가(종가 기준) 갱신
        if i > 0 and run_hi is not None:
            side = "high" if c > run_hi else "low" if c < run_lo else None
            hl[i] = side
            if side:
                tm = _minutes(cb[i]["time"])
                prev = last_break[side]
                hl_emit[i] = (
                    str(cb[i]["time"]) >= DAY_HL_START and (prev is None or tm - prev >= DAY_HL_SILENCE_MIN)
                )
                last_break[side] = tm
        run_hi = c if run_hi is None else max(run_hi, c)
        run_lo = c if run_lo is None else min(run_lo, c)
        # 구간 카운터용 급증·교차 (최근 22봉이면 같은 값 — volume_spike는 직전 20봉, 교차는 21봉만 본다)
        sub = cb[max(0, i - 21): i + 1]
        if values[i] >= BAR_VALUE_MIN_KRW and volume_spike(sub, threshold=SPIKE_THRESHOLD_Z)["is_spike"]:
            spike[i] = True
        cs = moving_average_cross(sub)["state"]
        if cs in ("golden", "dead"):
            cross[i] = cs
        # 10분 추세
        if i >= 10 and closes[i - 10] > 0:
            row["p10"] = (c / closes[i - 10] - 1) * 100
        if i >= 12 and row["p10"] is not None:
            p10 = row["p10"]
            thr = TREND_MIN_PCT
            if len(abs_p10) >= TREND_HIST_MIN:
                thr = max(TREND_MIN_PCT, TREND_K * _median(abs_p10))
            ma10 = sum(closes[i - 9: i + 1]) / 10
            ma10_prev = sum(closes[i - 12: i - 2]) / 10
            raw = "up" if (p10 >= thr and ma10 > ma10_prev) else "down" if (p10 <= -thr and ma10 < ma10_prev) else "flat"
            row["thr"], row["raw"] = thr, raw
            if raw != state:
                if raw == pend:
                    cnt += 1
                else:
                    pend, cnt = raw, 1
                if cnt >= TREND_CONFIRM:
                    state, pend, cnt, st_since = raw, None, 0, i
                    confirms.append((i, state))
            else:
                pend, cnt = None, 0
        if i >= 10 and row["p10"] is not None:
            abs_p10.append(abs(row["p10"]))
        row["state"] = state
        since[i] = st_since
        rows.append(row)
    return {"rows": rows, "confirms": confirms, "spike": spike, "cross": cross, "hl": hl, "hl_emit": hl_emit,
            "since": since, "closes": closes, "values": values}


def _derive_last_alert(cb: list[dict], an: dict) -> tuple[str | None, str | None]:
    """리플레이로 '지금까지 알렸을' 마지막 방향과 그 봉 시각(HHMM). 상태 전환이 없으면 (None, None)."""
    ld = lt = None
    for i, ns in an["confirms"]:
        if ns in ("up", "down") and ns != ld:
            ld, lt = ns, str(cb[i]["time"])
    return ld, lt


def _snapshot(cb: list[dict], an: dict, last_dir: str | None) -> dict | None:
    """화면용 추세 요약. 판정 가능한 봉 수(13) 미만이면 None."""
    n = len(cb)
    if n < TREND_MIN_BARS:
        return None
    r = an["rows"][-1]
    first_open = float(cb[0].get("open") or cb[0].get("close") or 0)
    day_chg = (an["closes"][-1] / first_open - 1) * 100 if first_open else None
    r2 = lambda x: None if x is None else round(x, 2)  # noqa: E731
    return {
        "state": r["state"], "last_dir": last_dir, "p10": r2(r["p10"]), "thr": r2(r["thr"]),
        "vwap_gap_pct": r2(r["vwap_gap"]), "day_change_pct": r2(day_chg), "bar_value_ratio": r2(r["ratio"]),
        "since": _hhmm(cb[an["since"][-1]]["time"]) if r["state"] != "flat" or an["since"][-1] else None,
        "bar_time": _hhmm(cb[-1]["time"]),
    }


def _trend_alert(name: str, cb: list[dict], an: dict, i: int, new_dir: str, prev_time: str | None) -> dict:
    """i번째 봉에서 확정된 추세 전환 알림(여러 줄). prev_time = 직전 추세 알림 봉 시각(HHMM) 또는 None."""
    r = an["rows"][i]
    bt = str(cb[i]["time"])
    up = new_dir == "up"
    kind = "trend_up" if up else "trend_down"
    head = f"{'상승' if up else '하락'} 전환 {_hhmm(bt)}"
    first_open = float(cb[0].get("open") or cb[0].get("close") or 0)
    day_chg = (an["closes"][i] / first_open - 1) * 100 if first_open else 0.0
    gap = r["vwap_gap"] or 0.0
    # 직전 알림 이후 구간(직전 알림 봉 다음 봉부터 이번 봉까지)
    start = 0
    seg_close = None
    if prev_time is not None:
        for j, b in enumerate(cb[: i + 1]):
            if str(b["time"]) == prev_time:
                start, seg_close = j + 1, an["closes"][j]
                break
    seg = range(start, i + 1)
    n_spike = sum(1 for j in seg if an["spike"][j])
    n_hl = {s: sum(1 for j in seg if an["hl"][j] == s and not an["hl_emit"][j] and str(cb[j]["time"]) >= DAY_HL_START)
            for s in ("high", "low")}
    crosses = [an["cross"][j] for j in seg if an["cross"][j]]
    line2 = (f"10분 {r['p10']:+.2f}% · 시가 대비 {day_chg:+.1f}% · "
             f"오늘 평균 단가(VWAP) {'위' if gap >= 0 else '아래'} {gap:+.2f}%")
    line3 = f"📊 거래 {(r['ratio'] or 0):.1f}배(오늘 평균 대비)"
    if n_spike:
        line3 += f" · 직전 구간 거래량 급증 {n_spike}회"
    if n_hl["high"]:
        line3 += f" · 구간 중 고가 {n_hl['high']}번 갱신"
    if n_hl["low"]:
        line3 += f" · 구간 중 저가 {n_hl['low']}번 갱신"
    parts = []
    if crosses:
        parts.append("🔥 5/20 골든크로스" if crosses[-1] == "golden" else "⚠️ 5/20 데드크로스")
    seg_chg = None
    if seg_close:
        seg_chg = (an["closes"][i] / seg_close - 1) * 100
        parts.append(f"직전 구간 {_hhmm(prev_time)}~ ({seg_chg:+.1f}%)")
    lines = [line2, line3] + ([" · ".join(parts)] if parts else [])
    emoji = KIND_EMOJI[kind]
    return {
        "kind": kind, "key": "trend", "flag": None, "price": cb[i].get("close"),
        "head": head, "lines": lines, "message": "\n".join([f"{emoji} {name} · {head}"] + lines),
        "detail": {"key": "trend", "flag": None, "dir": new_dir, "bar_hhmm": bt, "bar_time": _hhmm(bt),
                   "p10": round(r["p10"], 2), "thr": round(r["thr"], 2), "vwap_gap_pct": round(gap, 2),
                   "day_change_pct": round(day_chg, 2), "bar_value_ratio": round(r["ratio"] or 0, 2),
                   "spikes": n_spike, "hl_silenced": n_hl["high"] + n_hl["low"],
                   "cross": crosses[-1] if crosses else None, "segment_change_pct": None if seg_chg is None else round(seg_chg, 2)},
    }


def _hl_alert(name: str, cb: list[dict], an: dict, i: int, side: str) -> dict:
    """오늘 고가/저가 갱신 알림(종가 기준). 직전 최고(최저) 종가 대비 상승폭과 시가 대비를 보여 준다."""
    bt = str(cb[i]["time"])
    kind = "day_high" if side == "high" else "day_low"
    closes = an["closes"]
    prev_ext = max(closes[:i]) if side == "high" else min(closes[:i])
    first_open = float(cb[0].get("open") or cb[0].get("close") or 0)
    day_chg = (closes[i] / first_open - 1) * 100 if first_open else 0.0
    head = f"오늘 {'고가' if side == 'high' else '저가'} 갱신 {_hhmm(bt)}"
    line = (f"종가 {_fmt_price(closes[i])}원 · 직전 {'고가' if side == 'high' else '저가'} {_fmt_price(prev_ext)}원 "
            f"({(closes[i] / prev_ext - 1) * 100:+.2f}%) · 시가 대비 {day_chg:+.1f}%")
    return {
        "kind": kind, "key": kind, "flag": None, "price": cb[i].get("close"), "head": head, "lines": [line],
        "message": f"{KIND_EMOJI[kind]} {name} · {head}\n{line}",
        "detail": {"key": kind, "flag": None, "side": side, "bar_hhmm": bt, "bar_time": _hhmm(bt)},
    }


def evaluate_bars(
    state: dict | None, name: str, bars: list[dict], now: dt.datetime, as_of: dt.datetime | None = None
) -> tuple[list[dict], dict]:
    """1분봉 기반 알림(추세 전환·오늘 고가/저가) 판정. ``bars``는 ka10080 파싱 결과(오름차순).

    - 오늘 날짜의 완성 봉만 쓴다(``completed_bars``). 완성 봉이 ``TREND_MIN_BARS``(13) 미만이면 판정하지 않는다.
    - **첫 평가(상태에 ``trend``가 없음 = 프로세스 재시작·종목 추가·날짜 전환 직후)는 조용히 리플레이한다**:
      오늘 봉 전체로 추세 상태를 다시 굴려 '마지막으로 알린 방향·시각'만 복원하고 알림은 내지 않는다.
      AlertEvent에서 복원한 값(``trend_alerted``)이 있으면 그것이 우선한다. 그 뒤에는 ``bar_last``보다 새 봉만 판정한다.
    - 추세 알림은 새로 확정된 상태가 상승/하락이고 **마지막으로 알린 방향과 다를 때만** 낸다(보합 전환·같은 방향 재진입은 조용).
    - 오늘 고가/저가(종가 기준) 갱신은 09:30 이후, 같은 쪽 갱신이 직전 30분에 없을 때만 알리고,
      그 사이 갱신은 다음 추세 알림의 '구간 중 고가 N번 갱신'으로 센다.
    - 쿨다운은 쓰지 않는다(방향·30분 규칙이 대신한다). 한 번에 새 추세 알림이 여럿이면 마지막 하나만 낸다.
    - 결과 상태의 ``trend_snap``은 화면용 요약(``_snapshot``)."""
    now = _aware(now).astimezone(KST)
    day = now.date().isoformat()
    st = state if state and state.get("day") == day else new_state(day)
    cb = completed_bars(bars, now, as_of)
    if len(cb) < TREND_MIN_BARS:
        return [], {**st}
    last_bt = str(cb[-1]["time"])
    tr = st.get("trend")
    if tr and tr.get("bar_last") == last_bt:
        return [], {**st}  # 새 봉 없음

    an = analyze_trend(cb)
    if not tr:  # 조용한 리플레이
        ld, lt = _derive_last_alert(cb, an)
        hl_last = {"high": None, "low": None}
        for j, side in enumerate(an["hl"]):
            if side and an["hl_emit"][j]:
                hl_last[side] = str(cb[j]["time"])
        ta = st.get("trend_alerted")
        if ta:
            ld, lt = ta.get("last_dir", ld), ta.get("last_time", lt)
            for side in ("high", "low"):
                t0 = (ta.get("hl_last") or {}).get(side)
                if t0 and (hl_last[side] is None or t0 > hl_last[side]):
                    hl_last[side] = t0
        new_tr = {"bar_last": last_bt, "last_dir": ld, "last_time": lt, "hl_last": hl_last}
        return [], {**st, "trend": new_tr, "trend_snap": _snapshot(cb, an, ld)}

    ld, lt, hl_last = tr.get("last_dir"), tr.get("last_time"), dict(tr.get("hl_last") or {})
    confirm_at = dict(an["confirms"])
    trend_alert = None
    hl_alerts: list[dict] = []
    for i, b in enumerate(cb):
        bt = str(b["time"])
        if bt <= tr["bar_last"]:
            continue
        ns = confirm_at.get(i)
        if ns in ("up", "down") and ns != ld:
            trend_alert = _trend_alert(name, cb, an, i, ns, lt)
            ld, lt = ns, bt
        side = an["hl"][i]
        if side and an["hl_emit"][i]:
            prev = hl_last.get(side)
            if prev is None or _minutes(bt) - _minutes(prev) >= DAY_HL_SILENCE_MIN:
                hl_alerts.append(_hl_alert(name, cb, an, i, side))
                hl_last[side] = bt
    alerts = ([trend_alert] if trend_alert else []) + hl_alerts
    new_tr = {"bar_last": last_bt, "last_dir": ld, "last_time": lt, "hl_last": hl_last}
    return alerts, {**st, "trend": new_tr, "trend_snap": _snapshot(cb, an, ld)}


# ---------------------------------------------------------------- 같은 시점 묶음 (Phase 5.145)
# 한 종목의 알림이 같은 틱에 여럿이면 한 건(AlertEvent 1행·텔레그램 1통)으로 묶는다.
# 대표 종류(AlertEvent.kind) 우선순위: 보유 > 목표가 > 추세 전환 > 급등/급락 > 오늘 고가/저가 > 52주 > 상·하한가 근접.
# (내 돈·내가 정한 선과 직접 관련된 것이 먼저, 시장 상황은 그 다음.)
BUNDLE_PRIORITY = (
    "holding_profit", "holding_loss", "target_up", "target_down", "trend_up", "trend_down", "surge", "plunge",
    "day_high", "day_low", "new_high_52w", "new_low_52w", "limit_near",
)


def _strip_name(msg: str, name: str) -> str:
    return msg[len(name) + 1:] if name and msg.startswith(name + " ") else msg


def bundle_alerts(name: str, alerts: list[dict]) -> dict | None:
    """같은 종목의 알림들을 하나로 묶는다. 알림이 없으면 None.

    - 한 건이고 여러 줄 문구가 없는(``head`` 없는) 시세·보유 알림은 그대로 돌려준다(기존 형식 유지).
    - 그 밖에는 머리글 '대표이모지 종목 · 항목1 & 항목2 …' + 줄들(대표 항목의 본문, 나머지는 '이모지 항목')로 만든다.
    - ``kind``는 대표 종류, ``detail``은 {"headline": True, "items": [항목별 detail + kind]} — ``rebuild_state_from_events``가
      항목마다 하루 1회 플래그·쿨다운·추세 방향을 복원한다."""
    if not alerts:
        return None
    if len(alerts) == 1 and "head" not in alerts[0]:
        return alerts[0]
    order = {k: i for i, k in enumerate(BUNDLE_PRIORITY)}
    items = sorted(alerts, key=lambda a: order.get(a["kind"], len(order)))
    primary = items[0]
    heads = [it.get("head") or KIND_LABELS.get(it["kind"], it["kind"]) for it in items]
    headline = f"{KIND_EMOJI.get(primary['kind'], '🔔')} {name} · {' & '.join(heads)}"
    lines: list[str] = []
    for it in items:
        e = KIND_EMOJI.get(it["kind"], "🔔")
        if "lines" in it:
            if it is not primary:
                lines.append(f"{e} {it['head']}")
            lines += it["lines"]
        else:
            lines.append(f"{e} {_strip_name(it['message'], name)}")
    return {
        "kind": primary["kind"], "key": None, "flag": None, "price": primary["price"],
        "message": "\n".join([headline] + lines),
        "headline": True,
        "detail": {"headline": True, "items": [{**it["detail"], "kind": it["kind"]} for it in items]},
    }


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
    """오늘의 알림 기록(한 종목분)으로 하루 1회 플래그·쿨다운 시각·추세 방향을 복원한다(프로세스 재시작용).

    ``events``: [{"ts": aware datetime, "detail": JSON문자열|dict|None}, ...]. 묶음 행은 ``detail["items"]``의
    항목마다 따로 복원한다(대표 종류만이 아니라 묶인 모든 항목의 플래그). 추세 알림은 ``trend_alerted``
    ({last_dir, last_time(HHMM), hl_last})로 남겨 ``evaluate_bars``의 첫 리플레이가 '마지막으로 알린 방향'을 이어받게 한다.
    직전 가격·표본은 복원하지 않는다(그래서 재시작 직후 첫 관측은 교차로 치지 않는다)."""
    st = new_state(day)
    trend_ts = 0.0
    for ev in events:
        d = ev.get("detail")
        if isinstance(d, str):
            try:
                d = json.loads(d)
            except ValueError:
                d = None
        if not isinstance(d, dict):
            continue
        t = _aware(ev["ts"]).timestamp()
        for it in [d] + [x for x in (d.get("items") or []) if isinstance(x, dict)]:
            if it.get("flag"):
                st["fired"][it["flag"]] = True
            if it.get("key"):
                st["last_alert"][it["key"]] = max(st["last_alert"].get(it["key"], 0), t)
            if it.get("key") == "trend" and it.get("dir") in ("up", "down") and t >= trend_ts:
                trend_ts = t
                ta = st["trend_alerted"] or {"hl_last": {"high": None, "low": None}}
                ta.update({"last_dir": it["dir"], "last_time": it.get("bar_hhmm")})
                st["trend_alerted"] = ta
            if it.get("key") in ("day_high", "day_low") and it.get("bar_hhmm"):
                ta = st["trend_alerted"] or {"hl_last": {"high": None, "low": None}}
                side = "high" if it["key"] == "day_high" else "low"
                if (ta["hl_last"].get(side) or "") < it["bar_hhmm"]:
                    ta["hl_last"][side] = it["bar_hhmm"]
                st["trend_alerted"] = ta
    return st
