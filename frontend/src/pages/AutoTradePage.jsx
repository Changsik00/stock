import { useEffect, useMemo, useRef, useState } from 'react'
import {
  addTradeCandidate,
  deleteTradeCandidate,
  fetchAutoTradeLog,
  fetchAutoTradeState,
  fetchDirectState,
  setDirectLimits,
  getTradeCandidates,
  manualBuyAutoTrade,
  manualSellAutoTrade,
  setAutoTradeOrderAmount,
  setAutoTradeOvernightForce,
  syncAutoTradeState,
  toggleAutoTrade,
  updateManualExitRules,
} from '../api'
import DirectTradePanel from '../components/DirectTradePanel'
import { Collapsible } from '../components/ManualTradePanel'
import TradeRecordsPanel from '../components/TradeRecordsPanel'
import { SectionCard } from '../components/TradeSection'
import { AutoHero, EngineRules, EngineSwitch, EngineWatch, PositionCard, TodayGroup } from '../components/TradePanels'
import { applyDevMock } from '../devMock'
import { holdingOf, kstDateStr } from '../tradeView'

const numFmt = new Intl.NumberFormat('ko-KR')

// 원 -> "50만원" (만원 단위로 떨어지지 않으면 원 단위 그대로)
const manwon = (v) => (v % 10000 === 0 ? `${numFmt.format(v / 10000)}만원` : `${numFmt.format(v)}원`)

const AMOUNT_PRESETS = [100000, 300000, 500000, 1000000]

// 매수 수량 설정(Phase 5.142 금액 모드 / 5.146 수량 고정 모드) — 자동 진입·수동 매수 모두 같은 규칙으로 수량을 정한다.
// 보유 중에도 바꿀 수 있으며 다음 진입부터 적용된다. 저장 전 확인창을 거치고, 서버 400 메시지는 그대로 보여준다.
function OrderAmountPanel({ state, onSaved }) {
  const t = state?.target
  const effective = t?.order_amount_effective
  const min = t?.order_amount_min ?? 10000
  const max = t?.order_amount_max ?? 1000000
  const fixedQty = t?.order_fixed_qty ?? null
  const fixed = t?.order_mode === 'fixed_qty' && fixedQty != null
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  if (!t || effective == null) return null

  const ref = Number(state?.reference_price)
  const price = ref > 0 ? ref : null
  const qtyText = fixed
    ? `기준가 ${price ? numFmt.format(price) : '-'}원 기준 약 ${price ? numFmt.format(fixedQty * price) : '-'}원. 금액 설정은 적용되지 않습니다.`
    : price
      ? `예상 약 ${numFmt.format(Math.floor(effective / price))}주 · 기준가 ${numFmt.format(price)}원 기준.`
      : ''
  const parsed = draft === '' ? null : Number(draft)
  const valid = parsed != null && Number.isInteger(parsed) && parsed >= min && parsed <= max

  // payload: 서버로 보낼 body. message: 확인창 문구. done: 저장 후 안내.
  const submit = async (payload, message, done) => {
    if (!window.confirm(message)) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await setAutoTradeOrderAmount(payload)
      setDraft('')
      setNotice(done)
      await onSaved?.()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const saveAmount = (amount) => {
    const label = amount == null ? `기본값(${numFmt.format(max)}원)` : `${numFmt.format(amount)}원`
    // 고정 모드에서 금액을 고르면 고정 모드를 해제하고 금액 모드로 돌아간다는 점을 확인창에 밝힌다.
    if (fixed) {
      return submit(
        { fixed_qty: null, amount },
        `1주 고정 모드를 끄고 금액 모드(${label} 한도)로 돌아갑니다. 다음 매수부터 적용됩니다. 계속할까요?`,
        `저장했습니다. 고정 모드를 해제했고 다음 매수부터 ${label} 한도가 적용됩니다.`,
      )
    }
    return submit(
      { amount },
      `다음 매수부터 ${label} 한도로 삽니다. 계속할까요?`,
      `저장했습니다. 다음 매수부터 ${label} 한도가 적용됩니다.`,
    )
  }

  return (
    <div className="at-block at-amount">
      <div className="at-k">매수 수량 설정</div>
      <div className="at-amount-now">
        {fixed ? `${numFmt.format(fixedQty)}주 고정` : `1회 매수 금액 ${manwon(effective)}`}
        {fixed ? (
          <span className="at-sub-inline"> 검증 모드</span>
        ) : (
          t.order_amount == null && <span className="at-sub-inline"> 기본값</span>
        )}
      </div>
      <div className="at-sub">
        {qtyText.trim() || '기준가를 불러오지 못해 예상 수량은 표시하지 않습니다.'}{' '}
        {fixed
          ? '주문가능금액과 주문 캡이 모자라면 주문하지 않습니다.'
          : '최종 수량은 주문 시점의 매도1호가와 주문가능금액으로 정해집니다.'}
      </div>
      <div className="at-amount-presets">
        {!fixed && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() =>
              submit({ fixed_qty: 1 }, '다음 매수부터 1주만 삽니다. 계속할까요?', '저장했습니다. 다음 매수부터 1주만 삽니다.')
            }
          >
            1주 고정
          </button>
        )}
        {fixed && (
          <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => saveAmount(1000000)}>
            금액 모드로 (100만원)
          </button>
        )}
        {AMOUNT_PRESETS.filter((v) => v >= min && v <= max).map((v) => (
          <button key={v} type="button" className="btn btn-secondary btn-sm" disabled={busy || (!fixed && v === effective)} onClick={() => saveAmount(v)}>
            {manwon(v)}
          </button>
        ))}
        <button type="button" className="btn btn-ghost btn-sm" disabled={busy || (!fixed && t.order_amount == null)} onClick={() => saveAmount(null)}>
          기본값
        </button>
      </div>
      <form
        className="at-add at-amount-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (valid) saveAmount(parsed)
        }}
      >
        <input
          className="er-input"
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          step={10000}
          placeholder={`직접 입력(원, ${numFmt.format(min)}~${numFmt.format(max)})`}
          aria-label="1회 매수 금액(원)"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          disabled={busy}
        />
        <button type="submit" className="btn btn-secondary btn-sm" disabled={busy || !valid}>
          저장
        </button>
      </form>
      {draft !== '' && !valid && (
        <div className="at-sub at-warn-text">{numFmt.format(min)}원 이상 {numFmt.format(max)}원 이하의 정수로 입력합니다.</div>
      )}
      {error && <div className="at-sub at-warn-text" role="alert">저장 실패: {error}</div>}
      {notice && <div className="at-sub at-notice" role="status">{notice}</div>}
    </div>
  )
}

// ④ 수동매매 한도(Phase 5.151) — 직접 매매(②)의 1건·하루 한도. 자동매매 한도와 별개이며 어떤 경우에도 100만원을 넘지 않는다(서버도 검증).
const LIMIT_PRESETS = [10, 30, 50, 100] // 만원

function DirectLimitsCollapsible() {
  const [lim, setLim] = useState(null)
  const [per, setPer] = useState('')
  const [daily, setDaily] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const load = async () => {
    try {
      const s = await fetchDirectState()
      setLim(s.limits)
      setPer(String(s.limits.per_order / 10000))
      setDaily(String(s.limits.daily / 10000))
    } catch (e) {
      setError(e.message)
    }
  }
  useEffect(() => { load() }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const cap = lim?.hard_cap ?? 1000000
  const capMan = cap / 10000
  const minMan = (lim?.min_order ?? 10000) / 10000
  const perN = Number(per)
  const dailyN = Number(daily)
  const numOk = (v) => v !== '' && Number.isFinite(Number(v)) && Number.isInteger(Number(v) * 10000)
  const valid = numOk(per) && numOk(daily) && perN >= minMan && perN <= capMan && dailyN >= perN && dailyN <= capMan
  const changed = lim && (perN * 10000 !== lim.per_order || dailyN * 10000 !== lim.daily)
  const save = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await setDirectLimits(Math.round(perN * 10000), Math.round(dailyN * 10000))
      await load()
      setNotice('저장했습니다. 다음 매수 미리보기부터 적용됩니다.')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  const summary = lim ? `1건 ${manwon(lim.per_order)} · 하루 ${manwon(lim.daily)} (상한 ${manwon(cap)})` : error ? '불러오지 못했습니다' : '불러오는 중…'
  const field = (label, val, setVal, aria) => (
    <div className="at-block">
      <div className="at-k">{label}</div>
      <div className="at-amount-presets" role="group" aria-label={`${label} 프리셋`}>
        {LIMIT_PRESETS.map((m) => (
          <button key={m} type="button" className={`toggle-chip ${Number(val) === m ? 'active' : ''}`} aria-pressed={Number(val) === m} disabled={busy || !lim} onClick={() => setVal(String(m))}>
            {m}만
          </button>
        ))}
        <input
          className="er-input dt-num"
          type="number"
          inputMode="decimal"
          min={minMan}
          max={capMan}
          step={1}
          placeholder="직접 입력(만원)"
          aria-label={aria}
          value={val}
          onChange={(e) => setVal(e.target.value)}
          disabled={busy || !lim}
        />
      </div>
    </div>
  )
  return (
    <Collapsible title="수동매매 한도" summary={summary} warn={!!error && !lim} storageKey="at-dlim-open">
      {field('1건 한도(만원)', per, setPer, '1건 한도(만원)')}
      {field('하루 한도(만원)', daily, setDaily, '하루 한도(만원)')}
      {(per !== '' || daily !== '') && !valid && (
        <div className="at-sub at-warn-text">1건은 {minMan}만원 이상, 하루는 1건 이상, 둘 다 {capMan}만원 이하로 입력합니다.</div>
      )}
      <div className="at-row at-row-start">
        <button type="button" className="btn btn-secondary btn-sm" disabled={busy || !lim || !valid || !changed} onClick={save}>
          {busy ? '저장 중…' : '저장'}
        </button>
      </div>
      <div className="at-sub">자동매매 한도와 별개입니다. 어떤 경우에도 {capMan}만원을 넘지 않습니다.</div>
      {error && <div className="at-sub at-warn-text" role="alert">{error}</div>}
      {notice && <div className="at-sub at-notice" role="status">{notice}</div>}
    </Collapsible>
  )
}

// 오늘 무조건 오버나잇(Phase 5.147) — 오늘 15:10 EOD 강제청산만 건너뛴다(손절·트레일·수급반전은 그대로).
// 날짜가 바뀌면 서버가 자동으로 끈다. 15:30 이후·주말은 켤 수 없다(휴장일은 서버 409 메시지로 안내).
function OvernightForcePanel({ state, onSaved }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  if (!state) return null
  const of = state.overnight_force
  const active = !!of?.active
  const now = new Date()
  const kstDay = new Date(`${kstDateStr(now)}T00:00:00+09:00`).getUTCDay() // 로컬 TZ와 무관하게 KST 요일
  const kstHm = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hour12: false }).format(now)
  const weekend = kstDay === 0 || kstDay === 6
  const afterClose = kstHm >= '15:30'
  const blocked = weekend || afterClose
  const hint = weekend ? '휴장일에는 켤 수 없습니다.' : afterClose ? '15:30 이후에는 켤 수 없습니다 — 오늘 15:10 판단에만 적용되는 옵션입니다.' : null
  const mmdd = of?.date ? `${of.date.slice(5, 7)}/${of.date.slice(8, 10)}` : ''

  const toggle = async () => {
    if (!active) {
      const msg =
        '오늘 15:10 강제청산을 건너뛰고 내일까지 보유합니다. 손절·트레일은 그대로 작동합니다. ' +
        '밤사이 갭하락 위험이 있습니다(최근 63일 중 15일이 −2% 이하 갭, 최악 −13.9%). 내일이 되면 자동으로 꺼집니다. 켤까요?'
      if (!window.confirm(msg)) return
    }
    setBusy(true)
    setError(null)
    try {
      await setAutoTradeOvernightForce(!active)
      await onSaved?.()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="at-block at-overnight">
      <div className="at-k">오늘 무조건 오버나잇</div>
      <div className="at-overnight-row">
        {active ? (
          <span className="badge badge-warn">오늘({mmdd})만 · 내일 자동 해제</span>
        ) : (
          <span className="at-sub-inline">꺼짐 — 오늘 15:10 판단 규칙대로</span>
        )}
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy || (!active && blocked)}
          onClick={toggle}
        >
          {active ? '끄기' : '켜기'}
        </button>
      </div>
      {!active && hint && <div className="at-sub">{hint}</div>}
      {active && <div className="at-sub">오늘 15:10 강제청산을 건너뜁니다. 손절·트레일·수급반전 청산은 그대로 작동합니다.</div>}
      {error && <div className="at-sub at-warn-text" role="alert">설정 실패: {error}</div>}
    </div>
  )
}

function priceLabel(v) {
  return v === null || v === undefined ? '-' : `${numFmt.format(v)}원`
}

// 백엔드가 주는 entry_at/ts는 ISO8601(UTC) — 로컬 시각 "MM/DD HH:MM:SS"로 짧게 표기.
function formatDateTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('ko-KR', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const EVENT_TYPE_LABEL = {
  settings_change: '설정 변경',
  entry: '진입',
  trail_activate: '트레일 전환',
  exit_trail: '트레일 청산',
  exit_stop_loss: '손절',
  // PLAN.md §5.55(2026-08-06, 실제 손실 사고 이후 안전 규칙) 추가분.
  exit_eod_forced: '장마감 강제청산',
  exit_flow_reversal: '수급반전 조기청산',
  entry_blocked_time: '진입 차단(시간)',
  entry_blocked_risk: '진입 차단(리스크 경보)',
  error: '오류/차단',
  // PLAN.md §5.56(2026-08-11) — 자동 감지 엔진 위에 얹는 수동 매수/매도 버튼.
  manual_entry: '수동 매수',
  exit_manual: '수동 매도',
  // Phase 5.118 — 수동 매수 시 고른 사용자 조건으로 엔진이 낸 청산 / 보유 중 조건 수정 기록.
  exit_manual_rule: '수동 조건 청산',
  manual_rules_update: '수동 조건 수정',
  // PLAN.md §5.71(2026-08-19) — 주문은 접수됐지만 체결 미확인(취소 시도함).
  buy_unconfirmed: '매수 체결 미확인',
  sell_unconfirmed: '매도 체결 미확인',
  sell_pending_auction: '동시호가 매도 대기',
}

// 레버리지/인버스 구분은 분류일 뿐이라 방향색(--up/--down)을 쓰지 않는다(중립 윤곽).
function multipleLabel(multiple) {
  if (multiple > 1) return `레버리지${multiple}X`
  if (multiple < 0) return '인버스'
  return '1배'
}

function MultipleBadge({ multiple }) {
  return <span className="at-mult">{multipleLabel(multiple)}</span>
}

// 수동 매수 종목 후보 관리 (PLAN.md §5.89-1) — 추천(읽기전용) / 후보(사용자 고정, 추가·삭제).
function CandidatePanel() {
  const [data, setData] = useState({ recommended: [], manual: [] })
  const [error, setError] = useState(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)

  const load = async () => {
    try {
      setData(await getTradeCandidates())
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const handleAdd = async (e) => {
    e.preventDefault()
    const c = code.trim().toUpperCase()
    if (!c) return
    setBusy(true)
    try {
      await addTradeCandidate(c)
      setCode('')
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (id) => {
    try {
      await deleteTradeCandidate(id)
      await load()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <div className="at-block">
      {error && <div className="state">후보 처리 실패: {error}</div>}
      <div className="at-k">추천 종목 (시스템 시나리오, 읽기 전용)</div>
      {data.recommended.length === 0 ? (
        <div className="at-sub">오늘 추천 없음</div>
      ) : (
        <div className="at-list">
          {data.recommended.map((r) => (
            <div key={r.id} className="at-item">
              <strong>{r.name}</strong>
              <span className="at-sub-inline">{r.code}</span>
              <MultipleBadge multiple={r.multiple} />
              {r.scenario && <span>{r.scenario}</span>}
              {r.reason && <span className="at-sub-inline">{r.reason}</span>}
            </div>
          ))}
        </div>
      )}

      <div className="at-k at-k-gap">후보 종목 (직접 관리)</div>
      <form onSubmit={handleAdd} className="at-item">
        <input
          className="er-input"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="종목코드 (예: 233740)"
          aria-label="후보 종목코드"
          maxLength={6}
        />
        <button type="submit" className="btn btn-secondary btn-sm" disabled={busy || !code.trim()}>
          {busy ? '추가 중…' : '추가'}
        </button>
      </form>
      {data.manual.length === 0 ? (
        <div className="at-sub">등록된 후보 없음</div>
      ) : (
        data.manual.map((r) => (
          <div key={r.id} className="at-item">
            <strong>{r.name}</strong>
            <span className="at-sub-inline">{r.code}</span>
            <MultipleBadge multiple={r.multiple} />
            <button type="button" className="btn btn-danger btn-sm" onClick={() => handleDelete(r.id)}>
              삭제
            </button>
          </div>
        ))
      )}
    </div>
  )
}

// 동기화 버튼(PLAN.md §5.82) — DB status와 실계좌(kt00018) 보유수량이
// `_confirm_holdings_qty`의 재시도(같은 Phase)로도 못 잡을 만큼 어긋났을 때
// 쓰는 수동 재점검. 2026-09-04 실사고(실제론 팔렸는데 DB는 trailing으로
// 남아있던 것)처럼 발견까지 며칠 걸리는 걸 막으려고, 사용자가 이상하다 싶을
// 때 아무 때나 눌러서 바로 확인할 수 있게 한다. 킬스위치 상태와 무관하게
// 항상 활성(수동 매도와 같은 이유 — 사실을 확인/정정하는 조회 작업이지
// 새 주문이 아니다).
function SyncButton({ onSync, busy, result, error }) {
  return (
    <div className="at-block">
      <div className="at-sub">위 보유 현황이 실제 계좌와 다른 것 같을 때 누릅니다. 잔고만 조회·정정하며 새 주문은 나가지 않습니다.</div>
      <div className="at-row at-row-start">
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onSync}>
          {busy ? '확인 중…' : '동기화'}
        </button>
        {error && <span className="at-sub-inline at-warn-text">정정 실패: {error}</span>}
        {!error && result && (
          <span className="at-sub-inline">
            {result.corrected
              ? `정정함 — ${result.detail}`
              : `일치 확인 — 실보유 ${result.actual_qty}주, 변경 없음`}
          </span>
        )}
      </div>
    </div>
  )
}

// 페이지당 행 수 — api.js fetchAutoTradeLog 기본값과 맞춘다.
const LOG_PAGE_SIZE = 30

function LogPanel({
  rows,
  loading,
  error,
  date,
  onDateChange,
  offset,
  total,
  onPrevPage,
  onNextPage,
  showAll,
  onShowAllChange,
}) {
  const hasPrev = offset > 0
  const hasNext = offset + rows.length < total
  const rangeStart = total === 0 ? 0 : offset + 1
  const rangeEnd = offset + rows.length
  return (
    <div className="at-block">
      <div className="at-sub">최신이 위. 실행뿐 아니라 판단 근거(신호값)까지 그대로 기록합니다.</div>
      <div className="at-row at-row-start at-log-bar">
        <label className="at-date">
          날짜
          <input className="er-input" type="date" value={date} onChange={(e) => onDateChange(e.target.value)} />
        </label>
        {date && (
          <button type="button" className="toggle-chip" onClick={() => onDateChange('')}>
            전체 기간
          </button>
        )}
        {/* PLAN.md §5.73 — 기본은 실제 체결된 거래(진입/청산/수동매수/수동매도)만.
            차단(entry_blocked 계열)/오류/체결미확인/트레일전환은 반복적으로
            쌓여 판단 근거만 장황해지고 정보량이 적다는 지적으로 기본 숨김
            처리, 필요할 때만 이 토글로 펼쳐본다. */}
        <button
          type="button"
          className={`toggle-chip ${showAll ? 'active' : ''}`}
          aria-pressed={showAll}
          onClick={() => onShowAllChange(!showAll)}
        >
          차단·오류 포함
        </button>
        <span className="at-sub-inline">{total === 0 ? '0건' : `${rangeStart}–${rangeEnd} / 총 ${total}건`}</span>
        <div className="at-row at-row-start">
          <button type="button" className="toggle-chip" disabled={!hasPrev} onClick={onPrevPage}>
            이전
          </button>
          <button type="button" className="toggle-chip" disabled={!hasNext} onClick={onNextPage}>
            다음
          </button>
        </div>
      </div>
      {loading && <div className="state">불러오는 중…</div>}
      {error && <div className="state">불러오기 실패: {error}</div>}
      {!loading && !error && rows.length === 0 && (
        <div className="state">
          {date ? '이 날짜엔 기록이 없습니다.' : '아직 기록이 없습니다.'}
          {!showAll && ' (차단·오류 포함으로 보면 나올 수 있습니다)'}
        </div>
      )}
      {!loading && !error && rows.length > 0 && (
        <div className="at-scroll">
          <table className="at-table at-table-log">
            <thead>
              <tr>
                {['시각', '이벤트', '가격', '판단 근거'].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="nowrap">{formatDateTime(r.ts)}</td>
                  <td className="nowrap">
                    <span className={`badge ${r.event_type === 'error' ? 'badge-warn' : 'badge-info'}`}>
                      {EVENT_TYPE_LABEL[r.event_type] || r.event_type}
                    </span>
                  </td>
                  <td className="nowrap">{priceLabel(r.price)}</td>
                  <td className="at-reason">{r.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

// ① 설정 접이식 요약 — 닫혀 있어도 현재 수량 설정과 오버나잇 상태가 보이게(오늘 무조건 오버나잇이면 주황 배지).
function settingsSummary(state) {
  const t = state?.target
  const fixed = t?.order_mode === 'fixed_qty' && t?.order_fixed_qty != null
  const size = fixed ? `${t.order_fixed_qty}주 고정` : t?.order_amount_effective != null ? `1회 ${manwon(t.order_amount_effective)}` : '-'
  return state?.overnight_force?.active ? (
    <>{size} · <span className="badge badge-warn">오늘 무조건 오버나잇</span></>
  ) : (
    `${size} · 오버나잇 판단 규칙대로`
  )
}


// 자동매매 전용 탭(PLAN.md §5.54) — 대시보드와 분리된 이유: 사용자 지적("완전자동매매인데
// 히스토리 관리해야, 탭 하나 따로 만들어야, 대시보드에서 관리하면 안 된다"). 킬스위치는
// 기본 꺼짐(서버 마이그레이션이 enabled=false로 시드)이며, 이 페이지는 그 상태를
// 조회/전환/열람만 한다 — 판단 로직은 전혀 없다(백엔드 collectors/auto_trader.py가 전담).
export default function AutoTradePage() {
  const [state, setState] = useState(null)
  const [stateError, setStateError] = useState(null)
  const [toggleBusy, setToggleBusy] = useState(false)
  const [toggleError, setToggleError] = useState(null)

  const [logRows, setLogRows] = useState([])
  const [logLoading, setLogLoading] = useState(true)
  const [logError, setLogError] = useState(null)
  const [logDate, setLogDate] = useState('')
  const [logOffset, setLogOffset] = useState(0)
  const [logTotal, setLogTotal] = useState(0)
  // PLAN.md §5.73 — 기본은 실제 체결된 거래만(showAll=false -> tradesOnly=true).
  const [logShowAll, setLogShowAll] = useState(false)

  // ③ 기록·성적 — 수동 매수/매도·동기화 직후 다시 불러오도록 키를 올린다(내부 fetch는 TradeRecordsPanel).
  const [recKey, setRecKey] = useState(0)
  // 엔진이 스스로 진입·청산해도(손절·트레일·장마감 등, 버튼을 누르지 않은 경우) ③을 다시 불러온다 —
  // 15초 폴링으로 받은 엔진 상태(보유 여부·진입 시각·매도 대기)가 바뀌면 키를 올린다. 첫 로드는 건너뛴다.
  const engineKey = state ? `${state.status}|${state.entry_at || ''}|${state.pending_sell ? 'p' : ''}` : null
  const prevEngineKey = useRef(null)
  useEffect(() => {
    if (engineKey == null) return
    if (prevEngineKey.current != null && prevEngineKey.current !== engineKey) setRecKey((k) => k + 1)
    prevEngineKey.current = engineKey
  }, [engineKey])

  // 직접 매매 포지션(②가 올려 보낸 목록) — 새로 사거나 청산돼 id·상태 구성이 바뀌면 ③도 다시 불러온다. 첫 로드는 건너뛴다.
  const [directPositions, setDirectPositions] = useState(null)
  const directKey = directPositions ? directPositions.map((p) => `${p.id}:${p.status}`).join(',') : null
  const prevDirectKey = useRef(null)
  useEffect(() => {
    if (directKey == null) return
    if (prevDirectKey.current != null && prevDirectKey.current !== directKey) setRecKey((k) => k + 1)
    prevDirectKey.current = directKey
  }, [directKey])

  // ③ 내역 맨 위 "보유 중" 행 — 자동매매 엔진 보유 + 직접 매매 보유. 값이 같으면 참조가 바뀌지 않도록 메모한다.
  const openRows = useMemo(() => {
    const rows = []
    if (holdingOf(state)) {
      rows.push({
        key: 'engine-open',
        source: state.entry_source === 'manual' ? 'manual' : 'auto',
        channel: 'auto_engine',
        code: state.target?.code ?? null,
        name: state.target?.name ?? null,
        qty: state.entry_qty ?? null,
        entry_ts: state.entry_at ?? null,
        entry_price: state.entry_price ?? null,
        current_price: state.current_price ?? null,
        pnl_krw: state.unrealized_pnl ?? null,
        pct_return: state.unrealized_pnl_pct ?? null,
      })
    }
    for (const p of directPositions || []) {
      rows.push({
        key: `direct-${p.id}`,
        source: 'manual',
        channel: 'direct',
        code: p.code,
        name: p.name,
        qty: p.qty,
        entry_ts: p.entry_at ?? null,
        entry_price: p.avg_price ?? null,
        current_price: p.current_price ?? null,
        pnl_krw: p.pnl_krw ?? null,
        pct_return: p.pnl_pct ?? null,
      })
    }
    return rows
  }, [state, directPositions])

  // PLAN.md §5.56 — 자동 감지 엔진 위에 얹는 수동 매수/매도 버튼 상태.
  const [manualBuyBusy, setManualBuyBusy] = useState(false)
  const [manualBuyError, setManualBuyError] = useState(null)
  const [manualBuyNotice, setManualBuyNotice] = useState(null)
  const [manualSellBusy, setManualSellBusy] = useState(false)
  const [manualSellError, setManualSellError] = useState(null)

  // PLAN.md §5.82 — DB status와 실계좌 잔고를 직접 비교하는 동기화 버튼.
  const [syncBusy, setSyncBusy] = useState(false)
  const [syncResult, setSyncResult] = useState(null)
  const [syncError, setSyncError] = useState(null)

  // ③ 오늘 — KST 오늘 날짜의 전체 일지(차단·오류 포함)로 거래 수·실현손익·차단 수를 계산한다.
  const [todayRows, setTodayRows] = useState([])
  const [todayLoading, setTodayLoading] = useState(true)
  const [todayError, setTodayError] = useState(null)

  const loadState = () => {
    setStateError(null)
    return fetchAutoTradeState()
      .then((s) => setState(applyDevMock(s)))
      .catch((e) => setStateError(e.message))
  }

  const loadToday = () =>
    fetchAutoTradeLog({ date: kstDateStr(), limit: 200, offset: 0, tradesOnly: false })
      .then((body) => {
        setTodayRows(body.rows || [])
        setTodayError(null)
      })
      .catch((e) => setTodayError(e.message))
      .finally(() => setTodayLoading(false))

  const loadLog = () => {
    setLogLoading(true)
    setLogError(null)
    return fetchAutoTradeLog({
      date: logDate || undefined,
      limit: LOG_PAGE_SIZE,
      offset: logOffset,
      tradesOnly: !logShowAll,
    })
      .then((body) => {
        setLogRows(body.rows || [])
        setLogTotal(body.total || 0)
      })
      .catch((e) => setLogError(e.message))
      .finally(() => setLogLoading(false))
  }

  const loadPerformance = () => {
    setRecKey((k) => k + 1)
  }

  const handleLogDateChange = (nextDate) => {
    setLogDate(nextDate)
    setLogOffset(0)
  }

  const handleLogShowAllChange = (nextShowAll) => {
    setLogShowAll(nextShowAll)
    setLogOffset(0)
  }

  const handleLogPrevPage = () => setLogOffset((o) => Math.max(0, o - LOG_PAGE_SIZE))
  const handleLogNextPage = () => setLogOffset((o) => o + LOG_PAGE_SIZE)

  useEffect(() => {
    loadState()
    loadLog()
    loadToday()
    // 실제 주문이 자동으로 나갈 수 있는 화면이라 상태/로그를 열어 둔 동안
    // 15초마다 새로고침한다 — 사용자가 진입/청산이 실제로 언제 일어났는지
    // 화면을 계속 보고 있을 수 있어야 한다(다른 탭들의 60초 폴링보다 짧게 잡음).
    // logDate/logOffset/logShowAll이 바뀌면(날짜 필터/페이지 이동/차단·오류
    // 포함 토글) 이 effect가 다시 돌면서 그 필터로 즉시 다시 불러오고, 15초
    // 타이머도 그 필터를 유지한 채 재시작된다 — 과거 페이지를 보고 있는데
    // 최신 페이지로 튕기지 않는다.
    const timer = setInterval(() => {
      loadState()
      loadLog()
      loadToday()
    }, 15000)
    return () => clearInterval(timer)
  }, [logDate, logOffset, logShowAll])

  const handleToggle = async (nextEnabled) => {
    setToggleError(null)
    setToggleBusy(true)
    try {
      await toggleAutoTrade(nextEnabled)
      await loadState()
    } catch (err) {
      setToggleError(err.message)
    } finally {
      setToggleBusy(false)
    }
  }

  const handleManualBuy = async (rules, acknowledged = false, sizing = null) => {
    setManualBuyError(null)
    setManualBuyNotice(null)
    setManualBuyBusy(true)
    try {
      const next = await manualBuyAutoTrade(rules, acknowledged, sizing)
      const applied = next?.manual_exit_rules
      setManualBuyNotice(
        `수동 매수 완료 — 진입가 ${priceLabel(next?.entry_price)}. 적용 조건: ${
          applied ? applied.summary : '엔진 고정 규칙'
        }${applied && !applied.has_stop ? ' (손절 조건 없음)' : ''} + 장마감 강제청산·외인 수급 반전.`,
      )
      await Promise.all([loadState(), loadLog(), loadToday(), loadPerformance()])
      return { ok: true }
    } catch (err) {
      setManualBuyError(err.message)
      return { ok: false, error: err.message }
    } finally {
      setManualBuyBusy(false)
    }
  }

  const handleUpdateRules = async (rules, acknowledged = false) => {
    await updateManualExitRules(rules, acknowledged)
    await Promise.all([loadState(), loadLog(), loadToday()])
  }

  const handleManualSell = async () => {
    setManualSellError(null)
    setManualBuyNotice(null)
    setManualSellBusy(true)
    try {
      await manualSellAutoTrade()
      await Promise.all([loadState(), loadLog(), loadToday(), loadPerformance()])
    } catch (err) {
      setManualSellError(err.message)
    } finally {
      setManualSellBusy(false)
    }
  }

  const handleSync = async () => {
    setSyncError(null)
    setSyncResult(null)
    setSyncBusy(true)
    try {
      const result = await syncAutoTradeState()
      setSyncResult(result)
      await Promise.all([loadState(), loadLog(), loadToday(), loadPerformance()])
    } catch (err) {
      setSyncError(err.message)
    } finally {
      setSyncBusy(false)
    }
  }

  const holding = holdingOf(state)
  const qty = state?.entry_qty || state?.target?.qty || 1

  return (
    <div className="at-page">
      {stateError && <div className="state">상태 조회 실패: {stateError}</div>}
      {toggleError && <div className="state">엔진 전환 실패: {toggleError}</div>}
      {manualBuyError && <div className="state">수동 매수 실패: {manualBuyError}</div>}
      {manualSellError && <div className="state">수동 매도 실패: {manualSellError}</div>}

      {/* ① 자동매매 — 엔진 상태·지금 감지 중/포지션·오늘·규칙·설정 */}
      <SectionCard
        title="① 자동매매"
        ariaLabel="자동매매"
        source="auto"
        aside={<EngineSwitch state={state} onToggle={handleToggle} busy={toggleBusy} />}
        hero={<AutoHero state={state} onSell={handleManualSell} sellBusy={manualSellBusy} />}
      >
        {!state && !stateError && <div className="at-block"><div className="mt-skel at-chart-skel" aria-hidden="true" /></div>}
        {state && holding && <PositionCard state={state} onUpdateRules={handleUpdateRules} />}
        {state && !holding && <EngineWatch state={state} />}
        {holding && manualBuyNotice && <div className="at-sub at-notice" role="status">{manualBuyNotice}</div>}
        {state && <TodayGroup rows={todayRows} loading={todayLoading} error={todayError} qty={qty} />}
        <EngineRules state={state} />
        {state && (
          <Collapsible title="설정" summary={settingsSummary(state)} storageKey="at-settings-open">
            <div className="at-set-body">
              <OrderAmountPanel state={state} onSaved={loadState} />
              <OvernightForcePanel state={state} onSaved={loadState} />
            </div>
          </Collapsible>
        )}
      </SectionCard>

      {/* ② 수동매매 — 모니터 종목(직접 매매 경로) + 자동매매 대상 0167A0(자동매매 수동 매수 경로) */}
      <DirectTradePanel onPositionsChange={setDirectPositions} autoState={state} onAutoBuy={handleManualBuy} autoBuyBusy={manualBuyBusy} autoBuyNotice={manualBuyNotice} />

      {/* ③ 기록·성적 */}
      <TradeRecordsPanel refreshKey={recKey} openRows={openRows} />

      {/* ④ 엔진 기록·설정 — 주문이 나가지 않는 영역 */}
      <SectionCard
        title="④ 엔진 기록·설정"
        ariaLabel="엔진 기록·설정"
        hero={<p className="at-sub">이 영역에서는 주문이 나가지 않습니다(동기화는 잔고 조회·정정만).</p>}
      >
        <Collapsible title="전체 매매일지" summary="날짜별 조회 · 오늘 일지는 ①에" storageKey="at-log-open">
          <LogPanel
            rows={logRows}
            loading={logLoading}
            error={logError}
            date={logDate}
            onDateChange={handleLogDateChange}
            offset={logOffset}
            total={logTotal}
            onPrevPage={handleLogPrevPage}
            onNextPage={handleLogNextPage}
            showAll={logShowAll}
            onShowAllChange={handleLogShowAllChange}
          />
        </Collapsible>
        <Collapsible title="후보 종목" summary="수동 매수 종목 후보 · 시스템 추천" storageKey="at-cand-open">
          <CandidatePanel />
        </Collapsible>
        <Collapsible
          title="실계좌 동기화"
          summary={syncError ? `정정 실패: ${syncError}` : syncResult ? (syncResult.corrected ? '정정함' : `일치 확인 — 실보유 ${syncResult.actual_qty}주`) : '보유 현황이 실계좌와 다를 때'}
          warn={!!syncError}
          storageKey="at-sync-open"
        >
          <SyncButton onSync={handleSync} busy={syncBusy} result={syncResult} error={syncError} />
        </Collapsible>
        <DirectLimitsCollapsible />
      </SectionCard>
    </div>
  )
}
