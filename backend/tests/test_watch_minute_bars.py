"""관심 종목 1분봉 적재기 테스트 (PLAN.md Phase 5.155).

가짜는 외부(키움 KiwoomClient)와 시계(target_date 인자)뿐 — 수집 함수·DB 행은 실제.
테스트 전용 코드(TW*)만 쓰고 끝에 지운다.
"""

from __future__ import annotations

import datetime as dt

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.collectors import watch_minute_bars as wm
from app.db import async_session_factory, engine
from app.models import Stock, StockIntradayBar, WatchItem

FRI = dt.date(2026, 12, 4)  # 평일 거래일
SAT = dt.date(2026, 12, 5)  # 휴장
TEST_NAME = "테스트종목"  # 테스트가 넣는 종목·관심 종목 이름 — 혹시 남거나 알림에 보여도 테스트임을 알 수 있게 한다
CODES = ["TW1", "TW2", "TWFAIL", "TWNOMASTER", "0167A0", "069500", "TW1DUP"]


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine_per_test():
    await engine.dispose()
    yield
    await engine.dispose()


def _row(tm: str, o: str = "+100", c: str = "+101", vol: str = "10"):
    return {"cntr_tm": tm, "open_pric": o, "high_pric": c, "low_pric": o, "cur_prc": c, "trde_qty": vol}


def _page(day: str, n: int = 3):
    # 최신 봉이 먼저(키움 응답 순서)
    return {"stk_min_pole_chart_qry": [_row(f"{day}{9 + (n - 1 - i) // 60:02d}{(n - 1 - i) % 60:02d}00") for i in range(n)]}


class FakeClient:
    """키움 ka10080 가짜. responses[code] = [(body, headers), ...] 페이지 순서. 호출 기록 보관."""

    responses: dict = {}
    calls: list = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def stock_minute_chart(self, code, tic_scope, upd_stkpc_tp="1", cont_yn=None, next_key=None):
        FakeClient.calls.append((code, cont_yn, next_key))
        if code == "TWFAIL":
            raise RuntimeError("키움 장애(가짜)")
        pages = FakeClient.responses[code]
        idx = 0 if cont_yn is None else int(next_key)
        body, headers = pages[idx]
        return body, headers


@pytest_asyncio.fixture
async def seeded(monkeypatch):
    monkeypatch.setattr(wm, "KiwoomClient", FakeClient)
    FakeClient.calls = []
    FakeClient.responses = {}
    async with async_session_factory() as s:
        await _clean(s)
        for c in ("TW1", "TW2", "TWFAIL", "0167A0", "069500"):
            if not (await s.execute(select(Stock).where(Stock.code == c))).scalar_one_or_none():
                s.add(Stock(code=c, name=TEST_NAME, market="KOSPI", is_etf=False))
        await s.flush()
        # 실제 종목 코드(0167A0·069500)는 이 픽스처가 새로 넣은 것만 기억해 끝에 지운다 — 운영 DB에
        # 가짜 관심 종목('w069500')이 남아 모니터 알림(텔레그램)으로 나간 사고(2026-12-08) 재발 방지.
        created_real: list[str] = []
        for i, c in enumerate(["TW1", "TWFAIL", "TWNOMASTER", "0167A0", "069500", "TW2"]):
            existing = (await s.execute(select(WatchItem).where(WatchItem.code == c))).scalar_one_or_none()
            if not existing:
                s.add(WatchItem(code=c, name=TEST_NAME, market="KOSPI", sort_order=1000 + i))
                if not c.startswith("TW"):
                    created_real.append(c)
        await s.commit()
    try:
        yield
    finally:
        async with async_session_factory() as s:
            await _clean(s)
            if created_real:
                await s.execute(delete(WatchItem).where(WatchItem.code.in_(created_real), WatchItem.name == TEST_NAME))
            await s.commit()


async def _clean(s):
    await s.execute(delete(StockIntradayBar).where(StockIntradayBar.code.in_(["TW1", "TW2", "TWFAIL", "TWNOMASTER"])))
    await s.execute(delete(WatchItem).where(WatchItem.code.in_(["TW1", "TW2", "TWFAIL", "TWNOMASTER"])))
    await s.execute(delete(Stock).where(Stock.code.in_(["TW1", "TW2", "TWFAIL"])))


async def _count(code: str) -> int:
    async with async_session_factory() as s:
        return (
            await s.execute(select(func.count()).select_from(StockIntradayBar).where(StockIntradayBar.code == code))
        ).scalar_one()


@pytest.mark.asyncio
async def test_target_codes_excludes_existing_jobs_and_flags_missing_master(seeded):
    async with async_session_factory() as s:
        codes, no_master = await wm.watch_target_codes(s)
    mine = [c for c in codes if c.startswith("TW")]
    assert mine == ["TW1", "TWFAIL", "TW2"]  # sort_order 순
    assert "0167A0" not in codes and "069500" not in codes and "229200" not in codes
    assert "TWNOMASTER" in no_master and "TWNOMASTER" not in codes


@pytest.mark.asyncio
async def test_multi_stock_upsert_idempotent_and_failure_isolated(seeded):
    FakeClient.responses = {
        "TW1": [(_page("20261204", 3), {"cont-yn": "N"})],
        "TW2": [(_page("20261204", 5), {"cont-yn": "N"})],
    }
    # 같은 종목이 DB에 이미 오늘 봉이 없으므로 신규. 앞 종목(TW1) 뒤 TWFAIL이 실패해도 TW2는 적재돼야 한다.
    async with async_session_factory() as s:
        n, msg = await wm.collect_watch_minute_bars(s, FRI)
    assert await _count("TW1") == 3
    assert await _count("TW2") == 5  # 실패 종목 뒤 종목도 적재(격리)
    assert await _count("TWFAIL") == 0
    # 실DB 관심 종목(005930 등)도 같이 순회하며 가짜 클라이언트에서 실패로 잡히므로, 실패 목록에 TWFAIL이 들어 있는지만 본다.
    fail_part = next((p for p in msg.split(" / ") if p.startswith("실패 ")), "")
    assert n >= 8 and "TWFAIL" in fail_part.removeprefix("실패 ").split(",") and "마스터 없음 TWNOMASTER" in msg
    called = {c for c, _, _ in FakeClient.calls}
    assert "0167A0" not in called and "069500" not in called and "TWNOMASTER" not in called

    # 멱등: 값이 바뀐 같은 봉을 다시 받으면 행 수는 그대로, 값만 갱신
    FakeClient.responses["TW1"] = [({"stk_min_pole_chart_qry": [_row("20261204090000", "+100", "+999")]}, {"cont-yn": "N"})]
    async with async_session_factory() as s:
        await wm.collect_watch_minute_bars(s, FRI)
        close = (
            await s.execute(select(StockIntradayBar.close).where(StockIntradayBar.code == "TW1", StockIntradayBar.time == "0900"))
        ).scalar_one()
    assert await _count("TW1") == 3
    assert float(close) == 999


@pytest.mark.asyncio
async def test_holiday_zero_rows_no_kiwoom_call(seeded):
    FakeClient.responses = {"TW1": [(_page("20261204"), {"cont-yn": "N"})]}
    async with async_session_factory() as s:
        n, msg = await wm.collect_watch_minute_bars(s, SAT)
    assert n == 0 and msg == "휴장일"
    assert FakeClient.calls == []
    assert await _count("TW1") == 0


@pytest.mark.asyncio
async def test_new_stock_pages_back_until_db_empty_then_stops_at_known_day(seeded):
    """신규 종목(DB 비어 있음)은 연속조회로 과거 페이지까지, 이미 있는 일자에 닿으면 멈춘다."""
    p1 = (_page("20261204", 2), {"cont-yn": "Y", "next-key": "1"})
    p2 = (_page("20261203", 2), {"cont-yn": "N"})
    FakeClient.responses = {"TW1": [p1, p2], "TW2": [(_page("20261204", 1), {"cont-yn": "N"})]}
    async with async_session_factory() as s:
        await wm.collect_watch_minute_bars(s, FRI)
    assert await _count("TW1") == 4  # 두 페이지(2일)
    # 두 번째 실행: DB 최신=12-04, 1페이지 oldest(12-04) <= latest 라서 2페이지를 부르지 않는다
    FakeClient.calls = []
    async with async_session_factory() as s:
        await wm.collect_watch_minute_bars(s, FRI)
    assert [c for c in FakeClient.calls if c[0] == "TW1"] == [("TW1", None, None)]


@pytest.mark.asyncio
async def test_backfill_code_dry_run_then_write_and_stop_conditions(seeded):
    p1 = (_page("20261204", 2), {"cont-yn": "Y", "next-key": "1"})
    p2 = (_page("20261203", 2), {"cont-yn": "Y", "next-key": "2"})
    p3 = (_page("20261202", 2), {"cont-yn": "N"})
    FakeClient.responses = {"TW1": [p1, p2, p3]}
    client = FakeClient()
    async with async_session_factory() as s:
        r = await wm.backfill_code(s, client, "TW1", dt.date(2026, 12, 2), 10, dry_run=True)
        assert r["rows"] == 6 and r["days"] == 3 and r["oldest"] == dt.date(2026, 12, 2)
    assert await _count("TW1") == 0  # 드라이런은 쓰지 않음
    async with async_session_factory() as s:
        r = await wm.backfill_code(s, client, "TW1", dt.date(2026, 12, 3), 10)
        assert r["pages"] == 3 and r["rows"] == 4  # since 이전 일자(12-02)는 걸러짐, 도달 후 중단
    assert await _count("TW1") == 4
    async with async_session_factory() as s:
        await wm.backfill_code(s, client, "TW1", dt.date(2026, 12, 3), 10)  # 재실행 멱등
    assert await _count("TW1") == 4
    # max_pages 상한
    async with async_session_factory() as s:
        r = await wm.backfill_code(s, client, "TW1", dt.date(2026, 1, 1), 1, dry_run=True)
    assert r["pages"] == 1
