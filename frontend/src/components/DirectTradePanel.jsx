import { useEffect, useRef, useState } from 'react'
import { analyzeDirectRules, directBuy, directSell, fetchDirectState, toggleDirectTrade, updateDirectRules } from '../api'
import { useMonitorWatchlist } from '../queries'
import { describeRules, hasStop } from '../exitRules'
import Modal from './Modal'
import { Collapsible, RuleEditor } from './ManualTradePanel'

// ② 직접 매매(모니터 종목) — Phase 5.142 2단계. 실계좌 주문 경로다.
// 주문은 항상 "미리보기 → 확인창 → 주문" 두 단계(서버도 acknowledge 없이는 주문하지 않는다). 자동매매(0167A0)와는
// 스위치·포지션·기록이 모두 별개이며, 0167A0은 여기서 고를 수 없다.

const AUTO_CODE = '0167A0'
const SELECTED_KEY = 'direct-trade-rules-selected'
export const PRESELECT_KEY = 'direct-trade.preselect'
const numFmt = new Intl.NumberFormat('ko-KR')
const MINUS = '−'
const KST_TIME = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

const won = (v) => (v === null || v === undefined ? '-' : `${numFmt.format(Math.round(v))}원`)
const manwon = (v) => (v % 10000 === 0 ? `${numFmt.format(v / 10000)}만원` : `${numFmt.format(v)}원`)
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

function loadSelected() {
  const dflt = [{ kind: 'stop_loss_pct', value: 2 }, { kind: 'take_profit_pct', value: 3 }]
  try {
    const v = JSON.parse(window.localStorage.getItem(SELECTED_KEY) || 'null')
    return Array.isArray(v) ? v : dflt
  } catch {
    return dflt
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
          ['오늘 남은 한도', `${won(pv.remaining_today)} → 주문 후 ${won(pv.remaining_after)}`],
          ['쓸 수 있는 돈', `${won(pv.usable_cash)} (주문가능 ${won(pv.orderable_cash)} − 자동매매 몫 ${won(pv.auto_reserve)})`],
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
      <div className="at-sub">30초 안에 체결되지 않은 수량은 취소하고, 체결된 수량만 보유합니다. 수수료·세금은 손익에 반영되지 않습니다.</div>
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

function PositionRow({ p, onChanged, onSellPreview, notify }) {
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

  return (
    <li className="dt-pos">
      <div className="dt-pos-main">
        <div className="dt-pos-name">
          <strong>{p.name}</strong>
          <span className="at-sub-inline">{p.code}</span>
          <span className={`badge ${live ? 'badge-info' : 'badge-warn'}`}>{STATUS_LABEL[p.status] || p.status}</span>
        </div>
        <div className="dt-pos-grid">
          <div><span className="at-k">수량</span><div className="at-v at-v-sm">{numFmt.format(p.qty)}주</div></div>
          <div><span className="at-k">평균 단가</span><div className="at-v at-v-sm">{won(p.avg_price)}</div></div>
          <div><span className="at-k">현재가</span><div className="at-v at-v-sm">{won(p.current_price)}</div></div>
          <div>
            <span className="at-k">수익률</span>
            <div className="at-v at-v-sm"><Delta value={p.pnl_pct} /> <span className="at-sub-inline">{p.pnl_krw == null ? '' : `${signed(p.pnl_krw, '원')}`}</span></div>
          </div>
        </div>
        <div className={`at-sub ${p.has_stop ? '' : 'at-warn-text'}`}>
          청산 조건: {describeRules(p.rules)}{p.has_stop ? '' : ' (손절 없음)'}
        </div>
      </div>
      {live && (
        <div className="at-row at-row-start">
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => onSellPreview(p)}>지금 팔기</button>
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
            <button type="button" className="btn btn-primary btn-sm" disabled={busy || nErr > 0 || stale} onClick={() => save(false)}>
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

export default function DirectTradePanel() {
  const [state, setState] = useState(null)
  const [stateError, setStateError] = useState(null)
  const [toggleBusy, setToggleBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const watchQ = useMonitorWatchlist()
  const items = (watchQ.data?.items || []).filter((i) => i.code !== AUTO_CODE)

  const [code, setCode] = useState('')
  const [sizeMode, setSizeMode] = useState('qty') // qty | amount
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
    if (items.length && !items.some((i) => i.code === code) && !code) setCode(items[0].code)
  }, [items.length]) // eslint-disable-line react-hooks/exhaustive-deps

  const selected = items.find((i) => i.code === code) || null
  const enabled = !!state?.enabled
  const lim = state?.limits
  const cash = state?.cash
  const { analysis, stale, failed } = useDirectAnalysis(code, rules)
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
    ...(sizeMode === 'qty' ? { qty: Number(sizeVal) } : { amount: Number(sizeVal) }),
    price_mode: priceMode,
    ...(priceMode === 'limit' ? { limit_price: Number(limitVal) } : {}),
    rules,
    acknowledge,
  })

  const handlePreview = async () => {
    setFormError(null)
    setNotice(null)
    if (!code) return setFormError('종목을 고르세요.')
    if (!(Number(sizeVal) >= 1) || !Number.isInteger(Number(sizeVal))) return setFormError(sizeMode === 'qty' ? '수량은 1 이상의 정수로 입력하세요.' : '금액은 1 이상의 정수(원)로 입력하세요.')
    if (priceMode === 'limit' && !(Number(limitVal) >= 1)) return setFormError('지정가를 입력하세요.')
    setChecking(true)
    try {
      const r = await directBuy(buildBody(false))
      setOrderError(null)
      setBuyPv({ pv: r.preview, body: buildBody(true) })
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
  const closed = state?.recent_closed || []
  const usableText = cash?.usable == null ? (cash?.error || '조회 중') : `${won(cash.usable)}(자동매매 몫 ${won(cash.auto_reserve)} 제외)`

  return (
    <section className="at-card dt-card" ref={rootRef} aria-label="직접 매매">
      <div className="at-head-row">
        <h2 className="mt-title">② 직접 매매 (모니터 종목)</h2>
        <span className="badge badge-warn at-badge">실주문</span>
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
      </div>
      <p className="at-desc">
        모니터 관심 종목을 직접 사고, 청산 조건에 닿으면 자동으로 팝니다. 0167A0은 ①에서만 거래됩니다. 스위치는 꺼진 상태로 시작하며 자동으로 켜지지 않습니다.
      </p>
      {stateError && <div className="state" role="alert">직접 매매 상태 조회 실패: {stateError}</div>}
      {notice && <div className="at-sub at-notice" role="status">{notice}</div>}

      {state && (
        <div className="dt-limits">
          <span>
            오늘 남은 한도 <b>{manwon(lim.remaining_today)}</b>
          </span>
          <span>쓸 수 있는 돈 <b>{usableText}</b></span>
          <span className={state.window_open ? '' : 'at-warn-text'}>
            {state.window_open ? '지금 주문 가능' : '지금은 주문 시간이 아님'} · {state.window_text.replace('주문 가능 시간은 ', '').replace('입니다.', '')}
          </span>
          <span className="at-sub-inline">1건 최대 {manwon(lim.per_order)} · 하루 {manwon(lim.daily)}</span>
        </div>
      )}

      <div className="at-block dt-form">
        <div className="at-k">종목 · 수량 · 가격</div>
        {watchQ.isPending ? (
          <div className="mt-skel dt-skel" aria-hidden="true" />
        ) : items.length === 0 ? (
          <div className="at-sub">모니터 탭에 관심 종목이 없습니다. 모니터 탭에서 종목을 추가하면 여기서 고를 수 있습니다.</div>
        ) : (
          <>
            <div className="at-add">
              <select className="er-input dt-select" aria-label="종목" value={code} onChange={(e) => setCode(e.target.value)}>
                {items.map((i) => (
                  <option key={i.code} value={i.code}>{i.name} {i.code}</option>
                ))}
              </select>
              {selected && (
                <span className="dt-quote">
                  {selected.price == null ? <span className="dt-na">시세 없음</span> : won(selected.price)} <Delta value={selected.flu_rt} />
                </span>
              )}
            </div>
            <div className="at-row at-row-start" role="group" aria-label="입력 방식">
              <button type="button" className={`toggle-chip ${sizeMode === 'qty' ? 'active' : ''}`} aria-pressed={sizeMode === 'qty'} onClick={() => { setSizeMode('qty'); setSizeVal('') }}>수량(주)</button>
              <button type="button" className={`toggle-chip ${sizeMode === 'amount' ? 'active' : ''}`} aria-pressed={sizeMode === 'amount'} onClick={() => { setSizeMode('amount'); setSizeVal('') }}>금액(원)</button>
              <input
                className="er-input dt-num"
                type="number"
                inputMode="numeric"
                min="1"
                step={sizeMode === 'qty' ? 1 : 1000}
                placeholder={sizeMode === 'qty' ? '수량' : '금액(원)'}
                aria-label={sizeMode === 'qty' ? '수량(주)' : '금액(원)'}
                value={sizeVal}
                onChange={(e) => setSizeVal(e.target.value)}
              />
            </div>
            <div className="at-row at-row-start" role="group" aria-label="가격 방식">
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
              {priceMode === 'best' ? '주문 시점의 매도 1호가로 냅니다.' : '현재가 ±10% 이내, 호가 단위에 맞는 가격만 받습니다.'} 1건 최대 {manwon(lim?.per_order ?? 300000)}.
            </div>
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
              <button type="button" className="btn btn-primary" disabled={!enabled || checking || nErr > 0 || !code} onClick={handlePreview}>
                {checking ? '확인 중…' : '미리보기'}
              </button>
              {!enabled && <span className="at-sub-inline">직접 매매가 꺼져 있어 주문할 수 없습니다. 위 스위치를 켜세요.</span>}
              {enabled && nErr > 0 && <span className="at-sub-inline at-warn-text">청산 조건 오류 {nErr}건 — 위 '청산 조건'을 펼쳐 고치세요.</span>}
            </div>
            {formError && <div className="at-sub at-warn-text" role="alert">{formError}</div>}
          </>
        )}
      </div>

      <div className="at-block">
        <div className="at-k">보유 포지션 (직접 매매)</div>
        {!state ? (
          <div className="mt-skel dt-skel" aria-hidden="true" />
        ) : positions.length === 0 ? (
          <div className="at-sub">직접 매매 보유 포지션 없음</div>
        ) : (
          <ul className="dt-pos-list">
            {positions.map((p) => (
              <PositionRow key={p.id} p={p} onChanged={load} onSellPreview={handleSellPreview} notify={setNotice} />
            ))}
          </ul>
        )}
        {closed.length > 0 && (
          <details className="at-details dt-closed">
            <summary>최근 청산·미체결 {closed.length}건</summary>
            <ul className="dt-closed-list">
              {closed.map((p) => (
                <li key={p.id} className="at-sub">
                  {p.name} {p.code} · {STATUS_LABEL[p.status]} · {p.qty}주
                  {p.exit_price != null && ` · 매도 ${won(p.exit_price)}`}
                  {p.pnl != null && ` · 추정 손익 ${signed(p.pnl, '원')}`}
                  {p.exit_reason && ` · ${p.exit_reason}`}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>

      <div className="at-block">
        <div className="at-k">직접 매매 기록 (최신이 위, 자동매매 일지와 별개)</div>
        <LogTable rows={state?.log || []} />
      </div>

      <Modal open={!!buyPv} onClose={() => !orderBusy && setBuyPv(null)} title="매수 주문 확인" maxWidth={520}>
        {buyPv && <BuyConfirm pv={buyPv.pv} busy={orderBusy} error={orderError} onCancel={() => setBuyPv(null)} onConfirm={handleBuyConfirm} />}
      </Modal>
      <Modal open={!!sellPv} onClose={() => !orderBusy && setSellPv(null)} title="지금 팔기 확인" maxWidth={520}>
        {sellPv && <SellConfirm pv={sellPv.pv} busy={orderBusy} error={orderError} onCancel={() => setSellPv(null)} onConfirm={handleSellConfirm} />}
      </Modal>
    </section>
  )
}
