import { useEffect, useState } from 'react'
import { fetchTradeRecords } from '../api'
import { arrowOf, dirClass, fmtDuration, fmtPct, fmtWon } from '../tradeView'
import { Collapsible } from './ManualTradePanel'
import { SectionCard } from './TradeSection'

// ③ 기록·성적 — 자동/수동 구분별 청산 완료 거래 성적과 내역. 읽기 전용(주문 없음).
// 분류: 자동 = 엔진 auto 진입, 수동 = 엔진 manual 진입 + 직접매매 포지션. 손익은 가격차×수량 추정(수수료·세금 미반영).

const SCOPES = [
  { id: 'all', label: '전체' },
  { id: 'auto', label: '자동' },
  { id: 'manual', label: '수동' },
]
const numFmt = new Intl.NumberFormat('ko-KR')
const SOURCE_LABEL = { auto: '자동', manual: '수동' }
const KST_DATE = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
const won = (v) => (v == null ? '-' : `${numFmt.format(Math.round(v))}원`)

function Stat({ label, value, cls = '' }) {
  return (
    <div className="tr-stat">
      <div className="at-k">{label}</div>
      <div className={`tr-stat-v ${cls}`}>{value}</div>
    </div>
  )
}

const pnlText = (v) => (v == null ? '-' : fmtWon(v))
const arrow = (v) => (v != null && arrowOf(v) ? `${arrowOf(v)} ` : '')

// ③ 핵심 한 줄 — 선택 탭의 누적 손익(추정)을 크게, 거래 수·승률은 보조.
function RecordsHero({ s, sampleN, scopeLabel }) {
  return (
    <>
      <div className="at-k">누적 손익(추정) · {scopeLabel}</div>
      <div className={`at-hero ${dirClass(s.cumulative_pnl_krw)}`}>{arrow(s.cumulative_pnl_krw)}{pnlText(s.cumulative_pnl_krw)}</div>
      <div className="at-sub">
        청산 {s.n}건 · {s.wins}승 {s.losses}패 · 승률 {s.win_rate_pct == null ? '-' : `${s.win_rate_pct.toFixed(1)}%`}
        {s.small_sample && <> <span className="badge badge-warn">표본 부족 — 참고용</span> 거래 {sampleN}건 미만입니다.</>}
      </div>
      {s.pnl_unknown > 0 && <div className="at-sub">수량을 알 수 없는 {s.pnl_unknown}건은 손익(원) 계산에서 제외했습니다.</div>}
    </>
  )
}

export default function TradeRecordsPanel({ refreshKey = 0, openRows = [] }) {
  const [scope, setScope] = useState('all')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [showAll, setShowAll] = useState(false)

  useEffect(() => {
    let alive = true
    setLoading(true)
    fetchTradeRecords(scope, 500)
      .then((d) => {
        if (!alive) return
        setData(d)
        setError(null)
      })
      .catch((e) => alive && setError(e.message))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [scope, refreshKey])

  const stats = data?.stats?.[scope]
  const allRows = data?.trades || []
  const rows = showAll ? allRows : allRows.slice(0, 20)
  const scopeLabel = SCOPES.find((o) => o.id === scope)?.label
  // 보유 중 행 — 범위 칩(전체/자동/수동)에 맞춰 거르고, 성적·요약·20건 자르기에는 넣지 않는다.
  const heldRows = openRows.filter((r) => scope === 'all' || r.source === scope)
  const latest = allRows[0]
  const summary = latest ? (
    <>
      {latest.exit_ts ? KST_DATE.format(new Date(latest.exit_ts)) : '-'} {latest.name || latest.code}{' '}
      <span className={dirClass(latest.pnl_krw ?? latest.pct_return)}>{latest.pnl_krw == null ? '-' : `${arrowOf(latest.pnl_krw) ? `${arrowOf(latest.pnl_krw)} ` : ''}${fmtWon(latest.pnl_krw)}`}</span>
    </>
  ) : (
    '청산 완료 거래 없음'
  )

  return (
    <SectionCard
      title="③ 기록·성적"
      ariaLabel="기록·성적"
      aside={
        <div className="at-row-chips" role="group" aria-label="구분">
          {SCOPES.map((o) => (
            <button
              key={o.id}
              type="button"
              className={`toggle-chip ${scope === o.id ? 'active' : ''} ${o.id === 'all' ? '' : `at-chip-${o.id}`}`}
              aria-pressed={scope === o.id}
              onClick={() => { setScope(o.id); setShowAll(false) }}
            >
              {o.label}
            </button>
          ))}
        </div>
      }
      hero={
        <>
          {error && <div className="state" role="alert">불러오기 실패: {error}</div>}
          {loading && !data && <div className="mt-skel tr-skel" aria-hidden="true" />}
          {stats && <RecordsHero s={stats} sampleN={data.small_sample_n} scopeLabel={scopeLabel} />}
          <div className="at-sub">청산이 끝난 거래만 집계합니다. 손익은 (매도가 − 매수가) × 수량의 추정치로 수수료·세금이 빠져 키움 실현손익과 다를 수 있습니다.{heldRows.length > 0 && ` 보유 중 ${heldRows.length}건은 성적에 포함하지 않습니다.`}</div>
        </>
      }
    >
      {stats && (
        <div className="at-block">
          <div className="tr-stats">
            <Stat label="평균 손익" value={`${arrow(stats.avg_pnl_krw)}${pnlText(stats.avg_pnl_krw)}`} cls={dirClass(stats.avg_pnl_krw)} />
            <Stat label="최대 손실" value={stats.max_loss_krw == null ? '-' : `${arrow(stats.max_loss_krw)}${pnlText(stats.max_loss_krw)}`} cls={dirClass(stats.max_loss_krw)} />
            <Stat label="평균 보유시간" value={stats.avg_hold_minutes == null ? '-' : fmtDuration(stats.avg_hold_minutes)} />
          </div>
        </div>
      )}
      {data && (
        <Collapsible title="거래 내역" summary={summary} storageKey="tr-list-open" defaultOpen>
          <div className="at-sub">최신 청산이 위{data.total > rows.length ? ` · 최근 ${rows.length}건 / 전체 ${data.total}건` : ` · ${data.total}건`}</div>
          {rows.length === 0 && heldRows.length === 0 ? (
            <div className="at-sub">청산 완료 거래가 없습니다.</div>
          ) : (
            <div className="at-scroll">
              <table className="at-table tr-table">
                <thead>
                  <tr>
                    {['청산', '구분', '종목', '수량', '매수가', '매도가', '손익(추정)', '청산 사유'].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {heldRows.map((t) => (
                    <tr key={t.key}>
                      <td className="nowrap"><span className="badge badge-info">보유 중</span></td>
                      <td className="nowrap">
                        <span className={`badge at-src at-src-${t.source}`}>{SOURCE_LABEL[t.source]}</span>
                        {t.channel === 'direct' && <span className="at-sub-inline"> 직접</span>}
                      </td>
                      <td className="nowrap">
                        {t.name || t.code}
                        <span className="at-sub-inline"> {t.code}</span>
                      </td>
                      <td className="nowrap">{t.qty == null ? '-' : `${numFmt.format(t.qty)}주`}</td>
                      <td className="nowrap">{won(t.entry_price)}</td>
                      <td className="nowrap">-</td>
                      {/* 현재가를 모르면 평가손익도 표시하지 않는다 */}
                      <td className={`nowrap ${t.current_price == null || t.pnl_krw == null ? '' : dirClass(t.pnl_krw)}`}>
                        {t.current_price == null || t.pnl_krw == null ? '-' : (
                          <>
                            {arrow(t.pnl_krw)}{fmtWon(t.pnl_krw)}
                            {t.pct_return != null && <span className="at-sub-inline"> {fmtPct(t.pct_return)}</span>}
                            <span className="at-sub-inline"> 평가</span>
                          </>
                        )}
                      </td>
                      <td className="at-reason">-</td>
                    </tr>
                  ))}
                  {rows.map((t) => (
                    <tr key={t.key}>
                      <td className="nowrap">{t.exit_ts ? KST_DATE.format(new Date(t.exit_ts)) : '-'}</td>
                      <td className="nowrap">
                        <span className={`badge at-src at-src-${t.source}`}>{SOURCE_LABEL[t.source]}</span>
                        {t.channel === 'direct' && <span className="at-sub-inline"> 직접</span>}
                      </td>
                      <td className="nowrap">
                        {t.name || t.code}
                        <span className="at-sub-inline"> {t.code}</span>
                      </td>
                      <td className="nowrap">{t.qty == null ? '-' : `${numFmt.format(t.qty)}주`}</td>
                      <td className="nowrap">{won(t.entry_price)}</td>
                      <td className="nowrap">{won(t.exit_price)}</td>
                      <td className={`nowrap ${dirClass(t.pnl_krw ?? t.pct_return)}`}>
                        {t.pnl_krw == null ? '-' : `${arrowOf(t.pnl_krw) ? `${arrowOf(t.pnl_krw)} ` : ''}${fmtWon(t.pnl_krw)}`}
                        <span className="at-sub-inline"> {t.pct_return > 0 ? '+' : t.pct_return < 0 ? '−' : ''}{Math.abs(t.pct_return).toFixed(2)}%</span>
                      </td>
                      <td className="at-reason">{t.exit_reason || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {allRows.length > 20 && (
            <div className="at-row at-row-start">
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShowAll(!showAll)}>
                {showAll ? '접기' : `더 보기 (${allRows.length - 20}건)`}
              </button>
            </div>
          )}
        </Collapsible>
      )}
    </SectionCard>
  )
}
