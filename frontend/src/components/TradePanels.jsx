import { useEffect, useMemo, useState } from 'react'
import { fetchStockIntraday } from '../api'
import CandleChart from './CandleChart'
import {
  BLOCK_LABEL,
  EVENT_LABEL,
  MODE_BADGE,
  arrowOf,
  dirClass,
  distances,
  entryReasonLine,
  fmtDuration,
  fmtPct,
  fmtPrice,
  fmtWon,
  heldMinutes,
  holdingOf,
  humanLogReason,
  inWindow,
  isEngineSession,
  kstHm,
  kstHms,
  kstMinutesOfDay,
  ladderTicks,
  minutesToForcedExit,
  modeOf,
  summarizeToday,
} from '../tradeView'
import { Collapsible, ManualPosition } from './ManualTradePanel'

// 분 단위 갱신용 현재 시각(보유 시간·강제청산까지 남은 시간). 값이 바뀌는 것을 알리는 용도만.
function useNow(intervalMs = 30000) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), intervalMs)
    return () => clearInterval(t)
  }, [intervalMs])
  return now
}

// 수량 표기 — 보유 중이면 실제 보유 수량, 대기 중이면 "최대 N주(예상) · 5만원 한도". 대기 중 N은
// 기준가(최근 1분봉 종가) 기준 추정치이며 실제 수량은 주문 시점 매도1호가·계좌 주문가능금액으로 정해진다.
function qtyLabel(state) {
  const t = state?.target
  if (!t) return ''
  if (t.qty) return `${t.qty}주`
  if (t.order_mode === 'fixed_qty' && t.order_fixed_qty != null) return `${t.order_fixed_qty}주 고정`
  const cap = t.max_order_notional || 50000
  const budget = t.total_budget || cap
  const limit = Math.min(cap, budget, t.order_amount_effective || budget)
  const ref = Number(state?.reference_price)
  const est = ref > 0 ? Math.floor(limit / ref) : null
  const limitText = `${Math.round(limit / 10000)}만원 한도`
  return est != null ? `최대 ${est}주(예상) · ${limitText}` : `최대 수량 · ${limitText}`
}

// ① 헤더 오른쪽 — 실주문 배지 + 엔진 ON/OFF 스위치. 방향색은 쓰지 않는다.
export function EngineSwitch({ state, onToggle, busy }) {
  const enabled = !!state?.enabled
  return (
    <>
      <span className="badge badge-warn">실주문</span>
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label="자동매매 엔진"
        className={`at-switch ${enabled ? 'is-on' : ''}`}
        disabled={busy || !state}
        onClick={() => onToggle(!enabled)}
      >
        <span className="at-switch-track" aria-hidden="true">
          <span className="at-switch-thumb" />
        </span>
        <span className="at-switch-text">{enabled ? '엔진 켜짐' : '엔진 꺼짐'}</span>
      </button>
    </>
  )
}

// ① 핵심 한 줄 — 엔진 상태 + 대상 + (보유 시) 평가손익·지금 매도. 상태는 큰 글자, 방향색은 손익에만.
export function AutoHero({ state, onSell, sellBusy }) {
  if (!state) return <div className="mt-skel at-sb-skel" aria-hidden="true" />
  const mode = modeOf(state)
  const badge = mode ? MODE_BADGE[mode] : null
  const target = state.target
  const enabled = !!state.enabled
  const holding = holdingOf(state)
  const warnStopped = holding && !enabled
  const pct = state.unrealized_pnl_pct
  let note
  if (warnStopped) note = '엔진이 꺼져 있어 보유 포지션의 손절·청산 감시가 멈춰 있습니다.'
  else if (!enabled) note = '엔진이 꺼져 있어 신호 평가와 자동 주문을 하지 않습니다.'
  else if (holding) note = '청산 조건은 엔진이 자동으로 실행합니다(실전 계좌, 확인 없이 주문).'
  else note = '진입 조건이 충족되면 확인 없이 실제 주문이 나갑니다(실전 계좌).'

  const handleSell = () => {
    if (!window.confirm('실제 계좌로 보유 포지션을 매도합니다. 계속할까요?')) return
    onSell()
  }

  return (
    <>
      <div className="at-hero-row">
        <div className="at-hero-main">
          <div className="at-hero-label">
            {holding && badge && <span className={`badge ${mode === 'manual_holding' ? 'at-src at-src-manual' : mode === 'auto_holding' ? 'at-src at-src-auto' : badge.cls}`}>{badge.label}</span>}
            {warnStopped && <span className="badge badge-warn">엔진 정지</span>}
            <span className="at-sb-name">{target ? target.name : '-'}</span>
            <span className="at-sub-inline">{target ? `${target.code} · ${qtyLabel(state)}` : ''}</span>
          </div>
          {holding ? (
            state.unrealized_pnl == null ? (
              <div className="at-hero">-</div>
            ) : (
              <div className={`at-hero ${dirClass(pct)}`}>
                {arrowOf(pct) && <span aria-hidden="true">{arrowOf(pct)} </span>}
                {fmtWon(state.unrealized_pnl)}
                <span className="at-hero-pct"> ({fmtPct(pct)})</span>
              </div>
            )
          ) : (
            <div className="at-hero">{badge ? badge.label : '-'}</div>
          )}
          {holding && <div className="at-k">평가손익{state.status === 'trailing' ? ' · 트레일링 중' : ''}</div>}
        </div>
        {holding && (
          <button type="button" className="btn btn-secondary" disabled={sellBusy} onClick={handleSell}>
            {sellBusy ? '매도 처리 중…' : '지금 매도'}
          </button>
        )}
      </div>
      <p className={`at-sub ${!enabled && holding ? 'at-warn-text' : ''}`}>{note}</p>
      {target && target.db_code && target.db_code !== target.code && (
        <p className="at-sub at-warn-text">
          주의: DB 상태 행의 종목코드({target.db_code})가 엔진 대상({target.code})과 다릅니다.
        </p>
      )}
    </>
  )
}

const numberText = (v) => new Intl.NumberFormat('ko-KR').format(v)

// 오늘 1분봉 캔들 — 다른 화면(종목 상세·지수 모달)과 같은 CandleChart를 쓰고, 진입가(중립 실선)·
// 손절·트레일 청산(주황 점선)·익절·목표가·트레일 전환(목표 점선)을 기준선으로 겹친다(Phase 5.125).
function MiniChart({ code, state, ticks }) {
  const [bars, setBars] = useState(null)
  const [err, setErr] = useState(false)
  useEffect(() => {
    let alive = true
    const load = () =>
      fetchStockIntraday(code, 1)
        .then((b) => {
          if (alive) {
            setBars(b.bars || [])
            setErr(false)
          }
        })
        .catch(() => alive && setErr(true))
    load()
    const t = setInterval(load, 60000)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [code])

  const entry = state.entry_price
  // 기준선: 진입가(중립) + 발동가 전부 — 손실 쪽(손절·트레일 청산)=경고, 이익 쪽(익절·목표가·트레일 전환)=목표.
  const lineKey = JSON.stringify([entry, ticks.map((t) => [t.key, t.price, t.side, t.label])])
  const markLines = useMemo(
    () =>
      [
        entry != null && { price: Number(entry), label: `진입 ${numberText(entry)}`, tone: 'neutral' },
        ...ticks.map((t) => ({
          price: Number(t.price),
          label: `${t.label} ${numberText(t.price)}`,
          tone: t.side === 'down' ? 'warn' : 'target',
        })),
      ].filter(Boolean),
    // 매 초 리렌더(보유 시간 표시)마다 기준선을 다시 그리지 않도록 값이 바뀔 때만 새 배열을 만든다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [lineKey],
  )

  if (err && !bars) return <div className="at-sub">분봉을 불러오지 못했습니다.</div>
  if (!bars) return <div className="mt-skel at-chart-skel" aria-hidden="true" />
  if (bars.length < 2) return <div className="at-sub">오늘 분봉이 아직 없습니다.</div>

  return (
    <div className="at-chart">
      <CandleChart
        key={code}
        data={bars}
        height={240}
        intraday
        title="캔들 · 거래량 (1분봉 · 오늘)"
        markLines={markLines}
      />
    </div>
  )
}

// ① 보유 중 — 포지션 그룹(항상 보임, 접지 않는다). 평가손익·지금 매도는 ① 핵심 한 줄에 있다.
export function PositionCard({ state, onUpdateRules }) {
  const now = useNow()
  const manual = state.entry_source === 'manual' && state.manual_exit_rules
  const ticks = ladderTicks(state)
  const dist = distances(state, ticks)
  const held = state.entry_at ? heldMinutes(state.entry_at, now) : null
  const toExit = minutesToForcedExit(state.engine_rules, now)
  const reasonLine = entryReasonLine(state.entry_reason, state)

  return (
    <div className="at-block at-position">
      <div className="at-k">포지션</div>
      {(dist.down || dist.up) && (
        <div className="at-dist">
          {dist.down && <span>{dist.down.label}까지 {fmtPct(dist.down.pct, 1)}</span>}
          {dist.down && dist.up && <span className="at-dist-sep" aria-hidden="true"> / </span>}
          {dist.up && <span>{dist.up.label}까지 {fmtPct(dist.up.pct, 1)}</span>}
        </div>
      )}

      <MiniChart code={state.code} state={state} ticks={ticks} />

      <dl className="at-facts">
        <div>
          <dt>진입가 · 수량</dt>
          <dd>{fmtPrice(state.entry_price)} · {state.entry_qty ?? '-'}주</dd>
        </div>
        <div>
          <dt>현재가</dt>
          <dd>{fmtPrice(state.current_price)}</dd>
        </div>
        <div>
          <dt>보유 시간</dt>
          <dd>{held == null ? '-' : fmtDuration(held)}{state.entry_at ? ` (${kstHm(state.entry_at)} 진입)` : ''}</dd>
        </div>
        <div>
          <dt>장마감 강제청산</dt>
          <dd>
            {toExit == null
              ? '-'
              : toExit > 0
                ? `${state.engine_rules.eod_forced_exit_start}까지 ${fmtDuration(toExit)}`
                : '강제청산 시간대'}
          </dd>
        </div>
      </dl>
      <div className="at-reason-line">
        <span className="at-k">진입 근거</span>
        <span className="at-reason-text">{reasonLine || '기록 없음'}</span>
      </div>

      {manual && (
        <Collapsible title="청산 조건" summary="내 조건 + 공통 안전 청산" storageKey="at-exit-open">
          <ManualPosition state={state} onUpdateRules={onUpdateRules} />
        </Collapsible>
      )}
    </div>
  )
}

const FLAG = (v) => (v === true ? { text: '충족', cls: 'badge-info' } : v === false ? { text: '미충족', cls: 'badge-neutral' } : { text: '-', cls: 'badge-neutral' })

// ① 대기 중 — 자동 진입 엔진이 지금 왜 안 사는지(last_eval 기반, 조회 전용).
export function EngineWatch({ state }) {
  const now = useNow(15000)
  const ev = state.last_eval
  const nowMin = kstMinutesOfDay(now)
  const windows = state.engine_rules?.entry_block_windows || []
  const activeWindow = windows.find((w) => inWindow(nowMin, w))
  const ageMs = ev?.at ? now.getTime() - new Date(ev.at).getTime() : null
  const stale = ageMs != null && ageMs > 180000
  const sessionOpen = isEngineSession(nowMin)

  let body
  if (!state.enabled) {
    body = <p className="at-sub">엔진이 꺼져 있어 평가하지 않습니다.</p>
  } else if (!ev) {
    body = <p className="at-sub">{sessionOpen ? '평가 기록 없음 — 서버 재시작 직후이거나 아직 첫 평가 전입니다.' : '엔진 평가 시간 아님 (08:00~20:00 KST 평가)'}</p>
  } else if (!sessionOpen || stale) {
    body = (
      <p className="at-sub">
        {sessionOpen ? '최근 평가가 지연되고 있습니다' : '엔진 평가 시간 아님 (08:00~20:00 KST 평가)'} · 마지막 평가 {kstHms(ev.at)}
      </p>
    )
  } else {
    const g = FLAG(ev.trend_up_recent)
    const v = FLAG(ev.above_vwap)
    const maxEntries = ev.max_entries_per_day ?? 2
    const block = ev.block_reason ? BLOCK_LABEL[ev.block_reason] : activeWindow ? `진입 제한 시간대 (${activeWindow[0]}~${activeWindow[1]})` : null
    body = (
      <dl className="at-eval">
        <div>
          <dt>상승 전환(최근 3분)</dt>
          <dd><span className={`badge at-mode ${g.cls}`}>{g.text}</span></dd>
        </div>
        <div>
          <dt>VWAP 위</dt>
          <dd>
            <span className={`badge at-mode ${v.cls}`}>{v.text}</span>
            {ev.vwap_gap_pct != null ? ` · VWAP 대비 ${fmtPct(ev.vwap_gap_pct)}` : ''}
          </dd>
        </div>
        <div>
          <dt>오늘 자동 진입</dt>
          <dd>{ev.entries_today != null ? `${ev.entries_today}/${maxEntries}` : '-'}</dd>
        </div>
        <div>
          <dt>차단 요인</dt>
          <dd className={block ? 'at-warn-text' : ''}>{block || '없음'}</dd>
        </div>
        <div>
          <dt>마지막 평가</dt>
          <dd>{kstHms(ev.at)}{ev.current_price != null ? ` · 현재가 ${fmtPrice(ev.current_price)}` : ''}</dd>
        </div>
      </dl>
    )
  }
  return (
    <div className="at-block at-eng">
      <div className="at-k">지금 감지 중</div>
      {body}
      <p className="at-sub">상승 전환과 VWAP 위가 모두 충족되고 하루 한도·차단 요인이 없을 때 진입합니다. 참고용 현황이며 매수 권유가 아닙니다.</p>
    </div>
  )
}

// 규칙 접이식 — 진입·청산·손절·시간·오버나잇·리스크·수급 반전. 문구는 백엔드(auto_trade_rules 상수)가 만든다.
// 수동 진입 보유 중에는 엔진 규칙(손절 등)이 적용되지 않으므로 숨기고 포지션의 '청산 조건'만 보인다.
export function EngineRules({ state }) {
  const R = state?.engine_rules
  if (!R?.rule_rows?.length) return null
  if (holdingOf(state) && state.entry_source === 'manual') return null
  return (
    <Collapsible title="규칙" summary={R.rule_summary} storageKey="at-rules-open">
      <ul className="at-rule-list">
        {R.rule_rows.map((r) => (
          <li key={r.key} className="at-rule">
            <span className="at-rule-label">{r.label}</span>
            <span className="at-rule-text">{r.value}</span>
          </li>
        ))}
      </ul>
      <div className="at-sub">사용자가 확정한 규칙을 그대로 보여줍니다. 매매 판단 문구가 아닙니다.</div>
    </Collapsible>
  )
}

// ① 오늘 — 거래 수·실현손익·차단 수를 항상 보이는 한 줄로, 오늘 일지는 접이식으로.
export function TodayGroup({ rows, loading, error, qty }) {
  if (loading) return <div className="at-block"><div className="mt-skel at-today-skel" aria-hidden="true" /></div>
  if (error) return <div className="at-block"><div className="at-sub at-warn-text">오늘 기록을 불러오지 못했습니다: {error}</div></div>
  const sum = summarizeToday(rows, qty)
  let pnlText
  if (sum.pnl != null) pnlText = fmtWon(sum.pnl)
  else if (sum.openEntry) pnlText = '미청산'
  else pnlText = '-'
  const last = rows.length ? rows.reduce((a, b) => (new Date(b.ts) > new Date(a.ts) ? b : a)) : null
  const logSummary = last ? `${rows.length}건 · 마지막 ${kstHm(last.ts)} ${EVENT_LABEL[last.event_type] || last.event_type}` : '기록 없음'
  return (
    <>
      <div className="at-block">
        <div className="at-k">오늘</div>
        <div className="at-today-sum">
          거래 {sum.trades}건 · 실현손익{' '}
          <span className={dirClass(sum.pnl)}>{sum.pnl != null && arrowOf(sum.pnl) ? `${arrowOf(sum.pnl)} ` : ''}{pnlText}</span>
          {' '}· 차단 {sum.blocked}건{sum.errors > 0 ? ` · 오류 ${sum.errors}건` : ''}
        </div>
      </div>
      <Collapsible title="오늘 일지" summary={logSummary} storageKey="at-today-open">
        {rows.length === 0 ? (
          <div className="at-sub">오늘 기록이 없습니다.</div>
        ) : (
          <ul className="at-today-list">
            {rows.map((r) => (
              <li key={r.id} className="at-today-row">
                <span className="at-today-time">{kstHm(r.ts)}</span>
                <span className="at-today-ev">{EVENT_LABEL[r.event_type] || r.event_type}</span>
                <span className="at-today-price">{r.price != null ? fmtPrice(r.price) : ''}</span>
                <span className="at-today-human">
                  {humanLogReason(r)}
                  {r.reason && <span className="at-today-raw">원문: {r.reason}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {sum.unpaired > 0 && <div className="at-sub">전일 진입분 청산 {sum.unpaired}건은 실현손익에서 제외했습니다.</div>}
        <div className="at-sub">실현손익은 오늘 로그의 진입가·청산가 차이(수수료·세금 미반영)입니다.</div>
      </Collapsible>
    </>
  )
}
