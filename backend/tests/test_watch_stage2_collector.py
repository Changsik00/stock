"""모니터 2단계 루프 테스트 (Phase 5.141) — 가짜인 것은 키움(1분봉 소스·kt00018·시세)·텔레그램·시계뿐, DB는 scratch DB의 실제 행."""

from __future__ import annotations

import datetime as dt
import itertools
import json

import pytest
from sqlalchemy import delete, select

from app.collectors import watch_monitor
from app.db import async_session_factory, engine
from app.models import AlertEvent, Stock, WatchItem
from tests.test_watch_monitor_collector import FakeKiwoom, Sent, quote
from tests.test_watch_stage2_alerts import mk_bars
from tests.watch_helpers import HOLIDAY, SAT, WED, at, reset_tables

CODES = [f"T{i:05d}" for i in range(1, 21)]
TD = "20261202"


@pytest.fixture(autouse=True)
async def _setup():
    await engine.dispose()
    await reset_tables(*[(c, f"테스트{c[-2:]}") for c in CODES], ("T00099", "보유전용"))
    watch_monitor.reset_memory()
    yield
    async with async_session_factory() as s:
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        await s.commit()
    await engine.dispose()


async def add_items(codes):
    async with async_session_factory() as s:
        for i, c in enumerate(codes):
            s.add(WatchItem(code=c, name=f"테스트{c[-2:]}", market="KOSPI", sort_order=i))
        await s.commit()


class FakeBars:
    """1분봉 소스(ka10080 대역). 호출 기록. 항상 새로 받은 것처럼 고유 cached_at을 준다(캐시 적중 아님)."""

    def __init__(self, bars_by_code=None, fail=(), default=None):
        self.calls: list[str] = []
        self.bars_by_code = bars_by_code or {}
        self.fail = set(fail)
        self.default = default if default is not None else []
        self._n = itertools.count()

    async def __call__(self, code):
        self.calls.append(code)
        if code in self.fail:
            raise RuntimeError("429")
        return {"bars": self.bars_by_code.get(code, self.default), "cached_at": f"fetch-{next(self._n)}"}


def hold(code="T00099", pnl=3.5, qty=7):
    return {"code": code, "name": "보유전용", "qty": qty, "avg_price": 10000.0, "cur_price": 10350.0, "pnl_pct": pnl}


async def tick(now, fake=None, bars=None):
    fake = fake or FakeKiwoom([[quote(c) for c in CODES]] * 200)
    bars = bars or FakeBars()
    sent = Sent()
    async with async_session_factory() as s:
        r = await watch_monitor.run_watch_tick(s, client_factory=fake, now=now, send=sent, bars_source=bars)
    await watch_monitor.drain_notifications()
    return r, sent, fake, bars


async def rows():
    async with async_session_factory() as s:
        return (await s.execute(select(AlertEvent).order_by(AlertEvent.id))).scalars().all()


# ---------------------------------------------------------------- 라운드로빈

async def test_round_robin_max_4_per_tick_and_covers_all_20_in_5_ticks():
    await add_items(CODES)
    fake, bars = FakeKiwoom([[quote(c) for c in CODES]] * 20), FakeBars()
    seen: list[str] = []
    for i in range(5):
        before = len(bars.calls)
        await tick(at(WED, 10, 0, 10 * i), fake, bars)
        got = bars.calls[before:]
        assert len(got) <= watch_monitor.BARS_PER_TICK == 4
        seen += got
    assert sorted(seen) == sorted(CODES) and len(seen) == 20  # 5틱 안에 20종목을 한 번씩


async def test_steady_state_each_code_at_most_once_per_55s_and_max_24_per_min():
    await add_items(CODES)
    fake, bars = FakeKiwoom([[quote(c) for c in CODES]] * 40), FakeBars()
    times = []
    for i in range(18):  # 3분
        before = len(bars.calls)
        await tick(at(WED, 10, 0, 0) + dt.timedelta(seconds=10 * i), fake, bars)
        times += [(10 * i, c) for c in bars.calls[before:]]
    per = {}
    for sec, c in times:
        per.setdefault(c, []).append(sec)
    assert len(per) == 20
    for secs in per.values():
        assert all(b - a >= 55 for a, b in zip(secs, secs[1:]))
    # 임의의 60초 구간 호출 수 <= 24
    for start in range(0, 120, 10):
        assert sum(1 for sec, _ in times if start <= sec < start + 60) <= 24


async def test_oldest_fetched_first():
    await add_items(CODES[:6])
    fake, bars = FakeKiwoom([[quote(c) for c in CODES[:6]]] * 5), FakeBars()
    await tick(at(WED, 10, 0, 0), fake, bars)
    assert bars.calls == CODES[:4]
    await tick(at(WED, 10, 0, 10), fake, bars)
    assert bars.calls[4:] == CODES[4:6]  # 아직 안 읽은 둘이 먼저(간격 미달인 앞 4개는 제외)


async def test_cache_hit_does_not_consume_gap():
    """소스가 같은 cached_at(캐시 적중)을 돌려주면 실호출이 아니므로 다음 틱에 다시 시도한다."""
    await add_items(CODES[:1])
    calls = []

    async def cached(code):
        calls.append(code)
        return {"bars": [], "cached_at": "same"}

    fake = FakeKiwoom([[quote(CODES[0])]] * 5)
    await tick(at(WED, 10, 0, 0), fake, cached)  # 신규 수신 -> 실호출로 기록
    await tick(at(WED, 10, 0, 10), fake, cached)  # 간격(55초) 미달 -> 호출 안 함
    assert len(calls) == 1
    await tick(at(WED, 10, 1, 5), fake, cached)  # 55초 지남 -> 호출, 같은 cached_at(캐시 적중)
    await tick(at(WED, 10, 1, 15), fake, cached)  # 적중은 간격을 갱신하지 않으므로 다음 틱에 다시 시도
    await tick(at(WED, 10, 1, 25), fake, cached)
    assert len(calls) == 4


async def test_one_code_error_does_not_stop_others():
    await add_items(CODES[:4])
    fake, bars = FakeKiwoom([[quote(c) for c in CODES[:4]]]), FakeBars(fail=[CODES[1]])
    r, _, _, _ = await tick(at(WED, 10, 0, 0), fake, bars)
    assert bars.calls == CODES[:4]
    assert r["ran"] is True
    assert CODES[1] not in watch_monitor.get_bars_info()


async def test_error_code_waits_gap_before_retry():
    await add_items(CODES[:1])
    bars = FakeBars(fail=[CODES[0]])
    fake = FakeKiwoom([[quote(CODES[0])]] * 5)
    await tick(at(WED, 10, 0, 0), fake, bars)
    await tick(at(WED, 10, 0, 10), fake, bars)
    assert len(bars.calls) == 1  # 오류 직후 10초 뒤엔 다시 두드리지 않는다
    await tick(at(WED, 10, 1, 0), fake, bars)
    assert len(bars.calls) == 2


# ---------------------------------------------------------------- 추세 알림 저장 (Phase 5.145)

def up_bars(n, date=TD):
    """09:00부터 20봉 보합 뒤 0.4%/분 상승 — 09:21 봉(인덱스 21)에서 상승 전환이 확정된다."""
    c = [100000.0] * 20
    for _ in range(max(0, n - 20)):
        c.append(c[-1] * 1.004)
    return mk_bars([1000] * n, closes=c[:n], date=date)


async def test_trend_alert_persisted_sent_once_and_replay_is_silent_after_restart():
    await add_items(CODES[:1])
    fake = FakeKiwoom([[quote(CODES[0])]] * 40)
    # 09:21:05 — 완성 봉 09:00~09:20(21봉, 상승 1봉째). 첫 평가는 조용한 리플레이
    await tick(at(WED, 9, 21, 5), fake, FakeBars({CODES[0]: up_bars(21)}))
    assert await rows() == []
    # 09:22:05 — 09:21 봉이 완성되며 상승 확정
    r, sent, _, _ = await tick(at(WED, 9, 22, 5), fake, FakeBars({CODES[0]: up_bars(22)}))
    rs = await rows()
    assert [x.kind for x in rs] == ["trend_up"] and rs[0].code == CODES[0]
    assert rs[0].message.split("\n")[0] == "🚀 테스트01 · 상승 전환 09:21"
    assert len(sent.texts) == 1 and sent.texts[0].split("\n")[0] == "🚀 테스트01 · 상승 전환 09:21 · 모니터"
    info = watch_monitor.get_bars_info()[CODES[0]]
    assert info["trend"]["state"] == "up" and info["trend"]["last_dir"] == "up" and info["trend"]["since"] == "09:21"
    # 같은 데이터로 한 번 더 — 재알림 없음
    await tick(at(WED, 9, 23, 10), fake, FakeBars({CODES[0]: up_bars(22)}))
    assert len(await rows()) == 1
    # 재시작: 메모리를 비우고 더 진행된 봉으로 평가 — AlertEvent로 방향 복원 + 리플레이는 조용, 폭주 없음
    watch_monitor.reset_memory()
    r, sent, _, _ = await tick(at(WED, 9, 35, 5), FakeKiwoom([[quote(CODES[0])]] * 3), FakeBars({CODES[0]: up_bars(35)}))
    assert len(await rows()) == 1 and sent.texts == []


async def test_watchlist_trend_snapshot_exposed_via_bars_info():
    await add_items(CODES[:2])
    bars = FakeBars({CODES[0]: up_bars(30), CODES[1]: up_bars(10)})  # 둘째는 13봉 미만 — 요약 없음
    await tick(at(WED, 9, 31, 5), FakeKiwoom([[quote(c) for c in CODES[:2]]]), bars)
    info = watch_monitor.get_bars_info()
    assert info[CODES[0]]["trend"]["state"] == "up" and info[CODES[0]]["trend"]["bar_time"] == "09:29"
    assert info[CODES[1]]["trend"] is None


async def test_bar_and_quote_alerts_same_code_same_tick_bundle_into_one_row():
    """시세 알림(급등)과 1분봉 추세 알림이 같은 틱에 나면 한 행·한 통."""
    await add_items(CODES[:1])
    bars = FakeBars({CODES[0]: up_bars(21)})
    await tick(at(WED, 9, 21, 5), FakeKiwoom([[quote(CODES[0])]] * 5), bars)  # 리플레이 + 시세 기준점
    bars = FakeBars({CODES[0]: up_bars(22)})
    r, sent, _, _ = await tick(at(WED, 9, 22, 5), FakeKiwoom([[quote(CODES[0], price=10400.0, flu=4.0)]]), bars)
    rs = await rows()
    assert len(rs) == 1 and len(sent.texts) == 1
    assert rs[0].kind == "trend_up"  # 우선순위: 추세 전환 > 급등
    d = json.loads(rs[0].detail)
    assert [i["kind"] for i in d["items"]] == ["trend_up", "surge"]
    lines = sent.texts[0].split("\n")
    assert lines[0] == "🚀 테스트01 · 상승 전환 09:21 & 급등 · 모니터" and any(l.startswith("🔥 ") for l in lines)


async def test_bundle_rebuild_after_restart_keeps_every_item_once_per_day():
    await add_items(CODES[:1])
    await tick(at(WED, 9, 21, 5), FakeKiwoom([[quote(CODES[0])]] * 5), FakeBars({CODES[0]: up_bars(21)}))
    await tick(at(WED, 9, 22, 5), FakeKiwoom([[quote(CODES[0], price=10400.0, flu=4.0)]]), FakeBars({CODES[0]: up_bars(22)}))
    assert len(await rows()) == 1
    watch_monitor.reset_memory()
    # 재시작 뒤 급등 3% 단계는 묶음 행의 항목 플래그로 복원되어 다시 알리지 않는다(10분 쿨다운도 지난 시각)
    await tick(at(WED, 9, 40, 5), FakeKiwoom([[quote(CODES[0], price=10450.0, flu=4.5)]]), FakeBars({CODES[0]: up_bars(40)}))
    assert len(await rows()) == 1


async def test_yesterday_bars_ignored_in_collector():
    await add_items(CODES[:1])
    await tick(at(WED, 9, 40, 5), FakeKiwoom([[quote(CODES[0])]]), FakeBars({CODES[0]: up_bars(35, date="20261201")}))
    assert await rows() == [] and CODES[0] not in watch_monitor.get_bars_info()


async def test_before_13_bars_nothing_and_stale_bars_ignored():
    await add_items(CODES[:2])
    bars = FakeBars({CODES[0]: up_bars(12), CODES[1]: up_bars(35, date="20261201")})
    await tick(at(WED, 9, 12, 5), FakeKiwoom([[quote(c) for c in CODES[:2]]]), bars)
    assert await rows() == []
    assert CODES[1] not in watch_monitor.get_bars_info()  # 어제 봉은 상태로도 노출하지 않는다


# ---------------------------------------------------------------- 보유 종목

async def test_holdings_polled_once_per_60s():
    fake = FakeKiwoom()
    fake.holdings = [hold(pnl=1.0)]
    await add_items(CODES[:1])
    fake.responses = [[quote(CODES[0])]] * 20
    for i in range(13):  # 130초, 10초 간격
        await tick(at(WED, 10, 0, 0) + dt.timedelta(seconds=10 * i), fake)
    assert fake.holding_calls == 3  # 0, 60, 120초
    h = watch_monitor.get_holdings()
    assert h["items"][0]["code"] == "T00099" and h["fetched_at"] is not None


async def test_holdings_alert_even_when_not_in_watchlist_and_once_per_day():
    fake = FakeKiwoom()
    fake.holdings = [hold(pnl=3.0)]
    r, sent, _, _ = await tick(at(WED, 10, 0, 0), fake)  # 관심 종목 0개
    assert r["reason"] == "no_items" and fake.calls == []  # 시세는 안 부름
    rs = await rows()
    assert [(x.code, x.kind) for x in rs] == [("T00099", "holding_profit")]
    assert sent.texts and "보유" in sent.texts[0]
    await tick(at(WED, 10, 1, 0), fake)
    await tick(at(WED, 10, 2, 0), fake)
    assert len(await rows()) == 1
    fake.holdings = [hold(pnl=5.4)]
    await tick(at(WED, 10, 3, 0), fake)
    assert [x.kind for x in await rows()] == ["holding_profit", "holding_profit"]
    watch_monitor.reset_memory()  # 재시작
    fake.holdings = [hold(pnl=5.6)]
    await tick(at(WED, 10, 5, 0), fake)
    assert len(await rows()) == 2  # AlertEvent로 하루 1회 플래그 복원


async def test_holdings_error_keeps_previous_cache_and_other_work_continues():
    fake = FakeKiwoom()
    fake.holdings = [hold(pnl=1.0)]
    await add_items(CODES[:1])
    fake.responses = [[quote(CODES[0])]] * 10
    await tick(at(WED, 10, 0, 0), fake)
    fake.holdings_error = RuntimeError("boom")
    r, _, _, _ = await tick(at(WED, 10, 1, 0), fake)
    assert r["ran"] is True
    assert watch_monitor.get_holdings()["items"][0]["pnl_pct"] == 1.0


async def test_empty_holdings_is_empty_list():
    fake = FakeKiwoom()
    await tick(at(WED, 10, 0, 0), fake)
    h = watch_monitor.get_holdings()
    assert h["items"] == [] and h["fetched_at"] is not None


@pytest.mark.parametrize(
    "now",
    [at(WED, 8, 59, 59), at(WED, 15, 31, 10), at(SAT, 11), at(HOLIDAY, 11)],
)
async def test_outside_session_no_calls_at_all(now):
    await add_items(CODES[:2])
    fake, bars = FakeKiwoom([[quote(c) for c in CODES[:2]]]), FakeBars()
    fake.holdings = [hold()]
    r, _, _, _ = await tick(now, fake, bars)
    assert r["ran"] is False and fake.calls == [] and fake.holding_calls == 0 and bars.calls == []


async def test_session_edges_make_calls():
    await add_items(CODES[:1])
    for now in (at(WED, 9, 0, 0), at(WED, 15, 30, 59)):
        watch_monitor.reset_memory()
        fake, bars = FakeKiwoom([[quote(CODES[0])]]), FakeBars()
        await tick(now, fake, bars)
        assert fake.holding_calls == 1 and bars.calls == [CODES[0]]


async def test_quote_failure_does_not_block_bars_and_holdings():
    await add_items(CODES[:1])
    fake = FakeKiwoom(error=RuntimeError("boom"))
    fake.holdings = [hold(pnl=3.2)]
    bars = FakeBars()
    r, _, _, _ = await tick(at(WED, 10, 0, 0), fake, bars)
    assert r["reason"] == "kiwoom_error" and bars.calls == [CODES[0]] and fake.holding_calls == 1
    assert [x.kind for x in await rows()] == ["holding_profit"]
