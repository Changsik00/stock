"""매매 기록·성적 통합 집계 (Phase 5.149) — 순수 함수, DB/네트워크 무관.

자동매매 엔진의 청산 완료 거래(`auto_trade_performance.summarize_by_entry_source`가 짝지은 결과)와
직접매매(`direct_position`) 청산 포지션을 하나의 목록·성적으로 합친다. **읽기 전용 집계만** 하며 판단 문구는 만들지 않는다.

분류(source):
- ``auto``   = 자동매매 엔진의 auto 진입(event_type=entry)
- ``manual`` = 자동매매 엔진의 manual 진입(manual_entry) + 직접매매 포지션(channel=direct)

손익 정의(기존 성과 집계·화면 '오늘 실현손익'과 동일): ``(청산가 - 진입가) × 수량``, 수수료·세금 미반영, 원 단위 **추정**.
- 자동매매 수량은 로그 signal_snapshot.qty(청산 행 우선, 없으면 진입 행, 그래도 없으면 진입 reason의 'K주'). 모두 없으면 손익(원)은 None(정직하게 비움)이며
  거래 수·승패(수익률 기준)에는 포함하고 누적/평균 손익 계산에서만 제외한다(`pnl_unknown`에 개수).
- 직접매매는 ``pnl``(DB 기록 추정치)이 있으면 그것, 없으면 가격차×수량.
- 승패는 수익률(pct_return) 기준: >0 승, <0 패, 0 무승부(승률 분모는 전체 거래 수 — 기존 성과 집계와 같음).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from .auto_trade_performance import summarize_by_entry_source

SMALL_SAMPLE_N = 20  # 거래 수가 이 미만이면 '표본 부족 — 참고용'
SCOPES = ("all", "auto", "manual")

EXIT_REASON_LABEL = {
    "exit_stop_loss": "손절",
    "exit_trail": "트레일 청산",
    "exit_eod_forced": "장마감 강제청산",
    "exit_flow_reversal": "수급반전 청산",
    "exit_manual": "수동 매도",
    "exit_manual_rule": "수동 조건 청산",
}


def _parse_ts(v: Any) -> dt.datetime | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v
    try:
        return dt.datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _snapshot_qty(snapshot: Any) -> int | None:
    if isinstance(snapshot, str):
        try:
            snapshot = json.loads(snapshot)
        except ValueError:
            return None
    if not isinstance(snapshot, dict):
        return None
    try:
        q = int(float(snapshot.get("qty")))
    except (TypeError, ValueError):
        return None
    return q if q > 0 else None


_REASON_QTY = re.compile(r"원,\s*(\d+)주\)")


def _reason_qty(reason: Any) -> int | None:
    """Phase 5.122 이전 로그는 snapshot.qty가 없고 진입 reason에 '(지정가 N원, K주)'로만 남아 있다."""
    m = _REASON_QTY.search(reason) if isinstance(reason, str) else None
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _hold_minutes(entry_ts: Any, exit_ts: Any) -> float | None:
    a, b = _parse_ts(entry_ts), _parse_ts(exit_ts)
    if a is None or b is None:
        return None
    try:
        return round((b - a).total_seconds() / 60, 1)
    except TypeError:  # naive/aware 혼합
        return None


def auto_engine_trades(log_rows: list[dict[str, Any]], name: str = "") -> list[dict[str, Any]]:
    """auto_trade_log 행(ts 오름차순 ``{id,ts,event_type,price,code,signal_snapshot}``) -> 통합 거래 레코드.
    짝짓기는 기존 `summarize_by_entry_source`를 그대로 쓰므로 거래 수가 /api/auto-trade/performance와 항상 같다."""
    by_id = {r["id"]: r for r in log_rows}
    out: list[dict[str, Any]] = []
    for t in summarize_by_entry_source(log_rows)["trades"]:
        entry, exit_ = by_id.get(t["entry_id"], {}), by_id.get(t["exit_id"], {})
        qty = (
            _snapshot_qty(exit_.get("signal_snapshot"))
            or _snapshot_qty(entry.get("signal_snapshot"))
            or _reason_qty(entry.get("reason"))
        )
        pnl = round((t["exit_price"] - t["entry_price"]) * qty) if qty else None
        out.append(
            {
                "key": f"auto-{t['exit_id']}",
                "source": t["entry_source"],
                "channel": "auto_engine",
                "code": entry.get("code") or exit_.get("code") or "",
                "name": name,
                "qty": qty,
                "entry_ts": t["entry_ts"],
                "exit_ts": t["exit_ts"],
                "entry_price": t["entry_price"],
                "exit_price": t["exit_price"],
                "pnl_krw": pnl,
                "pct_return": t["pct_return"],
                "exit_reason": EXIT_REASON_LABEL.get(t["exit_reason"], t["exit_reason"]),
                "hold_minutes": _hold_minutes(t["entry_ts"], t["exit_ts"]),
            }
        )
    return out


def direct_trades(positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """direct_position 행(``{id,code,name,qty,avg_price,entry_at,exit_at,exit_price,exit_reason,pnl,status}``) 중
    청산 완료(closed, 청산가 있음)만 통합 레코드로. 체결 0주(failed)·진행 중은 제외."""
    out: list[dict[str, Any]] = []
    for p in positions:
        if p.get("status") != "closed" or p.get("exit_price") is None or not p.get("avg_price"):
            continue
        avg, ex, qty = float(p["avg_price"]), float(p["exit_price"]), int(p["qty"])
        pnl = float(p["pnl"]) if p.get("pnl") is not None else (ex - avg) * qty
        entry_ts = p["entry_at"].isoformat() if isinstance(p["entry_at"], dt.datetime) else p["entry_at"]
        exit_at = p.get("exit_at")
        exit_ts = exit_at.isoformat() if isinstance(exit_at, dt.datetime) else exit_at
        out.append(
            {
                "key": f"direct-{p['id']}",
                "source": "manual",
                "channel": "direct",
                "code": p["code"],
                "name": p.get("name") or "",
                "qty": qty,
                "entry_ts": entry_ts,
                "exit_ts": exit_ts,
                "entry_price": avg,
                "exit_price": ex,
                "pnl_krw": round(pnl),
                "pct_return": round((ex - avg) / avg * 100, 4),
                "exit_reason": p.get("exit_reason") or "",
                "hold_minutes": _hold_minutes(entry_ts, exit_ts),
            }
        )
    return out


def summarize_records(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """거래 레코드 목록 -> 성적(건수·승패·승률·누적/평균 손익·최대 손실·평균 보유시간)."""
    n = len(trades)
    wins = sum(1 for t in trades if t["pct_return"] > 0)
    losses = sum(1 for t in trades if t["pct_return"] < 0)
    pnls = [t["pnl_krw"] for t in trades if t["pnl_krw"] is not None]
    holds = [t["hold_minutes"] for t in trades if t["hold_minutes"] is not None]
    return {
        "n": n,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(wins / n * 100, 2) if n else None,
        "cumulative_pnl_krw": sum(pnls) if pnls else None,
        "avg_pnl_krw": round(sum(pnls) / len(pnls)) if pnls else None,
        "max_loss_krw": min(pnls) if pnls else None,  # 가장 나쁜 1건(이익뿐이면 가장 작은 이익)
        "avg_hold_minutes": round(sum(holds) / len(holds), 1) if holds else None,
        "pnl_unknown": n - len(pnls),
        "small_sample": n < SMALL_SAMPLE_N,
    }


def _sort_key(t: dict[str, Any]) -> float:
    d = _parse_ts(t["exit_ts"])
    if d is None:
        return 0.0
    if d.tzinfo is None:  # 로그 ts는 tz 포함이 정상이나, naive면 UTC로 간주
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()


def build_trade_records(
    log_rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    scope: str = "all",
    limit: int = 100,
    auto_name: str = "",
) -> dict[str, Any]:
    """통합 응답. 성적(``stats``)은 scope와 무관하게 all/auto/manual 모두 주고, ``trades``만 scope·limit(최신 청산 순)로 자른다."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}")
    everything = auto_engine_trades(log_rows, auto_name) + direct_trades(positions)
    everything.sort(key=_sort_key, reverse=True)
    groups = {
        "all": everything,
        "auto": [t for t in everything if t["source"] == "auto"],
        "manual": [t for t in everything if t["source"] == "manual"],
    }
    return {
        "scope": scope,
        "stats": {k: summarize_records(v) for k, v in groups.items()},
        "trades": groups[scope][: max(0, limit)],
        "total": len(groups[scope]),
        "pnl_basis": "추정 — (청산가 − 진입가) × 수량, 수수료·세금 미반영. 키움 실현손익(ka10074)과 다를 수 있음",
        "small_sample_n": SMALL_SAMPLE_N,
    }
