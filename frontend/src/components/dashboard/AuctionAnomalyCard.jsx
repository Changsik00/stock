import { useState } from 'react'
import Badge from '../Badge'
import { Delta, Skel } from './MetricTile'
import { signedEokJoLabel } from '../../format'

// 동시호가 이상징후 카드(PLAN.md Phase 5.135) — 종가 동시호가 변동·거래량 배수·시가 갭을 직전 60거래일
// 95퍼센타일과 비교한다. 표시·증거 수집 전용, 매매 신호 아님.
// 방향색(--up/--down)은 변동률 ▲▼에만 쓰고, '이상' 표시는 주황(경고) 배지다.

const num1 = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num2 = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const LIST_PREVIEW = 5

function mmdd(iso) {
  return iso ? iso.slice(5) : ''
}

function dir(v) {
  return v >= 0.005 ? 'up' : v <= -0.005 ? 'down' : ''
}

function Pct({ v }) {
  if (typeof v !== 'number') return <span>-</span>
  return (
    <Delta dir={dir(v)}>
      {v < 0 ? '−' : '+'}
      {num2.format(Math.abs(v))}%
    </Delta>
  )
}

// 퍼센트 문자열(방향 화살표 없이) — 팔로스루 목록용
function plain(v) {
  if (typeof v !== 'number') return '-'
  return `${v < 0 ? '−' : '+'}${num2.format(Math.abs(v))}%`
}

const METRIC_LABEL = { close_jump_pct: '종가 변동', close_vol_ratio: '거래량 배수', open_gap_pct: '시가 갭' }

function Cell({ label, flagged, top, children }) {
  return (
    <div className="au-cell">
      <span className="au-label">{label}</span>
      <span className="au-value">{children}</span>
      <span className={flagged ? 'au-note au-note-warn' : 'au-note'}>
        {flagged ? `이상 · 최근 60일 중 상위 ${top}%` : flagged === false ? '평소 범위' : '판정 불가'}
      </span>
    </div>
  )
}

function IndexRow({ kind, m }) {
  if (!m) return null
  const flagged = Object.values(m.flags).some((f) => f === true)
  return (
    <div className="au-row">
      <div className="au-row-head">
        <Badge kind={kind} />
        {flagged && <Badge kind="warn">이상</Badge>}
      </div>
      <div className="au-cells">
        <Cell label="종가 동시호가 변동" flagged={m.flags.close_jump_pct} top={m.top_pct.close_jump_pct}>
          <Pct v={m.close_jump_pct} />
        </Cell>
        <Cell label="거래량 배수" flagged={m.flags.close_vol_ratio} top={m.top_pct.close_vol_ratio}>
          {typeof m.close_vol_ratio === 'number' ? `${num1.format(m.close_vol_ratio)}배` : '-'}
        </Cell>
        <Cell label="시가 갭" flagged={m.flags.open_gap_pct} top={m.top_pct.open_gap_pct}>
          <Pct v={m.open_gap_pct} />
        </Cell>
      </div>
    </div>
  )
}

function flaggedSummary(item) {
  const parts = []
  for (const [key, name] of [['kospi', '코스피'], ['kosdaq', '코스닥']]) {
    const m = item[key]
    if (!m) continue
    for (const f of Object.keys(METRIC_LABEL)) {
      if (m.flags[f] !== true) continue
      const v = m[f]
      const val = f === 'close_vol_ratio' ? `${num1.format(v)}배` : plain(v)
      parts.push(`${name} ${METRIC_LABEL[f]} ${val}`)
    }
  }
  return parts
}

// 가장 크게 이상인 지수의 팔로스루(종가 변동 이상이면 그 지수, 아니면 코스피)
function followOf(item) {
  const m = (item.kospi?.flags.close_jump_pct && item.kospi) || (item.kosdaq?.flags.close_jump_pct && item.kosdaq) || item.kospi || item.kosdaq
  return m?.follow
}

export default function AuctionAnomalyCard({ data, loading }) {
  const [hintOpen, setHintOpen] = useState(false)
  const [all, setAll] = useState(false)
  const latest = data?.latest
  const hasData = !!(data && data.asof_date && latest)
  const flagged = hasData ? data.flagged || [] : []
  const shown = all ? flagged : flagged.slice(0, LIST_PREVIEW)
  const t = data?.thresholds
  return (
    <>
      <div className="section-title mt-title vr-title">
        <span>
          동시호가 이상
          {hasData && <span className="narr-meta"> {mmdd(data.asof_date)} 기준</span>}
        </span>
        {hasData && (
          <button type="button" className="btn btn-link btn-sm" aria-expanded={hintOpen} onClick={() => setHintOpen((v) => !v)}>
            {hintOpen ? '설명 닫기' : '설명'}
          </button>
        )}
      </div>
      {loading ? (
        <div className="vr-card au-skel" aria-busy="true">
          <Skel w={160} h={26} />
        </div>
      ) : !hasData ? (
        <div className="vr-card vr-state">데이터 없음</div>
      ) : (
        <div className="vr-card">
          <IndexRow kind="kospi" m={latest.kospi} />
          <IndexRow kind="kosdaq" m={latest.kosdaq} />
          {data.today_open && (
            <div className="au-line">
              오늘 시가 갭(장중)
              {['kospi', 'kosdaq'].map((k) =>
                data.today_open[k] ? (
                  <span key={k}>
                    {k === 'kospi' ? '코스피' : '코스닥'} {plain(data.today_open[k].open_gap_pct)}
                    {data.today_open[k].flag ? ' (이상)' : ''}
                  </span>
                ) : null,
              )}
            </div>
          )}
          <div className="au-line">
            <span>외국인 현물(코스피) {signedEokJoLabel(latest.foreign_kospi)}</span>
            <span>코스닥 {signedEokJoLabel(latest.foreign_kosdaq)}</span>
            <span>선물 {signedEokJoLabel(latest.foreign_futures)}</span>
          </div>
          {latest.tags?.length > 0 && (
            <div className="fa-chips au-tags">
              {latest.tags.map((tag) => (
                <span key={tag} className="fa-chip">{tag}</span>
              ))}
            </div>
          )}
          <div className="au-sub">최근 이상 동시호가</div>
          {flagged.length === 0 ? (
            <span className="vr-state">최근 이상으로 판정된 날이 없습니다.</span>
          ) : (
            <div className="fa-list">
              {shown.map((it) => {
                const f = followOf(it)
                return (
                  <div key={it.date} className="au-item">
                    <span className="au-item-head">
                      <span className="au-date">{mmdd(it.date)}</span>
                      {it.tags?.map((tag) => (
                        <span key={tag} className="fa-chip">{tag}</span>
                      ))}
                    </span>
                    <span className="au-item-body">{flaggedSummary(it).join(' · ')}</span>
                    <span className="au-item-follow">
                      익일 시가 {plain(f?.next_open_gap_pct)} · 익일 종가 {plain(f?.next_close_pct)} · 3일 {plain(f?.close_3d_pct)}
                    </span>
                  </div>
                )
              })}
            </div>
          )}
          {flagged.length > LIST_PREVIEW && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAll((v) => !v)}>
              {all ? '접기' : `더 보기 (${flagged.length - LIST_PREVIEW})`}
            </button>
          )}
          <span className="vr-aside">참고용 — 매매 신호 아님</span>
          {hintOpen && (
            <p className="vr-foot">
              종가 동시호가 변동은 15:30 단일가를 15:20 가격과 비교한 변화율, 거래량 배수는 단일가 거래량을 14:00~15:19 분봉 평균 거래량으로
              나눈 값, 시가 갭은 09:00 시가를 직전 거래일 종가와 비교한 값입니다. 각 값의 절댓값이 직전 {t?.window_days}거래일의{' '}
              {t?.pctl}퍼센타일 이상이면 이상으로 표시하며, 이력이 {t?.min_history_days}일 미만이면 판정하지 않습니다. 이상이 잦으면 그날
              표기가 늘어날 수 있습니다. 최근 이상 목록은 종가 동시호가(변동·거래량 배수) 기준이며, 시가 갭은 밤사이 뉴스로 흔히 커져 목록 기준에서 뺐습니다. 옵션만기는 둘째 목요일, MSCI 정기변경은 2·5·8·11월 마지막 거래일로 추정한
              표기이며 실제 일정과 다를 수 있습니다. 이후 흐름(익일 시가·종가, 3거래일 뒤 종가)은 해당일 종가 대비이고, 아직 없으면 -입니다.
              참고용 — 매매 신호 아님.
            </p>
          )}
        </div>
      )}
    </>
  )
}
