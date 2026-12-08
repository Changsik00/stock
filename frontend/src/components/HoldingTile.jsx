import { useEffect } from 'react'
import { resetOnError, useAutoTradeState, useDirectTradeState } from '../queries'
import { applyDevMock } from '../devMock'
import { arrowOf, dirClass, fmtPct, holdingOf } from '../tradeView'

// 대시보드 상단 한 줄 타일(Phase 5.121) — 보유 중일 때만 렌더하고 매매 탭으로 이동한다.
// 자동매매 엔진 보유(① — 자동 진입·0167A0 수동 진입)와 직접 매매 보유(② 수동매매, Phase 5.160)를 한 줄씩 보여준다.
// 상태 조회만 하며(주문 없음), 조회 실패·대기 중이면 그 출처의 줄은 그리지 않는다(죽은 요소 금지).
// 30초 폴링은 react-query 훅이 맡는다. 갱신 실패 시 null → 해당 줄 숨김(기존 동작).
// 직전 방문 때 보유 중이던 종목 이름들을 기억해 둔다 — 조회가 끝나기 전에 같은 높이의 빈 자리를 잡아, 보유 중인 사용자가
// 새로고침할 때 타일이 뒤늦게 나타나며 아래 화면 전체가 밀리는 것(CLS)을 막는다. 보유 중이 아니면 자리를 잡지 않는다.
const LAST_KEY = 'stock.dashboard.holdingTile'
function readLast() {
  try {
    const v = JSON.parse(window.localStorage.getItem(LAST_KEY) || 'null')
    if (!v) return []
    return Array.isArray(v.names) ? v.names : v.name ? [v.name] : [] // 예전 형식({name}) 호환
  } catch {
    return []
  }
}
function writeLast(names) {
  try {
    if (names.length) window.localStorage.setItem(LAST_KEY, JSON.stringify({ names }))
    else window.localStorage.removeItem(LAST_KEY)
  } catch {
    /* 저장 불가 환경은 자리 잡기만 건너뛴다 */
  }
}

export default function HoldingTile({ onNavigate }) {
  const autoQ = useAutoTradeState()
  const directQ = useDirectTradeState()
  const rawAuto = resetOnError(autoQ)
  const state = rawAuto ? applyDevMock(rawAuto) : null
  const direct = resetOnError(directQ)

  const rows = []
  if (onNavigate && holdingOf(state)) {
    rows.push({
      key: 'auto',
      name: state.target?.name || state.code,
      pct: state.unrealized_pnl_pct,
      source: state.entry_source === 'manual' ? '수동 진입' : '자동 진입',
    })
  }
  if (onNavigate) {
    for (const p of direct?.positions || []) {
      rows.push({ key: `direct-${p.id}`, name: p.name || p.code, pct: p.pnl_pct, source: '수동매매' })
    }
  }

  const loading = autoQ.isLoading || directQ.isLoading
  const namesKey = rows.map((r) => r.name).join('|')
  useEffect(() => {
    if (!loading) writeLast(namesKey ? namesKey.split('|') : [])
  }, [loading, namesKey])

  if (loading) {
    const last = onNavigate ? readLast() : []
    return last.map((name, i) => (
      <div key={i} className="at-hold-tile" style={{ visibility: 'hidden' }} aria-hidden="true">
        <span className="at-k">보유 중</span>
        <span className="at-hold-name">{name}</span>
        <span className="at-hold-pnl">+0.00%</span>
        <span className="at-sub-inline">· 수동 진입</span>
        <span className="at-hold-go">매매 탭 &rsaquo;</span>
      </div>
    ))
  }
  return rows.map((r) => (
    <button key={r.key} type="button" className="at-hold-tile" onClick={() => onNavigate('auto-trade')} aria-label={`${r.name} 보유 중 — 매매 탭으로 이동`}>
      <span className="at-k">보유 중</span>
      <span className="at-hold-name">{r.name}</span>
      <span className={`at-hold-pnl ${dirClass(r.pct)}`}>
        {r.pct == null ? '-' : `${arrowOf(r.pct) ? `${arrowOf(r.pct)} ` : ''}${fmtPct(r.pct)}`}
      </span>
      <span className="at-sub-inline">· {r.source}</span>
      <span className="at-hold-go" aria-hidden="true">매매 탭 &rsaquo;</span>
    </button>
  ))
}
