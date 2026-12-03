import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { addMonitorWatch, deleteMonitorWatch, markMonitorAlertsRead, patchMonitorWatch } from '../api'
import Modal from '../components/Modal'
import StockDetailModal from '../components/StockDetailModal'
import StockSearch from '../components/StockSearch'
import { PRESELECT_KEY } from '../components/DirectTradePanel'
import { useMonitorAlerts, useMonitorHoldings, useMonitorWatchlist } from '../queries'

// 모니터 탭(PLAN.md Phase 5.141 1~2단계) — 관심 종목 시세(서버 10초 루프) + 1분봉 상태 + 보유 종목 + 알림함. 이 탭에서는 주문하지 않는다
// (종목 줄의 '매매 탭에서 주문'은 매매 탭으로 이동만 한다, Phase 5.142).
// 알림 판정은 서버가 한다(quant/watch_alerts.py). 이 화면은 표시·편집·브라우저 알림만 맡는다.

const NOTIFY_KEY = 'monitor.notify'
const priceFmt = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 2 })
const KST_TIME = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})
const KST_DAY = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }) // YYYY-MM-DD

// 알림 종류 라벨. dir: 가격 방향이 분명한 종류만 ▲▼ 색을 쓴다(나머지는 중립 회색).
const KIND = {
  target_up: { label: '목표가', dir: 'up' },
  target_down: { label: '목표가', dir: 'down' },
  surge: { label: '급등', dir: 'up' },
  plunge: { label: '급락', dir: 'down' },
  fast_move: { label: '5분 급변' },
  limit_near: { label: '상·하한가 근접' },
  new_high_52w: { label: '52주 신고가', dir: 'up' },
  new_low_52w: { label: '52주 신저가', dir: 'down' },
  volume_spike: { label: '거래량 급증' },
  ma_golden: { label: '골든크로스 1분', dir: 'up' },
  ma_dead: { label: '데드크로스 1분', dir: 'down' },
  holding_profit: { label: '보유 수익률', dir: 'up' },
  holding_loss: { label: '보유 수익률', dir: 'down' },
  // 직접 매매(Phase 5.142 2단계) — 주문 결과 알림. 방향색 없이 중립(체결 방향이 아니라 처리 결과를 알린다).
  direct_buy: { label: '직접 매수' },
  direct_sell: { label: '직접 매도' },
  direct_fail: { label: '직접 매매 확인 필요' },
}

function kstTime(iso) {
  return iso ? KST_TIME.format(new Date(iso)) : null
}

function alertTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  return KST_DAY.format(d) === KST_DAY.format(new Date()) ? KST_TIME.format(d) : `${KST_DAY.format(d).slice(5)} ${KST_TIME.format(d).slice(0, 5)}`
}

// 거래대금(백만원) -> 억/조 표기
function eokLabel(million) {
  if (million === null || million === undefined) return '-'
  const eok = million / 100
  if (eok >= 10000) return `${(eok / 10000).toFixed(2)}조`
  return `${priceFmt.format(Math.round(eok))}억`
}

// 등락 표기: 절댓값 + ▲▼ (색만으로 방향을 전달하지 않는다)
function Delta({ value, digits = 2 }) {
  if (value === null || value === undefined) return <span className="mon-na">-</span>
  const dir = value > 0 ? 'up' : value < 0 ? 'down' : 'flat'
  const arrow = dir === 'up' ? '▲' : dir === 'down' ? '▼' : ''
  return (
    <span className={`mt-delta ${dir}`}>
      {arrow && <span aria-hidden="true">{arrow}</span>}
      {Math.abs(value).toFixed(digits)}%
      <span className="mt-sr">{dir === 'up' ? ' 상승' : dir === 'down' ? ' 하락' : ' 보합'}</span>
    </span>
  )
}

// 목표가 입력 — 포커스를 잃거나 Enter면 저장, 비우면 해제
function TargetInput({ label, value, onSave }) {
  const [text, setText] = useState(value == null ? '' : String(value))
  useEffect(() => setText(value == null ? '' : String(value)), [value])

  function commit() {
    const t = text.trim().replace(/,/g, '')
    const next = t === '' ? null : Number(t)
    if (next !== null && (!Number.isFinite(next) || next <= 0)) {
      setText(value == null ? '' : String(value))
      return
    }
    if (next !== (value ?? null)) onSave(next)
  }

  return (
    <label className="mon-target">
      <span className="mon-target-label">{label}</span>
      <input
        type="text"
        inputMode="decimal"
        className="mon-target-input"
        value={text}
        placeholder="-"
        aria-label={`목표가 ${label}`}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      />
    </label>
  )
}

function WatchRow({ item, onOpen, onPatch, onRemove, onOrder }) {
  const noQuote = item.price == null
  return (
    <div className="mon-row" role="row">
      <div className="mon-cell mon-name" role="cell">
        <button type="button" className="mon-name-btn" onClick={() => onOpen(item)}>
          <span className="mon-name-text">{item.name}</span>
          <span className="mon-code">{item.code}</span>
        </button>
        {item.code !== '0167A0' && (
          <button type="button" className="btn btn-secondary btn-sm mon-order" onClick={() => onOrder(item)}>
            매매 탭에서 주문
          </button>
        )}
      </div>
      <div className="mon-cell mon-price" role="cell" data-label="현재가">
        {noQuote ? <span className="mon-na">-</span> : priceFmt.format(item.price)}
      </div>
      <div className="mon-cell" role="cell" data-label="등락률">
        <Delta value={item.flu_rt} />
      </div>
      <div className="mon-cell" role="cell" data-label="5분">
        <Delta value={item.change_5m_pct} />
      </div>
      <div className="mon-cell" role="cell" data-label="거래대금">
        {eokLabel(item.trde_prica)}
      </div>
      <div className="mon-cell" role="cell" data-label="체결강도">
        {item.cntr_str == null ? <span className="mon-na">-</span> : `${item.cntr_str.toFixed(1)}%`}
      </div>
      <div className="mon-cell mon-bar" role="cell" data-label="1분봉">
        {item.bars_1m ? (
          <>
            <span>{item.bars_1m.bar_time}</span>
            <span className="mon-bar-ratio">
              {item.bars_1m.vol_ratio == null ? '-' : `거래량 ${item.bars_1m.vol_ratio.toFixed(1)}배`}
            </span>
          </>
        ) : (
          <span className="mon-na">-</span>
        )}
      </div>
      <div className="mon-cell mon-targets" role="cell">
        <TargetInput label="위" value={item.target_up} onSave={(v) => onPatch(item.code, { target_up: v })} />
        <TargetInput label="아래" value={item.target_down} onSave={(v) => onPatch(item.code, { target_down: v })} />
      </div>
      <div className="mon-cell mon-del" role="cell">
        <button
          type="button"
          className="btn btn-ghost btn-danger btn-sm"
          onClick={() => onRemove(item)}
          aria-label={`${item.name} 삭제`}
        >
          삭제
        </button>
      </div>
    </div>
  )
}

function HoldingsSection({ q }) {
  const items = q.data?.items || []
  const at = kstTime(q.data?.fetched_at)
  return (
    <>
      <div className="mon-inbox-head">
        <h2 className="mt-title">
          보유 종목 <span className="narr-meta">{q.data ? items.length : ''}</span>
        </h2>
        {q.data && at && (
          <span className={`mon-hold-at ${q.data.stale ? 'stale' : ''}`}>
            {q.data.stale ? `조회 지연 · ${at} 기준` : `${q.data.poll_sec}초마다 조회 · ${at} 기준`}
          </span>
        )}
      </div>
      {q.isPending ? (
        <div className="mt-skel mon-skel-hold" role="status" aria-busy="true" aria-label="불러오는 중" />
      ) : q.isError ? (
        <div className="mon-error" role="alert">
          보유 종목을 불러오지 못했습니다
          <button type="button" className="btn btn-sm" onClick={() => q.refetch()}>다시 시도</button>
        </div>
      ) : items.length === 0 ? (
        <div className="mon-empty">
          {at ? '보유 종목 없음' : '보유 종목 없음 — 장중(09:00~15:30)에 계좌를 조회하면 표시됩니다'}
        </div>
      ) : (
        <div className="mon-list" role="table" aria-label="보유 종목">
          <div className="mon-row mon-hold-row mon-row-head" role="row">
            <div className="mon-cell" role="columnheader">종목</div>
            <div className="mon-cell" role="columnheader">수량</div>
            <div className="mon-cell" role="columnheader">평균단가</div>
            <div className="mon-cell" role="columnheader">현재가</div>
            <div className="mon-cell" role="columnheader">수익률</div>
          </div>
          {items.map((h) => (
            <div className="mon-row mon-hold-row" role="row" key={h.code}>
              <div className="mon-cell mon-name" role="cell">
                <span className="mon-name-text">{h.name || h.code}</span>
                <span className="mon-code">{h.code}</span>
              </div>
              <div className="mon-cell" role="cell" data-label="수량">{priceFmt.format(h.qty)}주</div>
              <div className="mon-cell" role="cell" data-label="평균단가">
                {h.avg_price == null ? <span className="mon-na">-</span> : priceFmt.format(h.avg_price)}
              </div>
              <div className="mon-cell" role="cell" data-label="현재가">
                {h.cur_price == null ? <span className="mon-na">-</span> : priceFmt.format(h.cur_price)}
              </div>
              <div className="mon-cell mon-hold-pnl" role="cell" data-label="수익률">
                <Delta value={h.pnl_pct} />
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  )
}

function KindChip({ kind }) {
  const k = KIND[kind] || { label: kind }
  return (
    <span className="mon-chip">
      {k.dir && (
        <span className={`mon-chip-dir ${k.dir}`} aria-hidden="true">
          {k.dir === 'up' ? '▲' : '▼'}
        </span>
      )}
      {k.label}
    </span>
  )
}

function notifySupported() {
  return typeof window !== 'undefined' && 'Notification' in window
}

export default function MonitorPage({ onNavigate }) {
  // 주문은 매매 탭에서만 한다 — 종목 코드만 남기고 탭을 바꾼다(매매 탭이 한 번 읽고 지운다).
  const onOrder = (item) => {
    try {
      window.localStorage.setItem(PRESELECT_KEY, item.code)
    } catch {
      /* 저장 불가 환경은 종목 선택 없이 이동 */
    }
    onNavigate?.('auto-trade')
  }
  const qc = useQueryClient()
  const watchQ = useMonitorWatchlist()
  const alertsQ = useMonitorAlerts()
  const holdQ = useMonitorHoldings()
  const [error, setError] = useState('')
  const [stockModal, setStockModal] = useState(null)
  const [notifyOn, setNotifyOn] = useState(
    () => notifySupported() && Notification.permission === 'granted' && localStorage.getItem(NOTIFY_KEY) === '1',
  )
  const [notifyMsg, setNotifyMsg] = useState('')
  const lastSeen = useRef(null) // 페이지를 연 시점의 마지막 알림 id — 그 이전 알림은 브라우저 알림을 보내지 않는다

  const watch = watchQ.data
  const alerts = alertsQ.data?.items || []
  const unread = alertsQ.data?.unread_count || 0

  // 새 알림 -> 브라우저 알림. 첫 로드분은 기준점으로만 쓴다.
  useEffect(() => {
    if (!alertsQ.data) return
    const items = alertsQ.data.items
    const maxId = items.reduce((m, a) => Math.max(m, a.id), 0)
    if (lastSeen.current === null) {
      lastSeen.current = maxId
      return
    }
    const fresh = items.filter((a) => a.id > lastSeen.current).sort((a, b) => a.id - b.id)
    lastSeen.current = Math.max(lastSeen.current, maxId)
    if (!fresh.length || !notifyOn || !notifySupported() || Notification.permission !== 'granted') return
    fresh.slice(-3).forEach((a) => new Notification(`${a.name} · ${(KIND[a.kind] || {}).label || a.kind}`, { body: a.message }))
  }, [alertsQ.data, notifyOn])

  async function toggleNotify() {
    setNotifyMsg('')
    if (notifyOn) {
      localStorage.setItem(NOTIFY_KEY, '0')
      setNotifyOn(false)
      return
    }
    const perm = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission()
    if (perm === 'granted') {
      localStorage.setItem(NOTIFY_KEY, '1')
      setNotifyOn(true)
    } else {
      setNotifyMsg('브라우저에서 알림이 차단되어 있습니다. 주소창의 사이트 설정에서 허용해 주세요.')
    }
  }

  async function run(fn) {
    setError('')
    try {
      await fn()
    } catch (e) {
      setError(e.message || '요청에 실패했습니다')
    }
    qc.invalidateQueries({ queryKey: ['monitor'] })
  }

  const onAdd = (stock) => run(() => addMonitorWatch(stock.code))
  const onPatch = (code, body) => run(() => patchMonitorWatch(code, body))
  const onRemove = (item) => run(() => deleteMonitorWatch(item.code))
  const onReadAll = () => run(() => markMonitorAlertsRead({ all: true }))

  const count = watch?.count ?? 0
  const max = watch?.max ?? 20
  const hasQuote = (watch?.items || []).some((i) => i.price != null)
  const at = kstTime(watch?.fetched_at)
  let status = '불러오는 중…'
  if (watch) {
    if (watch.market_open && !watch.items.some((i) => i.stale) ) status = `${watch.interval_sec}초마다 갱신 · ${at} 기준`
    else if (watch.market_open) status = at ? `시세 갱신 지연 · ${at} 기준` : '첫 시세를 기다리는 중입니다'
    else status = hasQuote && at ? `장 마감 — 마지막 시세 · ${at} 기준` : '장 마감 — 장중(09:00~15:30)에 시세가 표시됩니다'
  }

  return (
    <div className="mon-page m-font">
      <div className="mon-head">
        <h2 className="mt-title">
          관심 종목 <span className="narr-meta">{watch ? `${count}/${max}` : ''}</span>
        </h2>
        <div className="mon-tools">
          <div className="mon-search">
            <StockSearch onSelect={onAdd} />
          </div>
          <button
            type="button"
            className={`toggle-chip mon-notify ${notifyOn ? 'active' : ''}`}
            onClick={toggleNotify}
            disabled={!notifySupported()}
            aria-pressed={notifyOn}
            title={notifySupported() ? undefined : '이 브라우저는 알림을 지원하지 않습니다'}
          >
            브라우저 알림 {notifyOn ? '켜짐' : '꺼짐'}
          </button>
        </div>
      </div>
      <p className="mon-status" aria-live="polite">{status}</p>
      {notifyMsg && <p className="mon-warn">{notifyMsg}</p>}
      {(error || watchQ.isError) && (
        <div className="mon-error" role="alert">
          {error || '관심 종목을 불러오지 못했습니다'}
          {watchQ.isError && (
            <button type="button" className="btn btn-sm" onClick={() => watchQ.refetch()}>다시 시도</button>
          )}
        </div>
      )}

      {watchQ.isPending ? (
        <div className="mt-skel mon-skel-list" role="status" aria-busy="true" aria-label="불러오는 중" />
      ) : count === 0 ? (
        <div className="mon-empty">관심 종목을 추가하세요. 위 검색창에서 종목명이나 코드로 찾을 수 있습니다.</div>
      ) : (
        <div className="mon-list" role="table" aria-label="관심 종목">
          <div className="mon-row mon-row-head" role="row">
            <div className="mon-cell" role="columnheader">종목</div>
            <div className="mon-cell" role="columnheader">현재가</div>
            <div className="mon-cell" role="columnheader">등락률</div>
            <div className="mon-cell" role="columnheader">5분</div>
            <div className="mon-cell" role="columnheader">거래대금</div>
            <div className="mon-cell" role="columnheader">체결강도</div>
            <div className="mon-cell" role="columnheader">1분봉</div>
            <div className="mon-cell" role="columnheader">목표가</div>
            <div className="mon-cell" role="columnheader" />
          </div>
          {watch.items.map((it) => (
            <WatchRow key={it.code} item={it} onOpen={setStockModal} onPatch={onPatch} onRemove={onRemove} onOrder={onOrder} />
          ))}
        </div>
      )}

      <HoldingsSection q={holdQ} />

      <div className="mon-inbox-head">
        <h2 className="mt-title">
          알림함 {unread > 0 && <span className="narr-meta">읽지 않음 {unread}</span>}
        </h2>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onReadAll} disabled={unread === 0}>
          모두 읽음
        </button>
      </div>
      {alertsQ.isPending ? (
        <div className="mt-skel mon-skel-inbox" role="status" aria-busy="true" aria-label="불러오는 중" />
      ) : alerts.length === 0 ? (
        <div className="mon-empty">아직 알림이 없습니다. 장중에 조건이 맞으면 여기에 쌓입니다.</div>
      ) : (
        <ul className="mon-inbox">
          {alerts.map((a) => (
            <li key={a.id} className={`mon-alert ${a.read ? '' : 'unread'}`}>
              <span className={`mon-dot ${a.read ? 'read' : ''}`} aria-label={a.read ? '읽음' : '읽지 않음'} role="img" />
              <div className="mon-alert-body">
                <div className="mon-alert-top">
                  <KindChip kind={a.kind} />
                  <span className="mon-alert-time">{alertTime(a.ts)}</span>
                </div>
                <div className="mon-alert-msg">{a.message}</div>
              </div>
            </li>
          ))}
        </ul>
      )}

      <p className="mon-foot">
        알림 규칙: 목표가 교차(위·아래) · 전일 대비 ±3%, ±5%는 종목마다 하루 한 번씩 · 최근 5분 ±1.5% · 상·하한가 근접
        (상한가의 97%, 하한가의 103%) · 52주 신고가·신저가(일봉이 120거래일 이상 쌓인 종목만) · 1분봉 거래량 급증(직전 20봉 대비 z 3 이상이면서 봉 거래대금 5억 이상·오늘 1분봉 중앙값의 3배 이상) · 5/20 골든·데드크로스는 3봉 안에 거래량 1.5배·거래대금 5억·20분선 대비 0.2% 이격이 확인될 때만(완성된 1분봉 21개부터, 장 시작 약 20분 뒤부터) · 보유 종목
        수익률 +3%, +5%, +10% 또는 −3%, −5%를 넘을 때(종목·단계마다 하루 한 번, 관심 종목이 아니어도 알림). 같은
        종류의 알림은 10분 안에 반복하지 않습니다. 1분봉은 종목당 약 1분마다 확인합니다. 텔레그램은 서버에 봇 설정이 있을 때만 전송됩니다. 참고용이며 매매 신호가 아닙니다.
      </p>

      <Modal
        open={Boolean(stockModal)}
        onClose={() => setStockModal(null)}
        title={stockModal ? `${stockModal.name || stockModal.code} · 종목 상세` : undefined}
      >
        {stockModal && <StockDetailModal code={stockModal.code} initial={stockModal} />}
      </Modal>
    </div>
  )
}
