import BuyChecklist from './BuyChecklist'
import { useEffect, useRef, useState } from 'react'
import { analyzeDirectRules, directBuy, directSell, fetchDirectState, manualBuyAutoTrade, toggleDirectTrade, updateDirectRules } from '../api'
import { useMonitorWatchlist } from '../queries'
import { describeRules, hasStop, KIND_LABEL, previewActivate, previewTrigger, sameRules } from '../exitRules'
import { arrowOf, dirClass, fmtPct, fmtWon } from '../tradeView'
import Modal from './Modal'
import { Collapsible, RuleEditor } from './ManualTradePanel'
import { SectionCard } from './TradeSection'

// ② 수동매매 — Phase 5.142 2단계(직접 매매) + 5.149 재구성. 실계좌 주문 경로다.
// 주문은 항상 "미리보기 → 확인창 → 주문" 두 단계(서버도 acknowledge 없이는 주문하지 않는다). 자동매매(0167A0)와는
// 스위치·포지션·기록이 모두 별개다. 0167A0(자동매매 대상)은 목록에 함께 보이지만 직접매매 경로가 아니라
// 자동매매 수동 매수 경로(POST /api/auto-trade/manual-buy)로 주문하고, 포지션은 ①이 관리한다.
// Phase 5.152 — 0167A0도 수량/금액/최대를 직접 정하고(자동매매 수량 설정과 별개) 같은 미리보기→확인창→주문 흐름을 쓴다.

const AUTO_CODE = '0167A0'
const MARKET_LABEL = { KOSPI: '코스피', KOSDAQ: '코스닥', ETF: 'ETF' }
const SELECTED_KEY = 'direct-trade-rules-selected'
export const PRESELECT_KEY = 'direct-trade.preselect'
const numFmt = new Intl.NumberFormat('ko-KR')
const MINUS = '−'
const KST_TIME = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

const KST_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' })
const KST_HM = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hour12: false })

const won = (v) => (v === null || v === undefined ? '-' : `${numFmt.format(Math.round(v))}원`)
const manwon = (v) => (v % 10000 === 0 ? `${numFmt.format(v / 10000)}만원` : `${numFmt.format(v)}원`)
// 입력 중인 금액을 한글 단위로 읽어준다: 300000 -> '30만원', 1234500 -> '123만 4,500원', 150000000 -> '1억 5,000만원'.
const koreanWon = (v) => {
  const n = Math.floor(Number(v))
  if (!(n >= 1)) return ''
  const eok = Math.floor(n / 1e8)
  const man = Math.floor((n % 1e8) / 1e4)
  const rest = n % 1e4
  const parts = []
  if (eok) parts.push(`${numFmt.format(eok)}억`)
  if (man) parts.push(`${numFmt.format(man)}만`)
  if (rest) parts.push(numFmt.format(rest))
  return `${parts.join(' ')}원`
}
const signed = (v, unit = '') => (v === null || v === undefined ? '-' : `${v > 0 ? '+' : v < 0 ? MINUS : ''}${numFmt.format(Math.abs(Math.round(v)))}${unit}`)

// 등락·손익 표기 — ▲▼ 병기(색만으로 방향을 전달하지 않는다). 방향색은 가격·손익에만 쓴다.
function Delta({ value, digits = 2 }) {
  if (value === null || value === undefined) return <span className="dt-na">-</span>
  const dir = value > 0 ? 'up' : value < 0 ? 'down' : 'flat'
  const arrow = dir === 'up' ? '▲' : dir === 'down' ? '▼' : ''
  return (
    <span className={`mt-delta ${dir}`}>
      {arrow && <span aria-hidden="true">{arrow}</span>}
      {Math.abs(value).toFixed(digits)}%
    </span>
  )
}

const EVENT_LABEL = {
  switch: '스위치',
  buy_order: '매수 주문',
  buy_filled: '매수 체결',
  buy_failed: '매수 미체결',
  buy_error: '매수 오류',
  buy_unknown: '매수 확인 필요',
  sell_filled: '매도 체결',
  sell_partial: '매도 일부 체결',
  sell_failed: '매도 미체결',
  sell_error: '매도 오류',
  sell_unknown: '매도 확인 필요',
  exit_deferred: '청산 보류',
  rules_update: '조건 수정',
  reconcile_closed: '계좌 대조(종료)',
  reconcile_reopen: '계좌 대조(복구)',
  reconcile_open: '계좌 대조(보유)',
  reconcile_failed: '계좌 대조(미체결)',
}
const WARN_EVENTS = new Set(['buy_failed', 'buy_error', 'buy_unknown', 'sell_failed', 'sell_error', 'sell_unknown', 'exit_deferred'])
const STATUS_LABEL = { opening: '매수 진행 중', open: '보유 중', closing: '매도 진행 중', closed: '청산 완료', failed: '체결 안 됨' }

const holdingOfStatus = (status) => status === 'holding' || status === 'trailing'

// 자동매매 주문 수량 설정 한 줄 — ① 설정의 값을 그대로 읽는다.
function autoSizeText(target) {
  if (!target) return '-'
  if (target.order_mode === 'fixed_qty' && target.order_fixed_qty != null) return `${numFmt.format(target.order_fixed_qty)}주 고정`
  return `1회 ${manwon(target.order_amount_effective ?? target.max_order_notional ?? 50000)} 한도 내 최대 수량`
}

// 기본 청산 조건 — 서버 direct_trader.DEFAULT_RULES(state.default_rules)와 같은 값(Phase 5.161).
// 익절 상한 없이 +3% 도달 후 고점 대비 -1.5%로 따라간다(갭상승 시가에 바로 팔리지 않게).
export const DEFAULT_RULES = [{ kind: 'stop_loss_pct', value: 2 }, { kind: 'trail_pct', value: 1.5, activate_pct: 3 }]
// 예전 기본값(손절 -2% / 익절 +3%)을 그대로 쓰고 있던 브라우저는 한 번만 새 기본값으로 바꾼다.
const OLD_DEFAULT_RULES = [{ kind: 'stop_loss_pct', value: 2 }, { kind: 'take_profit_pct', value: 3 }]
const DEFAULT_VER_KEY = 'direct-trade-rules-default-ver'
const DEFAULT_VER = '2'
function loadSelected() {
  try {
    const v = JSON.parse(window.localStorage.getItem(SELECTED_KEY) || 'null')
    const migrated = window.localStorage.getItem(DEFAULT_VER_KEY) === DEFAULT_VER
    window.localStorage.setItem(DEFAULT_VER_KEY, DEFAULT_VER)
    if (!Array.isArray(v)) return DEFAULT_RULES
    if (!migrated && sameRules(v, OLD_DEFAULT_RULES)) return DEFAULT_RULES
    return v
  } catch {
    return DEFAULT_RULES
  }
}

// 조건 분석(서버 단일 소스) — 300ms 디바운스, 주문·상태 변경 없음.
function useDirectAnalysis(code, rules, opts = {}) {
  const [res, setRes] = useState(null)
  const [failed, setFailed] = useState(null)
  const seq = useRef(0)
  const key = JSON.stringify([code, rules, opts.entryPrice ?? null, opts.peak ?? null])
  useEffect(() => {
    const my = ++seq.current
    const t = setTimeout(() => {
      analyzeDirectRules(code, rules, opts)
        .then((r) => {
          if (seq.current !== my) return
          setRes({ ...r, key })
          setFailed(null)
        })
        .catch((e) => {
          if (seq.current === my) setFailed(e.message)
        })
    }, 300)
    return () => clearTimeout(t)
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps
  const fresh = res && res.key === key ? res : null
  return { analysis: fresh, stale: !fresh, failed }
}

function PreviewList({ rows }) {
  return (
    <dl className="dt-pv">
      {rows.map(([k, v, cls]) => (
        <div key={k} className="dt-pv-row">
          <dt>{k}</dt>
          <dd className={cls || ''}>{v}</dd>
        </div>
      ))}
    </dl>
  )
}

function BuyConfirm({ pv, busy, error, onCancel, onConfirm }) {
  return (
    <div className="dt-confirm">
      <p className="dt-warnline">실제 계좌로 주문이 나갑니다.</p>
      <PreviewList
        rows={[
          ['종목', `${pv.name} (${pv.code})`],
          ['주문', `${numFmt.format(pv.qty)}주 × ${won(pv.price)} = ${won(pv.notional)}`],
          ['가격 방식', pv.price_mode === 'best' ? '매도 1호가(바로 체결 시도)' : '지정가'],
          ['청산 조건', pv.rules_text],
          ...(pv.adjusted ? [['입력 → 맞춤', `${pv.adjusted.text}`, 'at-warn-text']] : []),
          ['오늘 남은 한도', `${won(pv.remaining_today)} → 주문 후 ${won(pv.remaining_after)}`],
          pv.auto
            ? ['쓸 수 있는 돈', `${won(pv.usable_cash)} (계좌 주문가능금액 — 자동매매 엔진 슬롯을 쓰므로 자동매매 몫을 빼지 않음)`]
            : ['쓸 수 있는 돈', `${won(pv.usable_cash)} (주문가능 ${won(pv.orderable_cash)} − 자동매매 몫 ${won(pv.auto_reserve)})`],
        ]}
      />
      {pv.warnings.length > 0 && (
        <ul className="at-an-list" aria-label="주의">
          {pv.warnings.map((w) => (
            <li key={w} className="at-an-warn"><span><b>주의</b> {w}</span></li>
          ))}
        </ul>
      )}
      {pv.infos?.map((m) => (
        <div key={m} className="at-sub">{m}</div>
      ))}
      <div className="at-sub">
        30초 안에 체결되지 않은 수량은 취소하고, 체결된 수량만 보유합니다. 수수료·세금은 손익에 반영되지 않습니다.
        {pv.auto && ' 이 포지션은 ①에서 관리하며 장마감 강제청산·외인 수급 반전 청산이 함께 적용됩니다.'}
      </div>
      {error && <div className="at-sub at-warn-text" role="alert">{error}</div>}
      <div className="at-row at-row-start">
        <button type="button" className="btn btn-primary" disabled={busy} onClick={onConfirm}>
          {busy ? '주문 처리 중(최대 30초)…' : '주문'}
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onCancel}>취소</button>
      </div>
    </div>
  )
}

function SellConfirm({ pv, busy, error, onCancel, onConfirm }) {
  return (
    <div className="dt-confirm">
      <p className="dt-warnline">실제 계좌로 매도 주문이 나갑니다.</p>
      <PreviewList
        rows={[
          ['종목', `${pv.name} (${pv.code})`],
          ['주문', `${numFmt.format(pv.qty)}주 × ${won(pv.price)} = ${won(pv.notional)} (매수 1호가)`],
          ['평균 단가', won(pv.avg_price)],
          ['추정 손익', `${signed(pv.est_pnl_krw, '원')} (${pv.est_pnl_pct == null ? '-' : `${pv.est_pnl_pct > 0 ? '+' : pv.est_pnl_pct < 0 ? MINUS : ''}${Math.abs(pv.est_pnl_pct).toFixed(2)}%`})`, pv.est_pnl_krw > 0 ? 'up' : pv.est_pnl_krw < 0 ? 'down' : ''],
        ]}
      />
      <div className="at-sub">30초 안에 체결되지 않은 수량은 취소하고 포지션을 유지합니다. 수수료·세금은 반영되지 않은 추정치입니다.</div>
      {error && <div className="at-sub at-warn-text" role="alert">{error}</div>}
      <div className="at-row at-row-start">
        <button type="button" className="btn btn-primary" disabled={busy} onClick={onConfirm}>
          {busy ? '주문 처리 중(최대 30초)…' : '지금 팔기'}
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onCancel}>취소</button>
      </div>
    </div>
  )
}

// 규칙별 발동가(원) — RuleEditor가 쓰는 previewTrigger를 그대로 재사용한다(서버 분석 응답에는 발동가가 없다).
// 기준은 평균 단가, 고점 대비 하락은 max(고점, 평균 단가). 계산은 표시용이고 실제 판정은 서버가 한다.
// '도달 후' 트레일은 고점이 작동가에 닿기 전엔 청산가가 아니라 작동가(위쪽)를 보여준다(Phase 5.161).
const TRIGGER_NAME = { take_profit_pct: '익절가', stop_loss_pct: '손절가', trail_pct: '고점 대비 하락 청산가', target_price: '목표가', stop_price: '손절가' }
const peakOf = (p) => Math.max(p.peak_price || 0, p.avg_price || 0)
function triggerList(p) {
  return (p.rules || [])
    .map((r) => {
      if (r.kind === 'trail_pct') {
        const act = previewActivate(r, p.avg_price)
        if (act != null && peakOf(p) < act) return { kind: r.kind, name: '트레일 작동가', px: act }
        return { kind: r.kind, name: TRIGGER_NAME.trail_pct, px: previewTrigger(r, peakOf(p)) }
      }
      return { kind: r.kind, name: TRIGGER_NAME[r.kind] || KIND_LABEL[r.kind] || r.kind, px: previewTrigger(r, p.avg_price) }
    })
    .filter((t) => t.px != null)
}

// 보유 포지션 모니터링 블록 — ①의 AutoHero와 같은 구조(출처 배지·종목 → 큰 평가손익 → 지금 팔기).
function PositionRow({ p, enabled, windowOpen, onChanged, onSellPreview, notify }) {
  const [editing, setEditing] = useState(false)
  const [rules, setRules] = useState(p.rules)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const { analysis, stale, failed } = useDirectAnalysis(p.code, rules, { entryPrice: p.avg_price, peak: p.peak_price })
  const live = p.status === 'open'
  const nErr = analysis?.errors?.length || 0

  const save = async (acknowledge = false) => {
    setBusy(true)
    setMsg(null)
    try {
      await updateDirectRules(p.id, rules, acknowledge)
      notify('청산 조건을 저장했습니다.')
      setEditing(false)
      await onChanged()
    } catch (e) {
      if (e.status === 409 && !acknowledge && window.confirm(`${e.message}\n\n이대로 저장할까요?`)) {
        await save(true)
        return
      }
      setMsg(`저장 실패: ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  const cur = p.current_price
  const hasCur = cur != null && cur > 0
  const pnl = hasCur ? p.pnl_krw : null
  const pct = hasCur ? p.pnl_pct : null
  const triggers = triggerList(p)
  // 현재가에서 가장 가까운 아래·위 발동가까지 거리(%) — 현재가 기준 (발동가 − 현재가) / 현재가.
  const below = hasCur ? triggers.filter((t) => t.px <= cur).sort((x, y) => y.px - x.px)[0] : null
  const above = hasCur ? triggers.filter((t) => t.px > cur).sort((x, y) => x.px - y.px)[0] : null
  const dist = (t) => (t ? `${t.name} ${fmtPct(((t.px - cur) / cur) * 100)}` : '-')

  let note = null
  if (live) {
    if (!enabled) note = { warn: true, text: '직접 매매가 꺼져 있어 손절·청산 감시가 멈춰 있습니다.' }
    else if (!windowOpen) note = { warn: true, text: '지금은 주문 시간이 아니어서 조건에 닿아도 팔지 않습니다. 다음 장에서 다시 판단합니다.' }
    else note = { warn: false, text: '청산 조건을 10초마다 확인하고, 닿으면 확인 없이 매도 주문을 냅니다(실전 계좌).' }
  }

  return (
    <li className="dt-pos">
      <div className="at-hero-row">
        <div className="at-hero-main">
          <div className="at-hero-label">
            <span className="badge at-src at-src-manual">수동 보유</span>
            {!live && <span className="badge badge-warn">{STATUS_LABEL[p.status] || p.status}</span>}
            {live && !enabled && <span className="badge badge-warn">감시 정지</span>}
            <span className="at-sb-name">{p.name}</span>
            <span className="at-sub-inline">{p.code} · {numFmt.format(p.qty)}주</span>
          </div>
          {pnl == null ? (
            <div className="at-hero">-</div>
          ) : (
            <div className={`at-hero ${dirClass(pct ?? pnl)}`}>
              {arrowOf(pct ?? pnl) && <span aria-hidden="true">{arrowOf(pct ?? pnl)} </span>}
              {fmtWon(pnl)}
              <span className="at-hero-pct"> ({fmtPct(pct)})</span>
            </div>
          )}
          <div className="at-k">평가손익</div>
        </div>
        {live && (
          <button type="button" className="btn btn-secondary" onClick={() => onSellPreview(p)}>지금 팔기</button>
        )}
      </div>
      <div className="dt-pos-grid">
        <div><span className="at-k">평균 단가</span><div className="at-v at-v-sm">{won(p.avg_price)}</div></div>
        <div><span className="at-k">현재가</span><div className="at-v at-v-sm">{hasCur ? won(cur) : '-'}</div></div>
        {(p.rules || []).some((r) => r.kind === 'trail_pct') && (
          <div><span className="at-k">보유 중 고점</span><div className="at-v at-v-sm">{won(peakOf(p))}</div></div>
        )}
        {triggers.map((t) => (
          <div key={t.kind}><span className="at-k">{t.name}</span><div className="at-v at-v-sm">{won(t.px)}</div></div>
        ))}
        <div><span className="at-k">아래 발동가까지</span><div className="at-v at-v-sm">{dist(below)}</div></div>
        <div><span className="at-k">위 발동가까지</span><div className="at-v at-v-sm">{dist(above)}</div></div>
      </div>
      {note && <p className={`at-sub ${note.warn ? 'at-warn-text' : ''}`}>{note.text}</p>}
      <div className={`at-sub ${p.has_stop ? '' : 'at-warn-text'}`}>
        청산 조건: {describeRules(p.rules)}{p.has_stop ? '' : ' (손절 없음)'}
      </div>
      {live && (
        <div className="at-row at-row-start">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setRules(p.rules); setEditing(!editing) }}>
            {editing ? '조건 수정 닫기' : '조건 수정'}
          </button>
        </div>
      )}
      {editing && (
        <div className="dt-pos-edit">
          <RuleEditor
            rules={rules}
            onChange={setRules}
            base={p.avg_price}
            peak={p.peak_price}
            baseNote="발동가는 평균 단가 기준입니다."
            disabled={busy}
            analysis={analysis}
            stale={stale}
            failed={failed}
            direct
          />
          <div className="at-row at-row-start">
            <button type="button" className="btn btn-secondary btn-sm" disabled={busy || nErr > 0 || stale} onClick={() => save(false)}>
              {busy ? '저장 중…' : '조건 저장'}
            </button>
          </div>
          {msg && <div className="at-sub at-warn-text" role="alert">{msg}</div>}
        </div>
      )}
    </li>
  )
}

function LogTable({ rows }) {
  if (!rows.length) return <div className="at-sub">아직 직접 매매 기록이 없습니다.</div>
  return (
    <div className="at-scroll">
      <table className="at-table at-table-log">
        <thead>
          <tr>{['시각', '이벤트', '종목', '수량', '가격', '내용'].map((h) => <th key={h}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="nowrap">{r.ts ? KST_TIME.format(new Date(r.ts)) : '-'}</td>
              <td className="nowrap">
                <span className={`badge ${WARN_EVENTS.has(r.event_type) ? 'badge-warn' : 'badge-info'}`}>{EVENT_LABEL[r.event_type] || r.event_type}</span>
              </td>
              <td className="nowrap">{r.code === '-' ? '-' : r.code}</td>
              <td className="nowrap">{r.qty ?? '-'}</td>
              <td className="nowrap">{r.price == null ? '-' : won(r.price)}</td>
              <td className="at-reason">{r.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function DirectTradePanel({ onPositionsChange = null, autoState = null, onAutoBuy, autoBuyBusy = false, autoBuyNotice = null }) {
  const [state, setState] = useState(null)
  const [stateError, setStateError] = useState(null)
  const [toggleBusy, setToggleBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const watchQ = useMonitorWatchlist()
  const watchItems = (watchQ.data?.items || []).filter((i) => i.code !== AUTO_CODE)
  // 자동매매 대상(0167A0) — 엔진이 보유 중이거나 주문 진행 중이면 목록에서 비활성(사유 표시).
  const autoTarget = autoState?.target
  const autoBlock = !autoState ? null : autoState.status === 'idle' ? null : holdingOfStatus(autoState.status) ? '보유 중 — ①에서 관리' : '주문 진행 중'
  const autoItem = autoTarget ? { code: AUTO_CODE, name: autoTarget.name, market: 'ETF', price: Number(autoState.reference_price) > 0 ? Number(autoState.reference_price) : null, flu_rt: null, auto: true, blocked: autoBlock } : null
  const items = autoItem ? [...watchItems, autoItem] : watchItems

  const [code, setCode] = useState('')
  const [sizeMode, setSizeMode] = useState('qty') // qty | amount | max
  const [sizeVal, setSizeVal] = useState('')
  const [priceMode, setPriceMode] = useState('best') // best | limit
  const [limitVal, setLimitVal] = useState('')
  const [rules, setRules] = useState(loadSelected)
  const [formError, setFormError] = useState(null)
  const [checking, setChecking] = useState(false)

  const [buyPv, setBuyPv] = useState(null) // { pv, body }
  const [sellPv, setSellPv] = useState(null) // { pv, position }
  const [orderBusy, setOrderBusy] = useState(false)
  const [orderError, setOrderError] = useState(null)
  const rootRef = useRef(null)

  // 포지션 목록이 갱신될 때 ③(기록·성적)이 쓰도록 페이지로 올려 보낸다. 첫 응답 전에는 보내지 않는다.
  const onPositionsRef = useRef(onPositionsChange)
  onPositionsRef.current = onPositionsChange
  useEffect(() => {
    if (state) onPositionsRef.current?.(state.positions || [])
  }, [state])

  const load = () =>
    fetchDirectState()
      .then((s) => {
        setState(s)
        setStateError(null)
      })
      .catch((e) => setStateError(e.message))

  useEffect(() => {
    load()
    const t = setInterval(load, 10000)
    return () => clearInterval(t)
  }, [])

  // 모니터 탭의 "매매 탭에서 주문" 버튼이 남긴 종목을 한 번만 받아 미리 선택한다.
  useEffect(() => {
    let pre = null
    try {
      pre = window.localStorage.getItem(PRESELECT_KEY)
      if (pre) window.localStorage.removeItem(PRESELECT_KEY)
    } catch {
      /* 저장 불가 환경은 무시 */
    }
    if (pre) {
      setCode(pre)
      setTimeout(() => rootRef.current?.scrollIntoView({ block: 'start' }), 0)
    }
  }, [])

  useEffect(() => {
    try {
      window.localStorage.setItem(SELECTED_KEY, JSON.stringify(rules))
    } catch {
      /* 무시 */
    }
  }, [rules])

  // 선택이 없거나 목록에서 사라졌으면 첫 종목으로
  useEffect(() => {
    const usable = items.filter((i) => !i.blocked)
    if (usable.length && !code) setCode(usable[0].code)
    // 0167A0을 고른 뒤 엔진이 보유 중으로 바뀌면(매수 직후) 다른 종목으로 돌려놓는다.
    if (code === AUTO_CODE && autoBlock && usable.length) setCode(usable[0].code)
  }, [items.length, autoBlock]) // eslint-disable-line react-hooks/exhaustive-deps

  const selected = items.find((i) => i.code === code) || null
  const isAuto = code === AUTO_CODE
  const enabled = !!state?.enabled
  const lim = state?.limits
  const cash = state?.cash
  const { analysis, stale, failed } = useDirectAnalysis(isAuto ? '' : code, rules)
  const nErr = analysis?.errors?.length || 0

  const handleToggle = async () => {
    const next = !enabled
    if (next && !window.confirm('직접 매매를 켭니다. 켜져 있는 동안 모니터 종목을 실제 계좌로 살 수 있고, 보유 포지션이 청산 조건에 닿으면 확인 없이 자동으로 팔립니다(주문 시간 09:00:30~15:19:30). 켤까요?')) return
    setToggleBusy(true)
    try {
      await toggleDirectTrade(next)
      await load()
    } catch (e) {
      setStateError(e.message)
    } finally {
      setToggleBusy(false)
    }
  }

  const buildBody = (acknowledge) => ({
    code,
    ...(sizeMode === 'max' ? { max: true } : sizeMode === 'qty' ? { qty: Number(sizeVal) } : { amount: Number(sizeVal) }),
    price_mode: priceMode,
    ...(priceMode === 'limit' ? { limit_price: Number(limitVal) } : {}),
    rules,
    acknowledge,
  })

  const handlePreview = async () => {
    setFormError(null)
    setNotice(null)
    if (!code) return setFormError('종목을 고르세요.')
    if (sizeMode !== 'max' && !(Number(sizeVal) >= 1) || !Number.isInteger(Number(sizeVal))) return setFormError(sizeMode === 'qty' ? '수량은 1 이상의 정수로 입력하세요.' : '금액은 1 이상의 정수(원)로 입력하세요.')
    if (priceMode === 'limit' && !(Number(limitVal) >= 1)) return setFormError('지정가를 입력하세요.')
    setChecking(true)
    try {
      if (isAuto) {
        // 0167A0 — 자동매매 수동 매수 경로. 미리보기는 주문 없이 수량·맞춤 결과만 받는다.
        const sizing = sizeMode === 'max' ? { max: true } : sizeMode === 'qty' ? { qty: Number(sizeVal) } : { amount: Number(sizeVal) }
        const r = await manualBuyAutoTrade(rules, false, sizing, true)
        setOrderError(null)
        setBuyPv({ pv: { ...r, auto: true, warnings: r.warnings || [], infos: r.infos || [] }, auto: true, rules, qty: r.qty })
        return
      }
      const r = await directBuy(buildBody(false))
      setOrderError(null)
      // 확정은 미리보기가 정한 수량 그대로(가격이 바뀌어도 미리보기보다 많이 사지 않는다)
      const { amount: _a, max: _m, ...rest } = buildBody(true)
      setBuyPv({ pv: r.preview, body: { ...rest, qty: r.preview.qty } })
    } catch (e) {
      setFormError(e.message)
    } finally {
      setChecking(false)
    }
  }

  const handleBuyConfirm = async () => {
    setOrderBusy(true)
    setOrderError(null)
    try {
      if (buyPv.auto) {
        // 확정은 미리보기 수량 그대로(가격이 바뀌어도 더 많이 사지 않는다). 주의 사항은 확인창에서 이미 보여줬다.
        const res = await onAutoBuy(buyPv.rules, true, { qty: buyPv.qty })
        if (!res?.ok) {
          setOrderError(res?.error || '주문 실패')
          return
        }
        setBuyPv(null)
        setNotice(null)
        return
      }
      const r = await directBuy(buyPv.body)
      setBuyPv(null)
      setNotice(r.message)
      await load()
    } catch (e) {
      setOrderError(e.message)
      await load()
    } finally {
      setOrderBusy(false)
    }
  }

  const handleSellPreview = async (p) => {
    setNotice(null)
    setOrderError(null)
    try {
      const r = await directSell(p.id, false)
      setSellPv({ pv: r.preview, position: p })
    } catch (e) {
      setNotice(`지금 팔기 불가: ${e.message}`)
    }
  }

  const handleSellConfirm = async () => {
    setOrderBusy(true)
    setOrderError(null)
    try {
      const r = await directSell(sellPv.position.id, true)
      setSellPv(null)
      setNotice(r.message)
      await load()
    } catch (e) {
      setOrderError(e.message)
      await load()
    } finally {
      setOrderBusy(false)
    }
  }

  const positions = state?.positions || []
  // 청산 완료는 ③ 기록·성적에 있으므로 여기서는 체결 안 된 주문만 남긴다.
  const failedOrders = (state?.recent_closed || []).filter((p) => p.status === 'failed')
  // 0167A0 수동은 엔진 슬롯을 쓰므로 자동매매 몫을 빼지 않은 주문가능금액을 보여준다.
  const usableNow = isAuto ? cash?.orderable : cash?.usable
  const usableText = usableNow == null ? (cash?.error || '조회 중') : won(usableNow)
  const maxBuyKrw = isAuto ? lim?.max_buy_auto_krw : lim?.max_buy_krw
  const autoReady = !!autoState?.enabled && autoState?.status === 'idle'
  const orderReady = isAuto ? autoReady : enabled

  // 주문 기록 접이식 요약 — 오늘(KST) 건수 + 마지막 한 건(시각·종목·결과).
  const logRows = state?.log || []
  const todayKst = KST_DAY.format(new Date())
  const todayLogs = logRows.filter((r) => r.ts && KST_DAY.format(new Date(r.ts)) === todayKst)
  const lastLog = logRows[0] || null
  const logSummary = !state
    ? '불러오는 중…'
    : lastLog
      ? `오늘 ${todayLogs.length}건 · 마지막 ${KST_HM.format(new Date(lastLog.ts))} ${lastLog.code === '-' ? '' : `${lastLog.code} `}${EVENT_LABEL[lastLog.event_type] || lastLog.event_type}`
      : '기록 없음'

  const buyHero = (
    <>
      {watchQ.isPending ? (
        <div className="mt-skel dt-skel" aria-hidden="true" />
      ) : items.length === 0 ? (
        <div className="at-sub">모니터 탭에 관심 종목이 없습니다. 모니터 탭에서 종목을 추가하면 여기서 고를 수 있습니다.</div>
      ) : (
        <>
          <label className="at-k" htmlFor="dt-code">종목</label>
          <select id="dt-code" className="er-input dt-select" value={code} onChange={(e) => setCode(e.target.value)}>
            {items.map((i) => (
              <option key={i.code} value={i.code} disabled={!!i.blocked} className={i.blocked ? 'dt-opt-off' : ''}>
                {MARKET_LABEL[i.market] ? `[${MARKET_LABEL[i.market]}] ` : ''}{i.name} {i.code}{i.auto ? ' · 자동매매 대상' : ''}{i.blocked ? ` (${i.blocked})` : ''}
              </option>
            ))}
          </select>
          {selected && (
            <div className="dt-quote">
              <span className="at-hero">{selected.price == null ? <span className="dt-na">시세 없음</span> : won(selected.price)}</span>
              <Delta value={selected.flu_rt} />
            </div>
          )}
          {state && (
            <div className="dt-limits">
              <span>쓸 수 있는 돈 <b>{usableText}</b></span>
              <span>오늘 남은 한도 <b>{manwon(lim.remaining_today)}</b></span>
              {!isAuto && (
                <span className={state.window_open ? '' : 'at-warn-text'}>
                  {state.window_open ? '지금 주문 가능' : '지금은 주문 시간이 아님'} · {state.window_text.replace('주문 가능 시간은 ', '').replace('입니다.', '')}
                </span>
              )}
            </div>
          )}
        </>
      )}
    </>
  )

  const monitoring = positions.length > 0
  // 보유 포지션이 있으면 hero는 포지션 모니터링, 매수 폼 전체는 '추가 매수' 접이식으로 내린다.
  const hero = monitoring ? (
    <ul className="dt-pos-list">
      {positions.map((p) => (
        <PositionRow key={p.id} p={p} enabled={enabled} windowOpen={!!state?.window_open} onChanged={load} onSellPreview={handleSellPreview} notify={setNotice} />
      ))}
    </ul>
  ) : buyHero

  const buyBody = (
    <>
      {code && <BuyChecklist code={code} />}
      {items.length > 0 && (
        <div className="at-block dt-form">
          {(
            <>
              <div className="at-k">수량 · 가격</div>
              <div className="at-row at-row-start dt-row0" role="group" aria-label="입력 방식">
                <button type="button" className={`toggle-chip ${sizeMode === 'qty' ? 'active' : ''}`} aria-pressed={sizeMode === 'qty'} onClick={() => { setSizeMode('qty'); setSizeVal('') }}>수량(주)</button>
                <button type="button" className={`toggle-chip ${sizeMode === 'amount' ? 'active' : ''}`} aria-pressed={sizeMode === 'amount'} onClick={() => { setSizeMode('amount'); setSizeVal('') }}>금액(원)</button>
                <button type="button" className={`toggle-chip ${sizeMode === 'max' ? 'active' : ''}`} aria-pressed={sizeMode === 'max'} onClick={() => { setSizeMode('max'); setSizeVal('') }}>최대</button>
                {sizeMode === 'max' ? (
                  <span className="dt-max-val" role="status">
                    {maxBuyKrw == null ? '최대 금액을 확인할 수 없습니다' : `최대 약 ${won(maxBuyKrw)}`}
                  </span>
                ) : (
                <>
                <input
                  className="er-input dt-num"
                  type={sizeMode === 'qty' ? 'number' : 'text'}
                  inputMode="numeric"
                  min="1"
                  step="1"
                  placeholder={sizeMode === 'qty' ? '수량' : '금액(원)'}
                  aria-label={sizeMode === 'qty' ? '수량(주)' : '금액(원)'}
                  // 금액은 천 단위 쉼표로 보여주고, 상태에는 숫자만 둔다(주문 본문은 Number(sizeVal) 그대로).
                  value={sizeMode === 'amount' && sizeVal !== '' ? numFmt.format(Number(sizeVal)) : sizeVal}
                  onChange={(e) => setSizeVal(sizeMode === 'amount' ? e.target.value.replace(/[^0-9]/g, '').replace(/^0+/, '').slice(0, 12) : e.target.value)}
                />
                {sizeMode === 'amount' && koreanWon(sizeVal) && (
                  <span className="dt-max-val" role="status">{koreanWon(sizeVal)}</span>
                )}
                </>
                )}
              </div>
              <div className="at-sub">
                {maxBuyKrw == null ? '최대 금액을 확인할 수 없습니다' : `최대 ${won(maxBuyKrw)}`}
                {' '}(쓸 수 있는 돈·1건 한도·오늘 남은 한도 중 가장 작은 값). 넘게 입력하면 최대 수량으로 줄여서 미리보기에 보여줍니다.
                {isAuto && ` 자동매매 수량 설정과 별개이며 이 수동 매수에만 적용됩니다(자동 진입은 ① 설정대로: ${autoSizeText(autoTarget)}). 1건 최대 ${manwon(lim?.per_order ?? 300000)} · 하루 ${manwon(lim?.daily ?? 1000000)}.`}
              </div>
              {isAuto ? (
                <div className="at-sub">주문 시점의 매도 1호가로 냅니다. 자동매매 엔진이 켜져 있어야 하고, 직접 매매 스위치와는 무관합니다.</div>
              ) : (
                <>
                <div className="at-row at-row-start dt-row0" role="group" aria-label="가격 방식">
                  <button type="button" className={`toggle-chip ${priceMode === 'best' ? 'active' : ''}`} aria-pressed={priceMode === 'best'} onClick={() => setPriceMode('best')}>매도 1호가</button>
                  <button type="button" className={`toggle-chip ${priceMode === 'limit' ? 'active' : ''}`} aria-pressed={priceMode === 'limit'} onClick={() => setPriceMode('limit')}>지정가</button>
                  {priceMode === 'limit' && (
                    <input
                      className="er-input dt-num"
                      type="number"
                      inputMode="numeric"
                      min="1"
                      placeholder="지정가(원)"
                      aria-label="지정가(원)"
                      value={limitVal}
                      onChange={(e) => setLimitVal(e.target.value)}
                    />
                  )}
                </div>
                <div className="at-sub">
                  {priceMode === 'best' ? '주문 시점의 매도 1호가로 냅니다.' : '현재가 ±10% 이내, 호가 단위에 맞는 가격만 받습니다.'} 1건 최대 {manwon(lim?.per_order ?? 300000)} · 하루 {manwon(lim?.daily ?? 1000000)}.
                </div>
                </>
              )}
              <Collapsible
                title="청산 조건"
                summary={describeRules(rules)}
                warn={!hasStop(rules) || nErr > 0}
                badge={analysis && (nErr || analysis.warnings.length) ? { text: [nErr ? `오류 ${nErr}` : '', analysis.warnings.length ? `주의 ${analysis.warnings.length}` : ''].filter(Boolean).join(' · '), error: nErr > 0 } : null}
                storageKey="direct-cond-open"
              >
                <RuleEditor
                  rules={rules}
                  onChange={setRules}
                  base={selected?.price}
                  baseNote="발동가는 현재 시세 기준 예상치이며, 실제 평균 단가에 따라 달라집니다."
                  disabled={orderBusy}
                  analysis={analysis}
                  stale={stale}
                  failed={failed}
                  direct
                />
              </Collapsible>
              <div className="at-row at-row-start">
                <button type="button" className="btn btn-primary" disabled={!orderReady || checking || autoBuyBusy || nErr > 0 || !code} onClick={handlePreview}>
                  {checking ? '확인 중…' : '미리보기'}
                </button>
                {!isAuto && !enabled && <span className="at-sub-inline">직접 매매가 꺼져 있어 주문할 수 없습니다. 위 스위치를 켜세요.</span>}
                {isAuto && !autoReady && <span className="at-sub-inline at-warn-text">{autoState?.enabled ? '이미 보유 중이라 살 수 없습니다.' : '자동매매 엔진이 꺼져 있어 살 수 없습니다(① 스위치를 켜세요).'}</span>}
                {orderReady && nErr > 0 && <span className="at-sub-inline at-warn-text">청산 조건 오류 {nErr}건 — 위 '청산 조건'을 펼쳐 고치세요.</span>}
              </div>
            </>
          )}
          {formError && <div className="at-sub at-warn-text" role="alert">{formError}</div>}
        </div>
      )}
    </>
  )

  return (
    <SectionCard
      title="② 수동매매"
      ariaLabel="수동매매"
      source="manual"
      innerRef={rootRef}
      aside={
        <>
          <span className="badge badge-warn">실주문</span>
          <button
            type="button"
            role="switch"
            aria-checked={enabled}
            aria-label="직접 매매"
            className={`at-switch dt-switch ${enabled ? 'is-on' : ''}`}
            disabled={toggleBusy || !state}
            onClick={handleToggle}
          >
            <span className="at-switch-track" aria-hidden="true"><span className="at-switch-thumb" /></span>
            <span className="at-switch-text">{enabled ? '직접 매매 켜짐' : '직접 매매 꺼짐'}</span>
          </button>
        </>
      }
      hero={hero}
    >
      {stateError && <div className="state" role="alert">직접 매매 상태 조회 실패: {stateError}</div>}
      {notice && <div className="at-sub at-notice" role="status">{notice}</div>}
      <div aria-live="polite">{autoBuyNotice && <div className="at-sub at-notice">{autoBuyNotice}</div>}</div>

      {monitoring ? (
        <Collapsible
          title="추가 매수"
          summary={`쓸 수 있는 돈 ${state ? usableText : '-'} · 오늘 남은 한도 ${lim ? manwon(lim.remaining_today) : '-'}`}
          storageKey="dt-add-buy-open"
        >
          {buyHero}
          {buyBody}
        </Collapsible>
      ) : (
        buyBody
      )}

      <div className="at-block">
        {!monitoring && <div className="at-k">보유 포지션</div>}
        {!state ? (
          !monitoring && <div className="mt-skel dt-skel" aria-hidden="true" />
        ) : positions.length === 0 ? (
          <div className="at-sub">보유 포지션 없음 ({AUTO_CODE} 수동 진입 포지션은 ①에서 관리합니다)</div>
        ) : null}
        {failedOrders.length > 0 && (
          <ul className="dt-closed-list" aria-label="체결 안 된 주문">
            {failedOrders.map((p) => (
              <li key={p.id} className="at-sub at-warn-text">
                체결 안 된 주문: {p.name} {p.code} · {p.qty}주{p.exit_reason && ` · ${p.exit_reason}`}
              </li>
            ))}
          </ul>
        )}
      </div>

      <Collapsible title="주문 기록" summary={logSummary} storageKey="dt-log-open">
        <LogTable rows={logRows} />
      </Collapsible>

      <Modal open={!!buyPv} onClose={() => !orderBusy && setBuyPv(null)} title="매수 주문 확인" maxWidth={520}>
        {buyPv && <BuyConfirm pv={buyPv.pv} busy={orderBusy} error={orderError} onCancel={() => setBuyPv(null)} onConfirm={handleBuyConfirm} />}
      </Modal>
      <Modal open={!!sellPv} onClose={() => !orderBusy && setSellPv(null)} title="지금 팔기 확인" maxWidth={520}>
        {sellPv && <SellConfirm pv={sellPv.pv} busy={orderBusy} error={orderError} onCancel={() => setSellPv(null)} onConfirm={handleSellConfirm} />}
      </Modal>
    </SectionCard>
  )
}
