import { Skel } from './MetricTile'
import { signedEokJoLabel } from '../../format'

// 외국인 지금 흐름 카드(PLAN.md Phase 5.137) — 누적 순매수 선 대신 최근 10/30분 증감과 5분 막대로 "지금 사는지/파는지"를 보여 준다.
// 표시 전용, 매매 신호 아님. 매수(+)=빨강 --up, 매도(−)=파랑 --down(한국 관행, 수급 금액 표기와 동일), 관망·부족=회색.
// 주황(경고)은 쓰지 않는다. 값은 백만원 → 억/조 표기(signedEokJoLabel).

const ROWS = [
  ['kospi', '코스피 현물'],
  ['kosdaq', '코스닥 현물'],
  ['futures', '선물'],
]
const STATE = {
  buying: ['매수 중', 'up'],
  selling: ['매도 중', 'down'],
  neutral: ['관망', 'flat'],
  insufficient: ['데이터 부족', 'flat'],
}
const BAR_W = 6
const BAR_GAP = 1
const CHART_H = 44

function dirOf(v) {
  return v > 0 ? 'up' : v < 0 ? 'down' : 'flat'
}

function Eok({ v }) {
  if (typeof v !== 'number') return <span className="fm-num flat">–</span>
  return <span className={`fm-num ${dirOf(v)}`}>{signedEokJoLabel(v)}</span>
}

// 5분 증감 막대 — 0 기준선 위(산 금액)/아래(판 금액), 진행 중인 마지막 막대는 옅게.
function Bars({ buckets }) {
  const n = buckets.length
  if (n === 0) return null
  const max = Math.max(1, ...buckets.map((b) => Math.abs(b.delta)))
  const half = CHART_H / 2
  const w = n * (BAR_W + BAR_GAP)
  return (
    <svg className="fm-bars" viewBox={`0 0 ${w} ${CHART_H}`} preserveAspectRatio="none" role="img" aria-label="5분 단위 외국인 순매수 증감 막대">
      <line x1="0" x2={w} y1={half} y2={half} className="fm-base" />
      {buckets.map((b, i) => {
        const h = Math.max(b.delta === 0 ? 0 : 1, (Math.abs(b.delta) / max) * (half - 1))
        const y = b.delta >= 0 ? half - h : half
        return (
          <rect
            key={b.start}
            x={i * (BAR_W + BAR_GAP)}
            y={y}
            width={BAR_W}
            height={h}
            className={`fm-bar ${b.delta >= 0 ? 'up' : 'down'}${b.partial ? ' partial' : ''}`}
          >
            <title>{`${b.start}~ ${signedEokJoLabel(b.delta)}${b.partial ? ' (진행 중)' : ''}`}</title>
          </rect>
        )
      })}
    </svg>
  )
}

// 막대 아래 시간 눈금 — 처음·가운데·마지막 구간 시작 시각만(좁은 화면에서도 겹치지 않게).
function Axis({ buckets }) {
  const n = buckets.length
  if (n === 0) return null
  const ticks = n >= 3 ? [buckets[0], buckets[Math.floor((n - 1) / 2)], buckets[n - 1]] : [buckets[0], buckets[n - 1]]
  return (
    <div className="fm-axis">
      {ticks.map((b, i) => (
        <span key={`${b.start}-${i}`}>{i === ticks.length - 1 && b.partial ? `${b.start}~ (진행 중)` : b.start}</span>
      ))}
    </div>
  )
}

function Row({ label, s, isFutures }) {
  if (!s) {
    return (
      <div className="fm-row">
        <div className="fm-head">
          <span className="fm-label">{label}</span>
          <span className="fm-chip flat">데이터 없음</span>
        </div>
      </div>
    )
  }
  const [stateText, stateCls] = STATE[s.state] || STATE.insufficient
  return (
    <div className="fm-row">
      <div className="fm-head">
        <span className="fm-label">{label}</span>
        <span className={`fm-chip ${stateCls}`}>{stateText}</span>
      </div>
      <div className="fm-nums">
        <span className="fm-stat">
          <span className="fm-k">최근 10분</span>
          <Eok v={s.delta_10m} />
        </span>
        <span className="fm-stat">
          {s.delta_30m === null || s.delta_30m === undefined ? (
            <>
              <span className="fm-k">장 시작 후</span>
              <Eok v={s.since_open} />
            </>
          ) : (
            <>
              <span className="fm-k">30분</span>
              <Eok v={s.delta_30m} />
            </>
          )}
        </span>
      </div>
      <Bars buckets={s.buckets || []} />
      <Axis buckets={s.buckets || []} />
      <div className="fm-cum">
        누적 {signedEokJoLabel(s.cum)}{' '}
        {isFutures
          ? `(오늘 첫 수집값 ${signedEokJoLabel(s.open_value)} 기준)`
          : `(09:00 시가 동시호가 포함 ${signedEokJoLabel(s.open_value)} 시작)`}
      </div>
    </div>
  )
}

export default function ForeignMomentumCard({ data, loading }) {
  const hasData = !!(data && data.as_of)
  const band = data?.thresholds?.neutral_band_million
  return (
    <>
      <div className="section-title mt-title vr-title">
        <span>
          외국인 지금 흐름
          {hasData && <span className="narr-meta"> {data.as_of} 기준</span>}
        </span>
        {hasData && !data.is_today && <span className="fm-prev">전 거래일 {data.date.slice(5).replace('-', '/')}</span>}
      </div>
      {loading ? (
        <div className="vr-card fm-skel" aria-busy="true">
          <Skel w={160} h={26} />
        </div>
      ) : !hasData ? (
        <div className="vr-card vr-state">데이터 없음</div>
      ) : (
        <div className="vr-card">
          {ROWS.map(([key, label]) => (
            <Row key={key} label={label} s={data.series?.[key]} isFutures={key === 'futures'} />
          ))}
          <p className="fm-foot">
            막대 = 5분마다 산(위)/판(아래) 금액. 현물의 09:00 시가 동시호가 물량(선물은 첫 수집 전 물량)은 막대·증감에서 뺍니다. 관망 = 30분 증감 ±
            {typeof band === 'number' ? Math.round(band / 100) : 100}억 미만. 참고용 — 매매 신호 아님.
          </p>
        </div>
      )}
    </>
  )
}
