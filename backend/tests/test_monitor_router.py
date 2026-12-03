"""/api/monitor/* 라우터 테스트 (Phase 5.141) — scratch DB의 실제 행, 키움 호출 없음."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.collectors import watch_monitor
from app.db import async_session_factory, engine
from app.main import app
from app.models import AlertEvent, Stock, WatchItem
from tests.watch_helpers import reset_tables


@pytest.fixture(autouse=True)
async def _setup():
    await engine.dispose()
    await reset_tables(*[(f"T{i:05d}", f"테스트{i}") for i in range(1, 23)])
    watch_monitor.reset_memory()
    yield
    async with async_session_factory() as s:
        await s.execute(delete(AlertEvent))
        await s.execute(delete(WatchItem))
        await s.execute(delete(Stock).where(Stock.code.like("T%")))
        await s.commit()
    await engine.dispose()


@pytest.fixture
async def api():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_add_list_duplicate_unknown(api):
    r = await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    assert r.status_code == 201 and r.json()["name"] == "테스트1" and r.json()["market"] == "KOSPI"
    assert (await api.post("/api/monitor/watchlist", json={"code": "T00001"})).status_code == 409
    assert (await api.post("/api/monitor/watchlist", json={"code": "NOPE99"})).status_code == 404
    body = (await api.get("/api/monitor/watchlist")).json()
    assert body["count"] == 1 and body["max"] == 20 and body["items"][0]["code"] == "T00001"
    assert body["items"][0]["price"] is None and body["items"][0]["stale"] is True


async def test_limit_20(api):
    for i in range(1, 21):
        assert (await api.post("/api/monitor/watchlist", json={"code": f"T{i:05d}"})).status_code == 201
    r = await api.post("/api/monitor/watchlist", json={"code": "T00021"})
    assert r.status_code == 409 and "20" in r.json()["detail"]
    orders = [i["sort_order"] for i in (await api.get("/api/monitor/watchlist")).json()["items"]]
    assert orders == sorted(orders)


async def test_patch_targets_and_clear(api):
    await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    r = await api.patch("/api/monitor/watchlist/T00001", json={"target_up": 12000, "target_down": 9000})
    assert r.json()["target_up"] == 12000 and r.json()["target_down"] == 9000
    r = await api.patch("/api/monitor/watchlist/T00001", json={"target_up": None})  # null은 해제
    assert r.json()["target_up"] is None and r.json()["target_down"] == 9000  # 안 보낸 필드는 유지
    r = await api.patch("/api/monitor/watchlist/T00001", json={"sort_order": 5})
    assert r.json()["sort_order"] == 5 and r.json()["target_down"] == 9000
    assert (await api.patch("/api/monitor/watchlist/T00001", json={"target_up": -1})).status_code == 422
    assert (await api.patch("/api/monitor/watchlist/T99999", json={"sort_order": 1})).status_code == 404


async def test_delete(api):
    await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    assert (await api.delete("/api/monitor/watchlist/T00001")).status_code == 204
    assert (await api.delete("/api/monitor/watchlist/T00001")).status_code == 404
    assert (await api.get("/api/monitor/watchlist")).json()["count"] == 0


async def test_watchlist_merges_cached_quote(api):
    await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    from tests.watch_helpers import at, WED
    watch_monitor._QUOTES["T00001"] = {"price": 10100.0, "flu_rt": 1.0, "change_5m": 0.5, "trde_prica": 7.0,
                                       "cntr_str": 120.0, "cntr_tm": "101530", "high": 10200.0, "low": 9900.0,
                                       "upl": 13000.0, "lst": 7000.0, "change": 100.0}
    it = (await api.get("/api/monitor/watchlist")).json()["items"][0]
    assert it["price"] == 10100.0 and it["change_5m_pct"] == 0.5 and it["quote_time"] == "10:15:30"
    assert it["trde_prica"] == 7.0 and it["upl"] == 13000.0


async def _seed_alerts(n):
    async with async_session_factory() as s:
        for i in range(n):
            s.add(AlertEvent(code="T00001", name="테스트1", kind="surge", message=f"m{i}", price=100 + i))
        await s.commit()


async def test_alerts_since_id_limit_and_read(api):
    await _seed_alerts(5)
    body = (await api.get("/api/monitor/alerts")).json()
    ids = [a["id"] for a in body["items"]]
    assert ids == sorted(ids, reverse=True) and body["unread_count"] == 5  # 최신순
    assert [a["message"] for a in body["items"]][0] == "m4"
    newer = (await api.get(f"/api/monitor/alerts?since_id={ids[2]}")).json()["items"]
    assert [a["id"] for a in newer] == ids[:2]
    assert len((await api.get("/api/monitor/alerts?limit=3")).json()["items"]) == 3

    r = await api.post("/api/monitor/alerts/read", json={"ids": [ids[0], ids[1]]})
    assert r.json()["updated"] == 2
    assert (await api.get("/api/monitor/alerts")).json()["unread_count"] == 3
    r = await api.post("/api/monitor/alerts/read", json={"all": True})
    assert r.json()["updated"] == 3
    assert (await api.get("/api/monitor/alerts")).json()["unread_count"] == 0
    assert (await api.post("/api/monitor/alerts/read", json={})).status_code == 422


# ---------------------------------------------------------------- 2단계 (1분봉 상태·보유 종목)

async def test_holdings_endpoint_shape_empty_and_filled(api):
    import datetime as dt
    from app.freshness import KST

    body = (await api.get("/api/monitor/holdings")).json()
    assert body["items"] == [] and body["count"] == 0 and body["fetched_at"] is None and body["poll_sec"] == 60
    assert isinstance(body["stale"], bool)
    now = dt.datetime(2026, 12, 2, 10, 0, 0, tzinfo=KST)
    watch_monitor._HOLDINGS.update({
        "items": [{"code": "0167A0", "name": "SOL", "qty": 3, "avg_price": 17605.0, "cur_price": 17675.0, "pnl_pct": 0.4}],
        "fetched_at": now,
    })
    body = (await api.get("/api/monitor/holdings")).json()
    assert body["count"] == 1 and body["fetched_at"].startswith("2026-12-02T10:00:00")
    assert body["items"][0] == {"code": "0167A0", "name": "SOL", "qty": 3, "avg_price": 17605.0,
                                "cur_price": 17675.0, "pnl_pct": 0.4}


async def test_watchlist_has_bars_1m_field_backward_compatible(api):
    import datetime as dt
    from app.freshness import KST

    await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    await api.post("/api/monitor/watchlist", json={"code": "T00002"})
    items = (await api.get("/api/monitor/watchlist")).json()["items"]
    assert all(i["bars_1m"] is None for i in items)  # 아직 판정 전 -> null
    assert {"price", "flu_rt", "change_5m_pct", "stale"} <= set(items[0])  # 기존 필드 유지
    watch_monitor._BARS_INFO["T00001"] = {"bar_time": "10:00", "vol_ratio": 2.5, "zscore": 1.1, "n_bars": 60,
                                          "evaluated_at": dt.datetime(2026, 12, 2, 10, 1, 5, tzinfo=KST)}
    items = {i["code"]: i for i in (await api.get("/api/monitor/watchlist")).json()["items"]}
    assert items["T00001"]["bars_1m"]["bar_time"] == "10:00" and items["T00001"]["bars_1m"]["vol_ratio"] == 2.5
    assert items["T00002"]["bars_1m"] is None
    assert items["T00001"]["trend"] is None and items["T00002"]["trend"] is None  # 요약이 없으면 null
    snap = {"state": "up", "last_dir": "up", "p10": 0.55, "thr": 0.3, "vwap_gap_pct": 1.2,
            "day_change_pct": 2.0, "bar_value_ratio": 1.3, "since": "13:29", "bar_time": "13:40"}
    watch_monitor._BARS_INFO["T00001"]["trend"] = snap  # Phase 5.145 추세 요약
    items = {i["code"]: i for i in (await api.get("/api/monitor/watchlist")).json()["items"]}
    assert items["T00001"]["trend"] == snap


async def test_delete_clears_bars_state(api):
    await api.post("/api/monitor/watchlist", json={"code": "T00001"})
    watch_monitor._BARS_INFO["T00001"] = {"bar_time": "10:00", "vol_ratio": 1, "zscore": None, "n_bars": 30, "evaluated_at": None}
    assert (await api.delete("/api/monitor/watchlist/T00001")).status_code == 204
    assert "T00001" not in watch_monitor.get_bars_info()
