"""수동매매 '매수 환경 체크리스트' (Phase 5.149B) — 항목별 신호등, **총점 없음**.

설계 합의(비판 검토): 단일 총점은 ① 근거 없는 가중치 ② 시장 지표들이 함께 움직여 같은 정보를 중복 계산
③ 점수가 높을 때 추격매수를 부추기는 위험이 있어 만들지 않는다. 항목마다 🟢(green)/🟡(yellow)/🔴(red)와
근거 한 줄만 보이고, 데이터가 없으면 회색(na, '확인 불가')이다.

**참고용 · 수익 연관성 검증 안 됨.** 아래 임계값은 전부 임의값(관행적인 눈금)이며 백테스트로 정한 것이 아니다.
대신 주문할 때마다 그 시점 항목 값을 ``buy_checklist_snapshot``에 저장해 나중에 수익과의 연관을 검증한다.

순수 함수: DB·네트워크·시계를 직접 쓰지 않는다. 입력은 호출자가 모으고 ``now``(KST)를 주입한다.
영향받는 시간대: 장중 09:00~15:30(평일, KRX 휴장일 제외). 그 밖은 시간 항목이 red '장 시간 아님'이고
오늘 봉이 없는 항목은 na가 된다.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from ..freshness import KST, is_trading_day
from .watch_alerts import TREND_MIN_BARS, analyze_trend, completed_bars

# ---------------------------------------------------------------- 임계값 (전부 임의값 — 검증되지 않음)
BREADTH_GOOD = 55.0  # 상승 종목 비율(상승/(상승+하락), %) 이상이면 우호. 50%가 중립이라 5%p 여유를 둔 눈금
BREADTH_BAD = 45.0  # 이하이면 비우호(대칭)
FLOW_MIN_EOK = 100.0  # 외국인·기관 누적 순매수 절댓값이 이 값(억) 미만이면 '거의 0'으로 보고 중립(소음 제거용)
FLOW_SLOPE_MIN = 30  # 수급 최근 기울기를 보는 분 수
INDEX_WINDOW_MIN = 30  # 지수 흐름 비교 구간(분)
INDEX_UP_PCT = 0.15  # 구간 변화율이 이 값(%) 이상이면 상승 흐름. 지수 30분 변동의 흔한 크기를 감안한 눈금
INDEX_STALE_MIN = 12  # 지수 마지막 봉이 이보다 오래되면(적재 주기 5분 + 여유) 확인 불가
VWAP_CHASE_PCT = 2.0  # VWAP 위로 이만큼(%) 넘게 벌어지면 추격 위험(yellow)
VWAP_BELOW_RED_PCT = -0.5  # VWAP 아래로 이만큼(%) 넘게 내려가면 red
VOLUME_RECENT_BARS = 3  # '최근 봉' 거래대금 평균에 쓰는 봉 수(1봉은 소음이 커서 3봉)
VOLUME_MIN_BARS = 5  # 이 봉 수 미만이면 평균이 불안정해 na
VOLUME_ACTIVE_RATIO = 1.0  # 최근 3봉 평균 / 오늘 평균 봉 이상이면 활발
VOLUME_THIN_RATIO = 0.5  # 미만이면 한산(red)
HIGH_NEAR_PCT = -0.5  # 오늘 고가 대비 이 값(%) 이내면 고가 근처 — 추격 위험(yellow)
HIGH_FAR_PCT = -3.0  # 고가에서 이만큼 넘게 밀렸으면 하락 압력 가능(yellow)
OPEN_VOLATILE_END = dt.time(9, 30)  # 09:00~09:30 시초 변동성 구간
CLOSE_NEAR_START = dt.time(14, 50)  # 14:50 이후 마감 임박
SESSION_START = dt.time(9, 0)
SESSION_END = dt.time(15, 30)

NOTE = "참고용 · 수익 연관성 검증 안 됨 — 매매 신호 아님. 항목별 상태만 보여주며 합산 점수는 만들지 않습니다."

_LABELS = {
    "market": "시장 분위기",
    "index": "지수 흐름",
    "trend": "종목 오늘 추세",
    "vwap": "VWAP 대비 위치",
    "volume": "거래 활발도",
    "high": "오늘 위치",
    "time": "시간대",
}


def _item(key: str, light: str, value: str, reason: str, label: str | None = None) -> dict:
    return {"key": key, "label": label or _LABELS[key], "light": light, "value": value, "reason": reason}


def _na(key: str, reason: str, label: str | None = None) -> dict:
    return _item(key, "na", "확인 불가", reason, label)


def _aware(now: dt.datetime) -> dt.datetime:
    return now.replace(tzinfo=KST) if now.tzinfo is None else now.astimezone(KST)


def _sgn(x: float) -> str:
    return "+" if x >= 0 else "−"


def _eok(million: float) -> str:
    """백만원 -> 억 표기(부호 포함)."""
    v = million / 100.0
    return f"{_sgn(v)}{abs(v):,.0f}억"


def _hm(t: str) -> int:
    t = str(t).replace(":", "")
    return int(t[:2]) * 60 + int(t[2:4])


# ---------------------------------------------------------------- 1. 시장 분위기
def _flow_view(points: list[dict] | None, name: str) -> tuple[int | None, str | None]:
    """수급 한 줄 판정 (vote, 설명). vote: +1/0/-1, 데이터 없으면 (None, None).

    누적 순매수 부호가 기본이고, 최근 ``FLOW_SLOPE_MIN``분 기울기가 반대 방향이면 0(방향 불일치)으로 낮춘다."""
    if not points:
        return None, None
    cum = float(points[-1]["value"])
    last_t = _hm(points[-1]["time"])
    base = None
    for p in points:
        if _hm(p["time"]) <= last_t - FLOW_SLOPE_MIN:
            base = float(p["value"])
    slope = None if base is None else cum - base
    desc = f"{name} {_eok(cum)}" + (f"({FLOW_SLOPE_MIN}분 {_eok(slope)})" if slope is not None else "")
    if abs(cum) / 100.0 < FLOW_MIN_EOK:
        return 0, desc
    vote = 1 if cum > 0 else -1
    if slope is not None and slope * vote < 0:
        vote = 0
    return vote, desc


def market_item(market: str, breadth: dict | None, flow: dict | None, today: dt.date | None = None) -> dict:
    """그 종목이 속한 시장(코스피/코스닥)의 등락 비율 + 외국인·기관 장중 누적 순매수·기울기를 한 항목으로 묶는다.
    세 신호는 서로 같이 움직이므로(중복 계산 방지) 개별 점수로 합산하지 않고 우호/비우호 표 수로만 요약한다."""
    mk = "코스피" if market.upper() == "KOSPI" else "코스닥"
    label = f"시장 분위기({mk})"
    votes: list[int] = []
    parts: list[str] = []
    if breadth and breadth.get("adv") is not None and (today is None or not breadth.get("date") or breadth["date"] == today.isoformat()):
        adv, dec = int(breadth["adv"]), int(breadth.get("dec") or 0)
        if adv + dec > 0:
            ratio = adv / (adv + dec) * 100
            votes.append(1 if ratio >= BREADTH_GOOD else -1 if ratio <= BREADTH_BAD else 0)
            parts.append(f"상승 {adv:,}·하락 {dec:,}({ratio:.0f}%)")
    for inv, name in (("외국인", "외국인"), ("기관계", "기관")):
        v, desc = _flow_view((flow or {}).get(inv), name)
        if v is not None:
            votes.append(v)
            parts.append(desc)  # type: ignore[arg-type]
    if not votes:
        return _na("market", f"{mk} 등락 종목수·수급 데이터가 없습니다.", label)
    pos, neg = votes.count(1), votes.count(-1)
    light = "green" if pos >= 2 and neg == 0 else "red" if neg >= 2 and pos == 0 else "yellow"
    value = {"green": "우호", "yellow": "엇갈림", "red": "비우호"}[light]
    if len(votes) < 2:
        value = "판단 보류"  # 신호가 1개뿐이면 우호/비우호 2표가 불가능해 항상 yellow — '엇갈림'이 아니라 보류로 표기
    missing = "" if len(votes) == 3 else f" (일부 데이터 없음: {len(votes)}/3)"
    return _item("market", light, value, " · ".join(parts) + missing, label)


# ---------------------------------------------------------------- 2. 지수 흐름
def index_item(market: str, bars: list[dict] | None, now: dt.datetime) -> dict:
    """그 시장 지수의 최근 ``INDEX_WINDOW_MIN``분 변화율. ``bars``는 오늘 지수 1분봉 [{time:'HHMM', close}] 오름차순."""
    now = _aware(now)
    mk = "코스피" if market.upper() == "KOSPI" else "코스닥"
    label = f"지수 흐름({mk})"
    if not bars:
        return _na("index", f"오늘 {mk} 지수 분봉이 없습니다.", label)
    last = bars[-1]
    last_t = _hm(last["time"])
    now_m = now.hour * 60 + now.minute
    # 봉 시각은 시작 분. 적재 주기(5분)가 있어 마지막 봉이 몇 분 늦는 것은 정상이고, 그보다 늦으면 확인 불가.
    if now_m - last_t > INDEX_STALE_MIN:
        return _na("index", f"{mk} 지수 마지막 분봉이 {last['time'][:2]}:{last['time'][2:4]}로 오래됐습니다.", label)
    base = None
    for b in bars:
        if _hm(b["time"]) <= last_t - INDEX_WINDOW_MIN:
            base = b
    if base is None or not base.get("close"):
        return _na("index", f"{INDEX_WINDOW_MIN}분 전 비교 봉이 아직 없습니다.", label)
    chg = (float(last["close"]) / float(base["close"]) - 1) * 100
    open_ = float(bars[0].get("open") or bars[0]["close"])
    day = (float(last["close"]) / open_ - 1) * 100 if open_ else None
    light = "green" if chg >= INDEX_UP_PCT else "red" if chg <= -INDEX_UP_PCT else "yellow"
    word = {"green": "상승 흐름", "yellow": "보합권", "red": "하락 흐름"}[light]
    reason = f"{INDEX_WINDOW_MIN}분 {_sgn(chg)}{abs(chg):.2f}%" + (f" · 오늘 {_sgn(day)}{abs(day):.2f}%" if day is not None else "")
    return _item("index", light, word, reason, label)


# ---------------------------------------------------------------- 3~6. 종목 1분봉 항목
def _stock_items(cb: list[dict], all_bars_today: list[dict]) -> list[dict]:
    items: list[dict] = []
    # 3. 추세 (watch_alerts.analyze_trend 재사용: 10분 변화율 + 이동평균, 적응형 임계값)
    if len(cb) < TREND_MIN_BARS:
        items.append(_na("trend", f"오늘 완성 봉이 {len(cb)}개라 판정 전입니다(최소 {TREND_MIN_BARS}개)."))
    else:
        an = analyze_trend(cb)
        r = an["rows"][-1]
        st = r["state"]
        light = {"up": "green", "flat": "yellow", "down": "red"}[st]
        word = {"up": "상승 추세", "flat": "뚜렷한 추세 없음", "down": "하락 추세"}[st]
        p10 = r["p10"]
        items.append(_item("trend", light, word, f"최근 10분 {_sgn(p10)}{abs(p10):.2f}% (임계 ±{r['thr']:.2f}%)"))
    # 4. VWAP
    cum_v = sum(float(b.get("volume") or 0) for b in cb)
    if not cb or cum_v <= 0:
        items.append(_na("vwap", "오늘 거래된 봉이 없어 VWAP을 계산할 수 없습니다."))
    else:
        vwap = sum(float(b.get("close") or 0) * float(b.get("volume") or 0) for b in cb) / cum_v
        price = float(cb[-1]["close"])
        gap = (price / vwap - 1) * 100
        if gap > VWAP_CHASE_PCT:
            light, word, why = "yellow", f"VWAP 위 {gap:.2f}%", f"VWAP {vwap:,.0f}원보다 {VWAP_CHASE_PCT:g}% 넘게 위 — 추격 위험"
        elif gap >= 0:
            light, word, why = "green", f"VWAP 위 {gap:.2f}%", f"VWAP {vwap:,.0f}원 위(평균 체결가보다 높음)"
        elif gap >= VWAP_BELOW_RED_PCT:
            light, word, why = "yellow", f"VWAP 아래 {abs(gap):.2f}%", f"VWAP {vwap:,.0f}원 바로 아래"
        else:
            light, word, why = "red", f"VWAP 아래 {abs(gap):.2f}%", f"VWAP {vwap:,.0f}원보다 {abs(VWAP_BELOW_RED_PCT):g}% 넘게 아래"
        items.append(_item("vwap", light, word, why))
    # 5. 거래 활발도: 최근 3봉 평균 거래대금 / 오늘 평균 봉 거래대금
    vals = [float(b.get("close") or 0) * float(b.get("volume") or 0) for b in cb]
    if len(vals) < VOLUME_MIN_BARS or sum(vals) <= 0:
        items.append(_na("volume", f"오늘 완성 봉이 {len(vals)}개라 평균을 내기 이릅니다(최소 {VOLUME_MIN_BARS}개)."))
    else:
        avg = sum(vals) / len(vals)
        recent = sum(vals[-VOLUME_RECENT_BARS:]) / VOLUME_RECENT_BARS
        ratio = recent / avg
        light = "green" if ratio >= VOLUME_ACTIVE_RATIO else "red" if ratio < VOLUME_THIN_RATIO else "yellow"
        word = {"green": "활발", "yellow": "보통", "red": "한산"}[light]
        items.append(_item("volume", light, f"{word} ×{ratio:.1f}", f"최근 {VOLUME_RECENT_BARS}봉 평균 {recent / 1e8:.1f}억 / 오늘 봉 평균 {avg / 1e8:.1f}억"))
    # 6. 오늘 위치: 진행 중 봉까지 포함한 고가 대비 현재가
    src = all_bars_today or cb
    if not src:
        items.append(_na("high", "오늘 봉이 없어 고가를 알 수 없습니다."))
    else:
        hi = max(float(b.get("high") or b.get("close") or 0) for b in src)
        price = float(src[-1]["close"])
        dist = (price / hi - 1) * 100 if hi else None
        if dist is None:
            items.append(_na("high", "고가 값이 없습니다."))
        else:
            if dist >= HIGH_NEAR_PCT:
                light, why = "yellow", f"오늘 고가 {hi:,.0f}원 근처 — 추격 위험"
            elif dist >= HIGH_FAR_PCT:
                light, why = "green", f"오늘 고가 {hi:,.0f}원에서 눌린 구간"
            else:
                light, why = "yellow", f"오늘 고가 {hi:,.0f}원에서 {abs(HIGH_FAR_PCT):g}% 넘게 밀림 — 하락 압력 가능"
            items.append(_item("high", light, f"고가 대비 −{abs(dist):.2f}%" if dist < 0 else "고가", why))
    return items


# ---------------------------------------------------------------- 7. 시간대
def time_item(now: dt.datetime) -> dict:
    now = _aware(now)
    t = now.time()
    if not is_trading_day(now.date()) or t < SESSION_START or t >= SESSION_END:
        return _item("time", "red", "장 시간 아님", "정규장(평일 09:00~15:30)이 아닙니다.")
    hm = f"{t.hour:02d}:{t.minute:02d}"
    if t < OPEN_VOLATILE_END:
        return _item("time", "yellow", f"{hm} 시초", "09:00~09:30은 변동성이 큰 구간입니다.")
    if t >= CLOSE_NEAR_START:
        return _item("time", "yellow", f"{hm} 마감 임박", "14:50 이후는 마감 임박 구간입니다(15:20 이후 직접 매매 주문 불가).")
    return _item("time", "green", f"{hm} 장중", "시초·마감 구간이 아닌 일반 장중입니다.")


# ---------------------------------------------------------------- 조립
def build_checklist(
    *,
    market: str,
    now: dt.datetime,
    breadth: dict | None = None,
    flow: dict | None = None,
    index_bars: list[dict] | None = None,
    stock_bars: list[dict] | None = None,
    bars_as_of: dt.datetime | None = None,
) -> list[dict]:
    """7개 항목 리스트(고정 순서). ``market``은 'KOSPI'/'KOSDAQ'(종목이 속한 시장 — 시장·지수 항목이 이 시장 데이터만 쓴다).

    ``flow``는 그 시장의 {"외국인": [{time:'HH:MM', value:백만원 누적}], "기관계": [...]}.
    ``stock_bars``는 ka10080 1분봉(date 'YYYYMMDD', time 'HHMM' 시작 분). 완성된 오늘 봉만 판정에 쓴다."""
    now = _aware(now)
    today = now.date()
    items = [market_item(market, breadth, flow, today), index_item(market, index_bars, now)]
    bars = stock_bars or []
    cb = completed_bars(bars, now, bars_as_of)
    today_s = today.strftime("%Y%m%d")
    today_bars = [b for b in bars if b.get("date") == today_s]
    if not today_bars:
        reason = "오늘 1분봉이 없습니다(장 시작 전·휴장일 또는 조회 실패)."
        items += [_na(k, reason) for k in ("trend", "vwap", "volume", "high")]
    else:
        items += _stock_items(cb, today_bars)
    items.append(time_item(now))
    return items
