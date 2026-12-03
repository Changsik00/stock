"""같은 종목·같은 틱의 알림은 한 줄(AlertEvent 1행·텔레그램 1통)로 묶는다 (Phase 5.145, 2026-12-03 사용자 합의).

가짜인 것은 키움·텔레그램·시계뿐, DB는 scratch DB의 실제 행."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import delete, select

from app.collectors import watch_monitor
from app.db import async_session_factory, engine
from app.models import AlertEvent, Stock, WatchItem
from tests.test_watch_monitor_collector import FakeKiwoom, Sent, quote
from tests.watch_helpers import WED, at, reset_tables


@pytest.fixture(autouse=True)
async def _setup():
    await engine.dispose()
    await reset_tables(("T00001", "테스트전자"), ("T00002", "테스트하이닉스"))
    watch_monitor.reset_memory()
    yield
    async with async_session_factory() as s:
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        await s.commit()
    await engine.dispose()


@pytest.fixture(autouse=True)
def _no_real_bars(monkeypatch):
    async def empty(code):
        return {"bars": []}

    monkeypatch.setattr(watch_monitor, "_default_bars_source", empty)


async def add_items(*codes_targets):
    async with async_session_factory() as s:
        for i, (code, name, tu) in enumerate(codes_targets):
            s.add(WatchItem(code=code, name=name, market="KOSPI", sort_order=i, target_up=tu))
        await s.commit()


async def tick(fake, now):
    sent = Sent()
    async with async_session_factory() as s:
        await watch_monitor.run_watch_tick(s, client_factory=fake, now=now, send=sent)
    await watch_monitor.drain_notifications()
    return sent


async def rows():
    async with async_session_factory() as s:
        return (await s.execute(select(AlertEvent).order_by(AlertEvent.id))).scalars().all()


async def test_target_and_surge_same_tick_same_code_is_one_event_one_message():
    """재현: 목표가 도달과 +3% 급등이 같은 틱에 같이 나면 지금은 2행·2통이다. 한 통이어야 한다."""
    await add_items(("T00001", "테스트전자", 10250.0))
    fake = FakeKiwoom([[quote(price=10000.0, flu=0.0)], [quote(price=10400.0, flu=4.0)]])
    await tick(fake, at(WED, 10, 0, 0))
    sent = await tick(fake, at(WED, 10, 0, 10))
    rs = await rows()
    assert len(rs) == 1 and len(sent.texts) == 1
    assert rs[0].kind == "target_up"  # 우선순위: 목표가 > 급등
    d = json.loads(rs[0].detail)
    assert [i["kind"] for i in d["items"]] == ["target_up", "surge"]
    text = sent.texts[0]
    assert "목표가" in text and "급등" in text and "모니터" in text.split("\n")[0]


async def test_different_codes_stay_separate():
    await add_items(("T00001", "테스트전자", None), ("T00002", "테스트하이닉스", None))
    fake = FakeKiwoom([
        [quote("T00001", 10000.0), quote("T00002", 10000.0)],
        [quote("T00001", 10400.0, flu=4.0), quote("T00002", 10400.0, flu=4.0)],
    ])
    await tick(fake, at(WED, 10, 0, 0))
    sent = await tick(fake, at(WED, 10, 0, 10))
    assert len(await rows()) == 2 and len(sent.texts) == 2
