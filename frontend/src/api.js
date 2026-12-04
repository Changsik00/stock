import { shouldUseValueRankLive } from './liveFallback'

async function getJson(url) {
  const res = await fetch(url)
  const body = await res.json()
  if (!res.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    throw new Error(detail || `요청 실패 (${res.status})`)
  }
  return body
}

// getJson과 대칭되는 POST/DELETE 헬퍼(PLAN.md §5.51에서 처음 필요해진 패턴 — 이
// 프로젝트 대부분의 엔드포인트는 조회 전용이라 지금까지 getJson만으로 충분했다).
// POST는 응답 바디가 있는 라우터(생성/청산 기록)에, DELETE는 204(바디 없음)에 맞춰
// 응답이 비어 있으면 파싱하지 않는다.
// 오류 응답 -> Error. detail이 {message, errors?, warnings?, needs_acknowledge?}이면(Phase 5.118 청산 조건 검증)
// message를 본문으로 쓰고 목록은 속성으로 붙인다.
function apiError(status, parsed) {
  const d = parsed?.detail
  const err = new Error(
    (typeof d === 'string' ? d : d?.message) || (d ? JSON.stringify(d) : `요청 실패 (${status})`),
  )
  err.status = status
  if (d && typeof d === 'object') {
    err.errors = d.errors || null
    err.warnings = d.warnings || null
    err.infos = d.infos || null
    err.needsAcknowledge = !!d.needs_acknowledge
  }
  return err
}

async function postJson(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) {
    throw apiError(res.status, parsed)
  }
  return parsed
}

// GitHub Pages 정적 배포 모드 — VITE_STATIC_DATA=1로 빌드하면 /api/* 대신
// public/data/*.json 스냅샷을 fetch해서 클라이언트에서 슬라이싱한다. 스냅샷은
// 항상 최대 1095일 창을 담고 있으므로 (수집 스크립트, PLAN.md 참고) 요청받은
// days만큼 잘라내면 라이브 API와 동일한 응답 모양이 된다.
export const STATIC_DATA = import.meta.env.VITE_STATIC_DATA === '1'

// URL별로 파싱된 JSON을 캐싱해 탭/기간 전환마다 같은 스냅샷 파일을 다시 받지 않는다.
const staticJsonCache = new Map()

function fetchStaticJson(path) {
  const url = import.meta.env.BASE_URL + path
  if (!staticJsonCache.has(url)) {
    staticJsonCache.set(
      url,
      fetch(url).then((res) => {
        if (!res.ok) throw new Error(`정적 데이터 로드 실패 (${res.status}): ${url}`)
        return res.json()
      })
    )
  }
  return staticJsonCache.get(url)
}

// 오늘(실제 로컬 날짜) 기준 "days일 전" ISO 날짜 문자열 — 라이브 라우터의
// `dt.date.today() - dt.timedelta(days=days)` 계산과 동일한 의미다.
function isoCutoffDate(days) {
  const cutoff = new Date()
  cutoff.setDate(cutoff.getDate() - days)
  const y = cutoff.getFullYear()
  const m = String(cutoff.getMonth() + 1).padStart(2, '0')
  const d = String(cutoff.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function filterFlowsSince(flows, days) {
  const cutoff = isoCutoffDate(days)
  const filtered = {}
  for (const [investor, entries] of Object.entries(flows || {})) {
    filtered[investor] = entries.filter((e) => e.date >= cutoff)
  }
  return filtered
}

// 레거시 — /api/series (가격만, PLAN.md 마이그레이션 전 형태). App.jsx는 더 이상
// 이 함수를 쓰지 않지만 기존 참조가 남아 있을 수 있어 유지한다.
export async function fetchSeries(market, days) {
  const body = await getJson(`/api/series?market=${market}&days=${days}`)
  return body.series
}

// GET /api/markets/{market}/series?days=N[&include_volume_profile=true]
// [&include_flow_profile=true] -> { market, days, prices, flows, volume_profile?,
// flow_profile? }. includeVolumeProfile(PLAN.md §5.34)/includeFlowProfile
// (PLAN.md §5.41, market=futures 전용 — 다른 market에 줘도 백엔드가 무시)은
// 정적 스냅샷(STATIC_DATA)에는 애초에 없는 필드라 그 경로에서는 그냥 무시된다
// (호출부가 body.volume_profile/body.flow_profile이 undefined여도 안전하게
// 다뤄야 함).
export async function fetchMarketSeries(market, days, includeVolumeProfile = false, includeFlowProfile = false) {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson(`data/markets-${market}.json`)
    return {
      market,
      days,
      prices: snapshot.prices.slice(-days),
      flows: filterFlowsSince(snapshot.flows, days),
    }
  }
  const params = new URLSearchParams({ days: String(days) })
  if (includeVolumeProfile) params.set('include_volume_profile', 'true')
  if (includeFlowProfile) params.set('include_flow_profile', 'true')
  return getJson(`/api/markets/${market}/series?${params.toString()}`)
}

// GET /api/markets/flow-rank?investor=foreign&side=buy&days=N ->
// { investor, side, days, dates: [{date, rows}] } (PLAN.md §4.5/§6 3.5-2b) — dates는
// 최근 날짜가 먼저 온다. flow_rank는 소스 제약상(백엔드 collectors/flow_rank.py 참고)
// 배치를 반복 실행한 날짜만 누적되므로, days는 "정확히 N개 날짜"가 아니라 "N일 이내에
// 존재하는 날짜만" 필터한다 — 정적 스냅샷도 동일하게 cutoff 필터를 적용해 라이브
// API와 동작을 맞춘다. side=buy가 기본값(하위호환) — 정적 스냅샷 파일명은 buy일 때
// 접미사 없이 기존 이름을 그대로 쓴다(export_static.py와 짝).
export async function fetchFlowRank(investor, side = 'buy', days = 7) {
  if (STATIC_DATA) {
    const suffix = side === 'buy' ? '' : `-${side}`
    const snapshot = await fetchStaticJson(`data/flow-rank-${investor}${suffix}.json`)
    const cutoff = isoCutoffDate(days)
    return {
      investor,
      side,
      days,
      dates: (snapshot.dates || []).filter((d) => d.date >= cutoff),
    }
  }
  return getJson(`/api/markets/flow-rank?investor=${investor}&side=${side}&days=${days}`)
}

// GET /api/markets/flow-path?days=N&limit=M&direction=in|out -> { date, days,
// direction, rows: [{code, name, direct_net, via_etf_net, top_etfs}] } (PLAN.md
// §4.5/§6 3.5-3, direction 확장은 §4.6 3.6-4) — ETF look-through 상위: 백엔드가 days
// 창 안의 가장 최근 flow_path.date 하나만 골라 반환한다(flow-rank처럼 날짜별로 묶지
// 않음 — 화면도 항상 최신 1개 날짜만 보여줌). direction="in"(기본값)은 via_etf_net
// 내림차순 유입 상위, "out"은 via_etf_net<0인 유출 상위(오름차순, 가장 큰 유출이
// 1등).
export async function fetchFlowPath(days = 7, limit = 30, direction = 'in') {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson(direction === 'out' ? 'data/flow-path-out.json' : 'data/flow-path.json')
    return snapshot
  }
  return getJson(`/api/markets/flow-path?days=${days}&limit=${limit}&direction=${direction}`)
}

// GET /api/markets/etf-weight-changes?code=&active_only=&event=&limit= -> { prev_date,
// curr_date, changes: [{code, name, etf_code, etf_name, is_active, event, prev_weight,
// curr_weight, delta}] } (PLAN.md §5.25, ETF 비중 변화 감지) — etf_holdings에 실제로
// 존재하는 가장 최근 2개 스냅샷 날짜를 비교한 (ETF, 종목) 쌍별 비중 변화. **etf_holdings는
// 각 ETF의 top10 구성만 스냅샷하므로 신규편입/편출이 top10 안팎 이동일 수 있다** — 매수/
// 매도가 확정된 것이 아니다(백엔드 routers/flow_rank.py 해당 엔드포인트 독스트링 참고).
// code를 넘기면 그 종목을 담은 ETF들의 변화만(종목 상세 모달), 생략하면 시장 전체
// 스크리닝(대시보드 카드)이다. 정적 배포(VITE_STATIC_DATA) 스냅샷에는 아직 포함하지
// 않았다 — attention/regime/scalp-candidates와 동일하게 로컬 전용 기능으로 두고, 정적
// 배포에서는 이 호출이 실패하면 호출부가 조용히 빈 상태로 처리한다.
export async function fetchEtfWeightChanges({ code, activeOnly, event, limit } = {}) {
  const params = new URLSearchParams()
  if (code) params.set('code', code)
  if (activeOnly) params.set('active_only', 'true')
  if (event) params.set('event', event)
  if (limit) params.set('limit', String(limit))
  const qs = params.toString()
  return getJson(`/api/markets/etf-weight-changes${qs ? `?${qs}` : ''}`)
}

// GET /api/markets/sentiment -> { score, approx, components: { breadth, flow, etf } }
// (PLAN.md §4.6 3.6-4) — 시장 종합 매수세/매도세 게이지(-100~+100). 요소별 score/
// weight/date와 원재료(adv/dec/flat, buy_sum/sell_sum, net_inflow_sum/aum_sum)를
// components에 그대로 담아 내려준다(백엔드 routers/flow_rank.py market_sentiment 참고).
export async function fetchSentiment() {
  if (STATIC_DATA) {
    return fetchStaticJson('data/sentiment.json')
  }
  return getJson('/api/markets/sentiment')
}

// GET /api/markets/value-rank?market=all&days=N -> { market, date, days, rows: [{rank,
// market, code, name, value, change_rate, is_etf, turnover}] } (PLAN.md §4.6 3.6-1) —
// 백엔드가 days 창 안의 가장 최근 날짜 하나만 골라 반환한다. 정적 스냅샷은
// market=all 파일 하나만 덤프하므로(export_static.py), kospi/kosdaq 필터는
// 클라이언트에서 rows를 걸러내고 rank를 1..N으로 다시 매긴다(라이브 라우터가
// 시장별 원본 rank를 쓰는 것과 순위 번호가 다를 수 있으나, all에서 거래대금
// 내림차순으로 이미 정렬돼 있어 표시 순서는 동일하다).
export async function fetchValueRank(market = 'all', days = 7) {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson('data/value-rank.json')
    if (market === 'all') return snapshot
    const rows = (snapshot.rows || [])
      .filter((r) => r.market === market)
      .map((r, i) => ({ ...r, rank: i + 1 }))
    return { ...snapshot, market, rows }
  }
  return getJson(`/api/markets/value-rank?market=${market}&days=${days}`)
}

// GET /api/markets/{market}/breadth?days=N -> { market, days, series: [{date, adv, dec,
// flat, limit_up, limit_down}] } (PLAN.md §3.5/§4.6 3.6-2) — 일별 확정치 시계열.
export async function fetchBreadth(market, days = 30) {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson(`data/breadth-${market}.json`)
    const cutoff = isoCutoffDate(days)
    return {
      market,
      days,
      series: (snapshot.series || []).filter((e) => e.date >= cutoff),
    }
  }
  return getJson(`/api/markets/${market}/breadth?days=${days}`)
}

// GET /api/markets/{market}/short-selling?days=N -> { market, days, series: [{date,
// short_volume, short_value, total_volume, total_value, volume_ratio, value_ratio}] }
// (PLAN.md §5.32) — 일별 확정치 시계열, KOFIA 대차잔고(macro_series.lending_balance,
// fetchMacroSeries)와는 별개 지표(KRX 정보데이터시스템 실측 공매도 거래량/거래대금/비중).
// 정적 스냅샷 파이프라인엔 아직 없는 신규 데이터라 fetchEtfWeightChanges와 동일한 관례로
// STATIC_DATA 대상에서 제외한다 — 정적 배포에서는 이 호출이 실패하면 호출부가 조용히
// 빈 상태로 처리한다.
export async function fetchShortSellingMarket(market, days = 90) {
  return getJson(`/api/markets/${market}/short-selling?days=${days}`)
}

// GET /api/markets/{market}/sector-rotation -> { market, date, baseline_days_requested,
// baseline_days_used, sector_count, gainers: [...], losers: [...], aggregate: {...} }
// | { market, date: null, reason, gainers: [], losers: [], aggregate: null } (표본 부족).
// (PLAN.md §5.33-3) — 업종별 자금 유입/유출 관찰 랭킹, "로테이션 있다/없다" 판정 없음
// (app/quant/sector_rotation.py 모듈 docstring 참고). fetchShortSellingMarket과 동일한
// 관례로 정적 스냅샷 파이프라인 대상에서 제외한다(신규 데이터, STATIC_DATA에서는 호출부가
// 실패를 조용히 빈 상태로 처리).
export async function fetchSectorRotation(market) {
  return getJson(`/api/markets/${market}/sector-rotation`)
}

// GET /api/markets/breadth/live -> { kospi: {...}|null, kosdaq: {...}|null, cached_at }
// — 장중 온디맨드(60초 서버 캐시). 정적 모드에서는 라이브 소스를 호출할 수 없으므로
// 일별 스냅샷(breadth-{market}.json)의 최신 행으로 대체한다 — 호출부(MarketPage)는
// live 응답이 아닌 것을 `live: false`로 구분해 "장중 잠정치" 라벨을 뗀다.
export async function fetchBreadthLive() {
  if (STATIC_DATA) {
    const [kospi, kosdaq] = await Promise.all([
      fetchStaticJson('data/breadth-kospi.json').catch(() => null),
      fetchStaticJson('data/breadth-kosdaq.json').catch(() => null),
    ])
    const latest = (snap) => {
      const series = snap?.series
      return series && series.length > 0 ? series[series.length - 1] : null
    }
    return { kospi: latest(kospi), kosdaq: latest(kosdaq), cached_at: null, live: false }
  }
  const body = await getJson('/api/markets/breadth/live')
  return { ...body, live: true }
}

// GET /api/markets/flow/live -> { kospi: {date, investors, provisional, source}|null,
// kosdaq: {...}|null, market_closed, cached_at } (PLAN.md §6 3.7-3) — 장중 온디맨드
// 투자자별 순매수(60초 서버 캐시). 정적 배포(VITE_STATIC_DATA)에는 로컬 전용 기능이라
// 대상이 아니다(PLAN.md 3.7-3 "실시간은 로컬 전용 — github.io는 일별 스냅샷 유지") —
// 호출부(DashboardPage)가 STATIC_DATA일 때 이 함수를 아예 호출하지 않는다(breadth/live
// 처럼 스냅샷 폴백을 만들지 않음 — 애초에 "잠정치"라는 개념 자체가 정적 스냅샷에는
// 없기 때문).
export async function fetchFlowLive() {
  return getJson('/api/markets/flow/live')
}

// GET /api/markets/attention -> { rows: [{rank, code, name, change_rate, is_etf,
// market}], qry_tp, queried_at } — 실시간 관심 종목 TOP20(키움 ka00198, 60초 서버
// 캐시). fetchFlowLive와 마찬가지로 로컬 전용 기능이라 정적 배포(VITE_STATIC_DATA)에는
// 대상이 아니다 — "실시간 조회수 순위"라는 개념 자체가 스냅샷으로 남길 수 없는
// 값이라 스냅샷 폴백을 만들지 않는다(호출부 DashboardPage가 STATIC_DATA일 때 이
// 함수를 아예 호출하지 않는다).
export async function fetchAttention() {
  return getJson('/api/markets/attention')
}

// GET /api/markets/regime -> { regime, reason, reliable_signal, market_closed,
// kospi: {외국인, 기관계, baseline}, kosdaq: {...}, cached_at } — "지금 어느
// 시장이 유리한지" 검증 기반 판정(PLAN.md §5.15, 60초 서버 캐시). flowLive·
// attentionTop과 동일하게 로컬 전용 기능이라 정적 배포(VITE_STATIC_DATA) 대상이
// 아니다 — 이 값은 오늘의 실시간 스트릭 반영이 핵심이라 스냅샷으로 남길 수 없다.
export async function fetchRegime() {
  return getJson('/api/markets/regime')
}

// GET /api/markets/flow/consistency — 장중 외인 매도 일관성(PLAN.md Phase 5.113, 표시 전용).
// 로컬 전용 라이브 지표라 정적 배포(STATIC_DATA)에서는 호출하지 않고 null을 돌려준다.
export async function fetchFlowConsistency() {
  if (STATIC_DATA) return null
  return getJson('/api/markets/flow/consistency')
}

// GET /api/markets/nq-comovement — 코스피·NQ 선물 장중 동조도(PLAN.md Phase 5.116, 표시 전용).
// 로컬 전용 라이브 지표라 정적 배포(STATIC_DATA)에서는 호출하지 않고 null을 돌려준다.
export async function fetchNqComovement() {
  if (STATIC_DATA) return null
  return getJson('/api/markets/nq-comovement')
}

// GET /api/markets/flow-anomaly — 이상 거래 후보(PLAN.md Phase 5.117, 표시 전용, 60초 서버 캐시).
// 로컬 전용 라이브 지표라 정적 배포(STATIC_DATA)에서는 호출하지 않고 null을 돌려준다.
export async function fetchFlowAnomaly() {
  if (STATIC_DATA) return null
  return getJson('/api/markets/flow-anomaly')
}

// GET /api/markets/auction-anomaly — 동시호가 이상징후 모니터(PLAN.md Phase 5.135, 표시 전용, 60초 서버 캐시).
// 로컬 전용이라 정적 배포(STATIC_DATA)에서는 호출하지 않고 null을 돌려준다.
export async function fetchAuctionAnomaly(days = 60) {
  if (STATIC_DATA) return null
  return getJson(`/api/markets/auction-anomaly?days=${days}`)
}

// GET /api/markets/foreign-momentum — 외국인 지금 흐름(PLAN.md Phase 5.137, 표시 전용, 30초 서버 캐시).
// 로컬 전용 라이브 지표라 정적 배포(STATIC_DATA)에서는 호출하지 않고 null을 돌려준다.
export async function fetchForeignMomentum() {
  if (STATIC_DATA) return null
  return getJson('/api/markets/foreign-momentum')
}

// GET /api/markets/vol-regime — 오늘 변동성 레짐(PLAN.md §5.95, 표시 전용, 60초 서버 캐시).
// regime과 같은 이유로 로컬 전용(정적 배포 대상 아님).
export async function fetchVolRegime() {
  return getJson('/api/markets/vol-regime')
}

// GET /api/markets/premarket-outlook — 프리마켓 예상 시작점(PLAN.md §5.107, 표시 전용, 로컬 전용).
export async function fetchPremarketOutlook() {
  return getJson('/api/markets/premarket-outlook')
}

// GET /api/markets/scorecard — 지표 성적표(신호별 적중률·기준선 대비 차이, 로컬 전용·표시 전용).
export async function fetchScorecard() {
  return getJson('/api/markets/scorecard')
}

// GET /api/groups?type=upjong|theme -> [{name, change_rate, value, market_sum}] —
// 해당 group_type의 최신 날짜 스냅샷 (PLAN.md §4.6 3.6-3 트리맵).
export async function fetchGroups(type = 'upjong') {
  if (STATIC_DATA) {
    return fetchStaticJson(`data/groups-${type}.json`)
  }
  return getJson(`/api/groups?type=${type}`)
}

// GET /api/stocks/search?q=...&limit=15 -> [{code, name, market, is_etf}] — 온디맨드
// API라 정적 스냅샷 대상이 아니다(PLAN.md §6 3.7-2: "온디맨드 API라 스냅샷 대상
// 아님") — STATIC_DATA 분기가 없다. 정적 배포 모드에서는 호출부(StockSearch)가 이
// 함수를 아예 호출하지 않고 검색창을 비활성화된 채로 둔다.
export async function fetchStockSearch(q, limit = 15) {
  return getJson(`/api/stocks/search?q=${encodeURIComponent(q)}&limit=${limit}`)
}

// GET /api/stocks/{code}/series?days=N[&include_volume_profile=true][&include_flow_percentile=true]
// -> {code, name, market, is_etf, days, prices, flows, meta, volume_profile?, flow_percentile?} —
// 마찬가지로 온디맨드 전용(정적 스냅샷 없음).
// hints({name, market, is_etf})는 PLAN.md §5.28 — stocks 마스터 EOD 배치가
// 아직 못 따라잡은 신규/이형 코드(실사례: "에이치엘지노믹스" 0156T0)로 종목상세를
// 열면 백엔드가 stock_ohlcv/stock_flow INSERT 전에 FK를 만족시킬 stub을 만드는데,
// 그 stub의 name/market/is_etf를 대충 넣지 않고 호출부(StockDetailModal)가 이미
// 알고 있는 initial 값으로 정확히 채우기 위한 선택적 힌트다 — 값이 없으면
// 아예 쿼리파라미터를 안 보내 백엔드의 기본 fallback을 그대로 쓴다.
// includeVolumeProfile(PLAN.md §5.34)/includeFlowPercentile(PLAN.md §5.38)은
// 둘 다 옵트인 — 백엔드가 기본값 false로 두어 이 계산을 매번 하지 않는 정책
// (routers/stocks.py::stock_series docstring 참고)과 대칭을 맞춘다.
export async function fetchStockSeries(
  code,
  days = 180,
  hints = {},
  includeVolumeProfile = false,
  includeFlowPercentile = false
) {
  const params = new URLSearchParams({ days: String(days) })
  if (hints.name) params.set('name', hints.name)
  if (hints.market) params.set('market', hints.market)
  if (hints.is_etf !== undefined && hints.is_etf !== null) {
    params.set('is_etf', hints.is_etf ? 'true' : 'false')
  }
  if (includeVolumeProfile) params.set('include_volume_profile', 'true')
  if (includeFlowPercentile) params.set('include_flow_percentile', 'true')
  return getJson(`/api/stocks/${code}/series?${params.toString()}`)
}

// GET /api/markets/value-rank/live -> { date, rows, market_closed, cached_at } (PLAN.md
// §4.7 3단 갱신 주기, 2026-07-20 장중 실측으로 5~10분(7분) 서버 캐시 편입) — 코스피+
// 코스닥 전 종목을 온디맨드 재조회해 거래대금 내림차순으로 재정렬한 라이브 스냅샷.
// rows 스키마는 fetchValueRank(market='all')와 동일하다. 로컬 전용 기능이라
// fetchFlowLive/fetchAttention과 마찬가지로 정적 배포(STATIC_DATA) 대상이 아니다 —
// 호출부(DashboardPage)가 STATIC_DATA일 때 이 함수를 호출하지 않는다.
export async function fetchValueRankLive() {
  return getJson('/api/markets/value-rank/live')
}

// 거래대금 상위 표(시장 페이지·대시보드 "전체 보기" 모달) 공용 조회 (PLAN.md Phase 5.110).
// 장중이면 라이브(value-rank/live, 코스피+코스닥 각 100종목)를 쓰고, 장 마감·라이브
// 실패·빈 응답이면 일별 스냅샷(fetchValueRank)으로 폴백한다. 라이브는 market 파라미터가
// 없어 kospi/kosdaq 필터는 여기서 rows를 걸러 rank를 1..N으로 다시 매긴다(정적
// 스냅샷 경로와 같은 방식). 반환값에 live(bool)·cached_at을 덧붙여 표가 "장중 잠정"
// 여부와 갱신 시각을 표시할 수 있게 한다.
export async function fetchValueRankAuto(market = 'all', days = 7) {
  let live = null
  if (!STATIC_DATA) {
    try {
      live = await fetchValueRankLive()
    } catch {
      // 라이브 실패는 조용히 넘기고 아래 스냅샷으로 폴백한다.
    }
  }
  const pickLiveRows = (rows) =>
    market === 'all' ? rows : rows.filter((r) => r.market === market).map((r, i) => ({ ...r, rank: i + 1 }))
  if (live && live.market_closed === false && live.rows && live.rows.length > 0) {
    return { market, date: live.date, rows: pickLiveRows(live.rows), live: true, cached_at: live.cached_at }
  }
  const snapshot = await fetchValueRank(market, days)
  // 마감 후: 스냅샷이 라이브 날짜보다 낡았으면(배치 지연/실패) 라이브 rows를 쓴다(잠정 아님 -> live:false).
  if (shouldUseValueRankLive(live, snapshot?.date)) {
    return { market, date: live.date, rows: pickLiveRows(live.rows), live: false, cached_at: live.cached_at }
  }
  return { ...snapshot, live: false }
}

// GET /api/groups/top-stocks?type=upjong|theme&name=...&limit=10 -> { type, name,
// rows: [{code, name, change_rate, value}], cached_at } (PLAN.md §5.12 "업종·테마
// 트리맵 클릭 → 대장 종목 TOP10") — 트리맵 박스를 클릭했을 때 그 그룹 구성 종목 중
// 거래대금 상위를 보여주는 참고용 탐색 기능이다(순위 나열, 매매 추천 아님). 장
// 마감 여부와 무관하게 캐시를 재사용해도 되는 로컬 전용 기능, STATIC_DATA 대상
// 아님(fetchGroupsLive와 동일한 관례).
export async function fetchGroupTopStocks(type, name, limit = 10) {
  return getJson(`/api/groups/top-stocks?type=${type}&name=${encodeURIComponent(name)}&limit=${limit}`)
}

// GET /api/groups/live?type=upjong|theme -> { type, rows: [{name, change_rate,
// value: null, market_sum: null}], market_closed, cached_at } (PLAN.md §4.7) — 목록
// 페이지만 재조회해 등락률만 장중 갱신한다(거래대금 합산은 그룹당 상세 페이지 345회
// 호출이 필요해 5~10분 주기에 맞지 않아 EOD 전용으로 유지 — 백엔드 routers/groups.py
// 모듈 docstring 참고). 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchGroupsLive(type = 'upjong') {
  return getJson(`/api/groups/live?type=${type}`)
}

// GET /api/markets/basis/live -> { date, futures_close, kospi200_close, basis, basis_pct,
// backwardation, expiry, market_closed, cached_at } (PLAN.md §4.7 — fchart의 "오늘" 봉이
// 체결마다 갱신됨을 장중 실측으로 확인해 5~10분 캐시 편입). 로컬 전용 기능, STATIC_DATA
// 대상 아님.
export async function fetchBasisLive() {
  return getJson('/api/markets/basis/live')
}

// GET /api/markets/futures-flow/live -> { date, investors: {투자자명: {net_value,
// net_volume}}, market_closed, cached_at } (PLAN.md §4.7 — K200 선물 투자자별 순매수
// 장중 라이브). 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchFuturesFlowLive() {
  return getJson('/api/markets/futures-flow/live')
}

// GET /api/markets/fx/live -> { usdkrw: {date, value, source}|null, market_closed,
// cached_at } (PLAN.md §5.5-3 — 실측으로 naver front-api "오늘" 행이 장중 고시회차
// 갱신을 그대로 반영함을 확인해 1분 서버 캐시로 편입). 로컬 전용 기능, STATIC_DATA
// 대상 아님(basis/futures-flow live와 동일한 관례).
export async function fetchFxLive() {
  return getJson('/api/markets/fx/live')
}

// GET /api/markets/flow/intraday-accumulated?days=N -> { date, series: { kospi: {개인,
// 외국인, 기관계: [{time: "HH:MM"|"MM/DD HH:MM", value}]}, kosdaq: {...} }, market_closed }
// (PLAN.md §5.4-2/3, §5.10 — 2026-07-22부터 kospi/kosdaq이 분리돼 응답 온다,
// 예전엔 series가 바로 투자자 3종이었다) — 새 외부 호출 없이 서버가 이미 60초마다
// flow/live를 워밍하는 김에 그 결과를 DB(intraday_sample)에 적립해 둔 "장중 누적"
// 시계열. 투자자별 수급 요약 모달의 1D 탭 전용, 코스피+코스닥 "합계"는 프런트가
// 필요할 때 두 시장을 더한다(DashboardPage.jsx FlowSummaryModal 참고). 로컬 전용
// 기능(flowLive와 동일한 이유 — "오늘 장중" 자체가 정적 스냅샷으로 남길 개념이
// 아니다), STATIC_DATA 대상 아님.
// §5.14(2026-07-22, DB 영속화 + 다운샘플링) — 이제 재배포에도 데이터가 사라지지
// 않고, `days`(기본 1=오늘만, 최대 30)로 과거 구간까지 조회할 수 있다. 최근 7일은
// 60초 원본, 8일 전부터는 15분 압축본이 섞여 나오는데(백엔드 배치가 매일 압축),
// 이때는 각 포인트의 time이 "MM/DD HH:MM"로 온다(날짜 구분 필요 — days=1이면
// 지금까지처럼 "HH:MM"만).
export async function fetchFlowIntradayAccumulated(days = 1) {
  return getJson(`/api/markets/flow/intraday-accumulated?days=${days}`)
}

// GET /api/markets/foreign-position/intraday-accumulated?days=N -> { date, spot: [{time,
// value}], futures: [{time, value}], market_closed } (PLAN.md §5.4-2/3) — 외인
// 현물(flow/live의 "외국인" 시리즈 재사용)·선물(futures-flow/live, 7분 틱) 순매수
// 장중 누적. 외인 양손 상세 모달의 1D 탭 전용. 로컬 전용 기능, STATIC_DATA
// 대상 아님(위 fetchFlowIntradayAccumulated와 동일한 이유). §5.14 — `days` 파라미터
// 의미는 위 fetchFlowIntradayAccumulated와 동일(기본 1, 최대 30).
export async function fetchForeignPositionIntradayAccumulated(days = 1) {
  return getJson(`/api/markets/foreign-position/intraday-accumulated?days=${days}`)
}

// GET /api/markets/breadth/intraday-accumulated?days=N -> { date, series: [{time, value}],
// market_closed } (PLAN.md §5.13 — 등락 종목수 1D 상승비율 추이) — 새 외부 호출 없이
// 서버가 이미 60초마다 breadth/live를 워밍하는 김에 그 결과(코스피+코스닥 상승/하락
// 종목수)로 상승비율(%, 보합 제외)을 계산해 DB(intraday_sample)에 적립해 둔 "장중
// 누적" 시계열. 단일 시리즈(flow처럼 투자자/시장별 중첩 없음). "등락 종목수" 상세
// 모달(BreadthModal)의 1D 탭 전용. 로컬 전용 기능(위 두 intraday-accumulated와 동일한
// 이유), STATIC_DATA 대상 아님. §5.14 — `days` 파라미터 의미는 위와 동일.
export async function fetchBreadthIntradayAccumulated(days = 1) {
  return getJson(`/api/markets/breadth/intraday-accumulated?days=${days}`)
}

// GET /api/markets/flow-concentration/intraday-accumulated?days=N -> { date,
// series: [{time, value}], market_closed } (PLAN.md §5.18 — 코스피/코스닥 쏠림
// 비율 추이) — "외인, 기관이 적극 매수해야 코스피/코스닥이 오른다"는 관찰에서,
// 그 돈이 어느 시장으로 쏠리는지를 추이로 본다. 새 외부 호출 없이 서버가 이미
// 60초마다 flow/live를 워밍하는 김에 적립해 둔 flow_kospi_외국인/기관계,
// flow_kosdaq_외국인/기관계 4개 시리즈를 시간매칭해 계산한 쏠림 비율 시계열.
// value는 쏠림%(0~100) — 코스피 활동량(|외국인 순매수|+|기관계 순매수|) /
// (코스피 활동량+코스닥 활동량) * 100. 50%가 균등 분산 기준선, breadth와 동일한
// 패턴(단일 시리즈, days 파라미터 의미 동일). 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchFlowConcentrationIntradayAccumulated(days = 1) {
  return getJson(`/api/markets/flow-concentration/intraday-accumulated?days=${days}`)
}

// GET /api/markets/basis?days=N -> { days, series: [{date, futures_close, kospi200_close,
// basis, basis_pct}], latest: {date, backwardation, basis, basis_pct}, expiry: {date, d_day,
// quadruple} } (PLAN.md §4.5-3/4.5-5) — K200 선물-현물 베이시스 + 다음 만기. latest/expiry는
// "지금 상태"라 days 창과 무관하게 스냅샷 시점 그대로 반환한다(days는 series 길이만 좌우).
export async function fetchBasis(days = 180) {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson('data/basis.json')
    const cutoff = isoCutoffDate(days)
    return {
      days,
      series: (snapshot.series || []).filter((e) => e.date >= cutoff),
      latest: snapshot.latest ?? null,
      expiry: snapshot.expiry ?? null,
    }
  }
  return getJson(`/api/markets/basis?days=${days}`)
}

// GET /api/markets/basis/expiry-pattern -> { cycle_count, date_from, date_to,
// max_lookback_days, points: [{d_day, mean_basis, median_basis, n}], reason } (PLAN.md
// §5.42) — 과거 K200 선물 만기 사이클들을 D-day(만기까지 남은 거래일수)로 정렬해
// 베이시스 평균/중앙값/표본수를 집계한 관찰 통계(예측 아님, quant/expiry_pattern.py
// 모듈 docstring 참고). index_ohlcv 전체 히스토리를 매번 다시 계산하는 값싼 DB
// 읽기라 폴링하지 않고 "다음 만기" 타일 클릭 시 모달 마운트할 때 1회만 호출한다
// (fetchScalpHitrate와 동일한 패턴). 로컬 전용 기능, STATIC_DATA 대상 아님 —
// 정적 배포에서는 호출하지 않는다(호출부에서 가드, scalpHitrate와 동일 이유).
export async function fetchExpiryPattern() {
  return getJson('/api/markets/basis/expiry-pattern')
}

// GET /api/markets/basis/expiry-cumulative?cycles=N -> { current, completed[], next_expiry,
// unit: '백만원', basis, date_from, date_to } (PLAN.md Phase 5.100) — 만기 사이클(직전 만기
// 익일~만기 당일)별 외국인·기관계·개인 K200 선물 순매수 누적. 옵션 아님, 관찰 통계.
// 로컬 전용(STATIC_DATA 스냅샷 없음) — 정적 배포에서는 호출부가 가드한다.
// Phase 5.101: opts={market:'kospi'|'kosdaq', mode:'cycle'|'recent'|'peak', days} — 현물
// 외국인/기관계/개인 누적(spot_totals, 곡선의 spot_*)·구간 지수 등락률(index_pct) 추가,
// recent/peak는 응답에 window(+peak)가 붙는다. 선물 필드는 5.100 그대로.
export async function fetchExpiryCumulative(cycles = 6, { market = 'kospi', mode = 'cycle', days = 60 } = {}) {
  return getJson(
    `/api/markets/basis/expiry-cumulative?cycles=${cycles}&market=${market}&mode=${mode}&days=${days}`,
  )
}

// GET /api/etf/derivative-flow?days=N -> { days, universe: {total, leverage, inverse},
// latest: {date, net_bet, lp_hedge_est, leverage_inflow, inverse_inflow, counts}|null,
// series: [...] } (PLAN.md §4.5-1/4.5-5) — 파생형(레버리지/인버스) ETF 방향성 게이지.
export async function fetchDerivativeFlow(days = 30) {
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson('data/derivative-flow.json')
    const cutoff = isoCutoffDate(days)
    return {
      days,
      universe: snapshot.universe ?? { total: 0, leverage: 0, inverse: 0 },
      latest: snapshot.latest ?? null,
      series: (snapshot.series || []).filter((e) => e.date >= cutoff),
    }
  }
  return getJson(`/api/etf/derivative-flow?days=${days}`)
}

// GET /api/stocks/{code}/intraday?interval=N -> { code, interval, date, bars: [{date,
// time: "HHMM", timestamp, open, high, low, close, volume}], cached_at } (PLAN.md §5.1)
// — 키움 ka10080 온디맨드, "오늘"(최신 거래일) 하루치만. 로컬 전용 기능(실시간성 —
// fetchFlowLive/fetchAttention과 동일한 이유), STATIC_DATA 대상 아님.
export async function fetchStockIntraday(code, interval) {
  return getJson(`/api/stocks/${code}/intraday?interval=${interval}`)
}

// GET /api/stocks/{code}/signals?interval=N -> { code, interval, computed_at,
// vwap: {value, deviation_pct}, breakout: {direction: "high"|"low"|"none"},
// ma_cross: {state: "golden"|"dead"|"none", short_ma, long_ma},
// volume_spike: {zscore, is_spike, ratio}, momentum: {return_pct, window_minutes} }
// (PLAN.md §5.3) — 위 intraday와 같은 오늘 하루치 분봉을 서버가 내부에서 재사용해
// 계산한다(관찰 서술 전용, 매매 지시 아님). 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchStockSignals(code, interval) {
  return getJson(`/api/stocks/${code}/signals?interval=${interval}`)
}

// GET /api/markets/{market}/intraday?interval=N -> { market, interval, date, bars: [...],
// cached_at } (PLAN.md §5.1) — kospi/kosdaq은 키움 ka20005, futures는 501(선물 분봉
// 소스 없음, 백엔드 routers/markets.py 모듈 주석 참고). 로컬 전용 기능, STATIC_DATA
// 대상 아님.
export async function fetchMarketIntraday(market, interval) {
  return getJson(`/api/markets/${market}/intraday?interval=${interval}`)
}

// GET /api/markets/index-tiles/live -> { kospi: {close, change_rate, date, time,
// prev_close, source}|null, kosdaq: {...}|null, futures: {...}|null, market_closed,
// risk: {kospi, kosdaq, kospi_sidecar, kosdaq_sidecar, alerts, has_data}|null,
// cached_at } — 대시보드 상단 "지수" 타일(코스피/코스닥/선물) 1D 실시간(60초 서버
// 캐시, 2026-07-21). 코스피/코스닥은 ka20005 1분봉 마지막 종가, 선물은 네이버
// fchart "오늘" 봉 마지막 종가 — 등락률은 셋 다 index_ohlcv 전일 확정 종가 대비.
// `risk`는 PLAN.md §5.36(시장 위험 경보 배너) — 서킷브레이커/사이드카 발동 기준
// 도달·거래량 급증 판정(RiskAlertBanner.jsx가 소비). 장 마감이면 null.
// 로컬 전용 기능(다른 라이브 엔드포인트와 동일한 이유), STATIC_DATA 대상 아님.
export async function fetchIndexTilesLive() {
  return getJson('/api/markets/index-tiles/live')
}

// GET /api/markets/hynix-relative-strength -> { code, hynix_change_rate, kospi_change_rate,
// relative_strength_pct, market_closed, computed_at } (PLAN.md §5.50-7) — SK하이닉스
// 등락률 - 코스피 등락률(단순 초과수익률 관찰치, z-score 아님). 판정 아님 — "강함/약함"
// 텍스트로 절대 쓰지 말 것. 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchHynixRelativeStrength() {
  return getJson('/api/markets/hynix-relative-strength')
}

// GET /api/markets/positioning/pair-view?set=samsung|hynix -> { set, market_closed,
// GET /api/markets/nasdaq-futures/live -> { symbol: "NQ=F", bars: [{time, close}, ...],
// latest_change_pct, cached_at } (PLAN.md §5.50-5) — 나스닥선물 준실시간 5분봉(CME
// Globex가 KST 주간에도 열려 있어 "지금"에 가까운 값). latest_change_pct는 마지막 봉과
// 그 직전 봉의 종가 차이(%). 로컬 전용 기능, STATIC_DATA 대상 아님.
export async function fetchNasdaqFuturesLive() {
  return getJson('/api/markets/nasdaq-futures/live')
}

// GET /api/markets/positioning-hitrate -> { total_days_collected, by_regime: {label:
// {n, avg_next_day_change_rate, positive_rate_pct}}, by_relative_strength_sign:
// {"positive"|"negative": {...}}, by_foreign_spot_sign: {...}, by_foreign_futures_sign:
// {...}, by_nasdaq_futures_sign: {...}, min_samples: 20, computed_at } (PLAN.md §5.52) —
// §5.50 포지셔닝 프레임(하이닉스 중심)의 사후 검증 집계. `positioning_snapshot`(하루
// 1회 스냅샷, collectors/positioning_snapshot.py)에서 next_day_change_rate가 채워진
// 행만 그룹핑한다. n < min_samples(20)인 그룹은 avg_next_day_change_rate/
// positive_rate_pct가 null — 표본이 없는 그룹은 키 자체가 없다. 판단 문구 없이
// 숫자만 — "유리하다" 같은 텍스트로 절대 쓰지 말 것. 로컬 전용 기능, STATIC_DATA
// 대상 아님.
export async function fetchPositioningHitrate() {
  return getJson('/api/markets/positioning-hitrate')
}

// GET /api/markets/scalp-candidates?limit=N -> { date, market_closed, cached_at,
// rows: [{code, name, market, score, change_rate, turnover, in_attention_top,
// value_rank_position}] } (PLAN.md §5.2) — 스켈핑 후보 스크리닝(참고용, 매매
// 신호 아님). 백엔드가 value-rank/live(거래대금 상위)·attention(실시간 관심순위)
// 두 라이브 캐시를 조합해 스코어링한다(신규 수집 없음). 로컬 전용 기능(장중
// 스냅샷 성격 — flowLive/attention과 동일한 이유), STATIC_DATA 대상 아님.
export async function fetchScalpCandidates(limit = 10) {
  return getJson(`/api/markets/scalp-candidates?limit=${limit}`)
}

// GET /api/markets/scalp-candidates/hitrate -> { total_picks, distinct_days, date_from,
// date_to, horizons: { "5m"|"15m"|"30m"|"60m"|"eod": { n, win_rate, avg_change_rate,
// median_change_rate } }, rank_buckets: { "top3"|"rank4_10": { 같은 호라이즌 키: { n,
// win_rate, avg_change_rate } } } } (PLAN.md §5.40) — 스켈핑 후보 스크리너의 사후
// 검증 집계(scalp_pick 전체를 그때그때 다시 계산, 새 외부 호출 없음). 하루 몇 건씩만
// 늘어나는 데이터라 scalpCandidates처럼 폴링하지 않고 마운트 시 1회만 호출한다
// (fetchSentiment과 동일한 패턴). 로컬 전용 기능(scalpCandidates와 같은 이유),
// STATIC_DATA 대상 아님 — 정적 배포에서는 호출하지 않는다(호출부에서 가드).
export async function fetchScalpHitrate() {
  return getJson('/api/markets/scalp-candidates/hitrate')
}

// GET /api/health/freshness -> { checked_at, items:[{key,name,expected_date,actual_date,
// collected_at,status:ok|stale|early,detail}], problems } (PLAN.md Phase 5.120 C2).
// 로컬 전용 — 정적 배포(STATIC_DATA)에서는 호출부(FreshnessBanner)가 호출하지 않는다.
export async function fetchFreshness() {
  return getJson('/api/health/freshness')
}

// GET /api/macro/series?ids=usdkrw,wti,brent&days=N -> { days, series: { id: [...] } }
export async function fetchMacroSeries(ids, days) {
  const idParam = Array.isArray(ids) ? ids.join(',') : ids
  if (STATIC_DATA) {
    const snapshot = await fetchStaticJson('data/macro.json')
    const cutoff = isoCutoffDate(days)
    const series = {}
    for (const id of idParam.split(',')) {
      const trimmed = id.trim()
      if (!trimmed) continue
      series[trimmed] = (snapshot.series[trimmed] || []).filter((entry) => entry.date >= cutoff)
    }
    return { days, series }
  }
  return getJson(`/api/macro/series?ids=${idParam}&days=${days}`)
}

// -- 완전자동매매 엔진(SOL AI반도체TOP2플러스 0167A0, 트레일링 스탑) — PLAN.md
// §5.54. 이 프로젝트 최초로 실제 주문(kt10000/kt10001)이 자동으로 나가는
// 기능이다. 킬스위치(enabled) 기본값은 서버 쪽 마이그레이션이 이미 false로
// 심어 뒀다 — 이 API들은 그 상태를 조회/전환/열람만 할 뿐 자체적으로 아무
// 판단도 하지 않는다. 로컬 전용 기능, STATIC_DATA 대상 아님.

// GET /api/auto-trade/state -> { enabled, status, code, entry_price, entry_qty,
// entry_at, entry_order_no, peak_price, current_price, unrealized_pnl,
// unrealized_pnl_pct, updated_at }. status가 "holding"|"trailing"일 때만
// current_price 이하 필드가 채워진다(가격 조회 실패 시 전부 null).
export async function fetchAutoTradeState() {
  return getJson('/api/auto-trade/state')
}

// POST /api/auto-trade/toggle { enabled } -> 갱신된 state(위와 동일 모양).
// 끌 때는 즉시 반영, 켤 때 이미 보유 중인 포지션이 있으면 그대로 유지된다.
export async function toggleAutoTrade(enabled) {
  return postJson('/api/auto-trade/toggle', { enabled })
}

// PUT /api/auto-trade/order-amount { amount?: 10000~1000000 | null, fixed_qty?: 1~1000 | null } -> 갱신된 state + applies:"next_entry".
// body 객체를 그대로 보낸다(키가 없는 필드는 서버가 그대로 둔다). amount null=기본값(100만원), fixed_qty null=수량 고정 해제.
// 범위 밖이면 400(detail 한국어 메시지). 다음 진입부터 적용된다.
export async function setAutoTradeOvernightForce(enabled) {
  const res = await fetch('/api/auto-trade/overnight-force', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) throw apiError(res.status, parsed)
  return parsed
}

// Phase 5.147 — 위 주석(order-amount)과 같은 규약. 오늘 15:10 강제청산만 건너뛰는 옵션(409=설정 불가 시간/휴장일).
export async function setAutoTradeOrderAmount(payload) {
  const res = await fetch('/api/auto-trade/order-amount', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) throw apiError(res.status, parsed)
  return parsed
}

// GET /api/auto-trade/log?limit=N(기본 30)&offset=N(기본 0)&date=YYYY-MM-DD(생략 시
// 전체)&trades_only=true|false(기본 true) -> { rows: [{id, ts, event_type, code,
// price, reason, signal_snapshot, order_response}, ...], total } — ts 내림차순
// (매매일지, 최신이 먼저). total은 같은 필터 기준 전체 건수(페이지네이션용).
// trades_only=true(기본)는 실제 체결된 거래만 남기고 차단/오류/체결미확인/
// 트레일전환은 뺀다.
export async function fetchAutoTradeLog({ date, limit = 30, offset = 0, tradesOnly = true } = {}) {
  const params = new URLSearchParams({ limit, offset, trades_only: tradesOnly })
  if (date) params.set('date', date)
  return getJson(`/api/auto-trade/log?${params}`)
}

// POST /api/auto-trade/manual-buy -> 갱신된 state(GET /state와 동일 모양).
// 자동 감지 엔진(run_auto_trade/watch_stop_loss) 위에 얹는 수동 매수 버튼 —
// 서버가 킬스위치/status/예산 가드를 전부 다시 검증하므로(우회 경로 없음)
// 이 함수는 그냥 호출만 한다. 실패 시(킬스위치 꺼짐/이미 보유중/예산 초과/
// 주문 실패 등) throw된 Error의 message에 서버 detail 문구가 그대로 담긴다.
// Phase 5.152 — sizing: { qty } | { amount } | { max: true } (없으면 엔진 설정 수량), preview: true면 주문 없이 수량·가격 미리보기.
export async function manualBuyAutoTrade(rules, acknowledgeWarnings = false, sizing = null, preview = false) {
  return postJson('/api/auto-trade/manual-buy', {
    ...(rules ? { rules, acknowledge_warnings: acknowledgeWarnings } : {}),
    ...(sizing || {}),
    ...(preview ? { preview: true } : {}),
  })
}

// 수동 매수 종목 후보 (PLAN.md §5.89-1). GET -> { recommended: [...], manual: [...] }.
export async function getTradeCandidates() {
  return getJson('/api/trade-candidates/')
}

// POST -> 추가된 후보. 중복(409)/코드 형식·종목명 조회 실패(400) 시 서버 detail이 Error.message로 throw된다.
export async function addTradeCandidate(code, multiple = 1, name) {
  return postJson('/api/trade-candidates/', { code, multiple, ...(name ? { name } : {}) })
}

// DELETE /api/trade-candidates/{id} (manual만 삭제 가능)
export async function deleteTradeCandidate(id) {
  const res = await fetch(`/api/trade-candidates/${id}`, { method: 'DELETE' })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) {
    throw apiError(res.status, parsed)
  }
  return parsed
}

// POST /api/auto-trade/manual-sell -> 갱신된 state(GET /state와 동일 모양).
// 매도는 킬스위치 상태와 무관하게 항상 허용된다(서버가 보장) — 이 함수도
// 그냥 호출만 한다.
export async function manualSellAutoTrade() {
  return postJson('/api/auto-trade/manual-sell', {})
}

// POST /api/auto-trade/sync -> { corrected, actual_qty, detail, state } (PLAN.md
// §5.82). DB status와 실계좌(kt00018) 보유수량을 직접 비교해 어긋나면 정정하는
// "동기화" 버튼 — 킬스위치 상태와 무관하게 항상 허용된다. 자동 정정이 애매한
// 조합(예: 실보유가 기대 수량과도 0과도 안 맞음, 백필할 참고 로그가 없음)이면
// 서버가 409를 던지고 throw된 Error의 message에 detail이 그대로 담긴다.
export async function syncAutoTradeState() {
  return postJson('/api/auto-trade/sync', {})
}

// GET /api/auto-trade/performance -> { by_source: { auto: {n, win_rate_pct,
// avg_return_pct, cumulative_return_pct}, manual: {...} }, trades: [...],
// anomalies: [...], open_position: {...}|null } (PLAN.md §5.76). AutoTradeLog
// 전체를 진입 방식별로 집계한 결과 — 완전 읽기 전용, 판단 문구 없이 숫자만
// 반환한다. 로그 전체를 훑는 집계라 15초 폴링에 얹지 않고 매매일지 새로고침
// 타이밍에 맞춰서만 호출한다.
export async function fetchAutoTradePerformance() {
  return getJson('/api/auto-trade/performance')
}

// 시장 내러티브 메모 (PLAN.md §5.90-1). GET -> { disclaimer, items: [{..., evidence, alignment}] }.
export async function getNarratives(includeInactive = false) {
  return getJson(`/api/narratives/${includeInactive ? '?include_inactive=true' : ''}`)
}

async function sendJson(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) {
    throw apiError(res.status, parsed)
  }
  return parsed
}

export const createNarrative = (body) => postJson('/api/narratives/', body)
export const updateNarrative = (id, body) => sendJson('PUT', `/api/narratives/${id}`, body)
export const deleteNarrative = (id) => sendJson('DELETE', `/api/narratives/${id}`)

// 5.106 오늘의 이슈 (뉴스 묶음). GET -> { disclaimer, batch_at, generated_by, stats, items, batches, last_ingest }.
export function getNarrativeIssues({ batchAt, includeHidden } = {}) {
  const q = new URLSearchParams()
  if (batchAt) q.set('batch_at', batchAt)
  if (includeHidden) q.set('include_hidden', 'true')
  const qs = q.toString()
  return getJson(`/api/narratives/issues${qs ? `?${qs}` : ''}`)
}
export const trackNarrativeIssue = (id) => sendJson('POST', `/api/narratives/issues/${id}/track`)
export const hideNarrativeIssue = (id) => sendJson('POST', `/api/narratives/issues/${id}/hide`)
export const unhideNarrativeIssue = (id) => sendJson('POST', `/api/narratives/issues/${id}/unhide`)
export const refreshNarratives = () => sendJson('POST', '/api/narratives/refresh')
export const getNarrativeNews = (limit = 50) => getJson(`/api/narratives/news?limit=${limit}`)

// -- 수동 매수 청산 조건 (Phase 5.118) ---------------------------------------------
// rules: [{ kind, value, activate_pct? }] — null/undefined면 엔진 고정 규칙(기존 동작).
export const updateManualExitRules = (rules, acknowledgeWarnings = false) =>
  sendJson('PUT', '/api/auto-trade/manual-exit-rules', { rules, acknowledge_warnings: acknowledgeWarnings })
// 순수 분석(주문·상태 변경 없음) -> { errors, warnings, infos, scenarios, reference_price, entry_price }
export const analyzeExitRules = (rules, { entryPrice, peak } = {}) =>
  sendJson('POST', '/api/auto-trade/manual-exit-rules/analyze', {
    rules,
    ...(entryPrice != null ? { entry_price: entryPrice } : {}),
    ...(peak != null ? { peak } : {}),
  })
export const fetchExitPresets = () => getJson('/api/auto-trade/exit-presets')
export const addExitPreset = (name, rules) => sendJson('POST', '/api/auto-trade/exit-presets', { name, rules })
export const deleteExitPreset = (id) => sendJson('DELETE', `/api/auto-trade/exit-presets/${id}`)

// ---- 모니터 탭(Phase 5.141) — 관심 종목 시세·알림함. 종목 검색은 기존 fetchStockSearch를 쓴다.
async function monitorJson(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  const parsed = text ? JSON.parse(text) : null
  if (!res.ok) throw apiError(res.status, parsed)
  return parsed
}

// GET -> { items: [{code,name,market,sort_order,target_up,target_down,price,flu_rt,change,change_5m_pct,
//   trde_prica(백만원),cntr_str,high,low,upl,lst,quote_time,stale}], count, max, fetched_at, market_open, interval_sec }
export const fetchMonitorWatchlist = () => getJson('/api/monitor/watchlist')
export const addMonitorWatch = (code) => monitorJson('POST', '/api/monitor/watchlist', { code })
export const patchMonitorWatch = (code, body) =>
  monitorJson('PATCH', `/api/monitor/watchlist/${encodeURIComponent(code)}`, body)
export const deleteMonitorWatch = (code) =>
  monitorJson('DELETE', `/api/monitor/watchlist/${encodeURIComponent(code)}`)
// GET -> { items: [{id,ts,code,name,kind,message,price,read}], unread_count } 최신순
export const fetchMonitorHoldings = () => getJson('/api/monitor/holdings')
export const fetchMonitorAlerts = (limit = 50) => getJson(`/api/monitor/alerts?limit=${limit}`)
export const markMonitorAlertsRead = (body) => monitorJson('POST', '/api/monitor/alerts/read', body)

// ---- 직접 매매(Phase 5.142 2단계, 실주문) — 모니터 종목을 매매 탭에서 직접 매수/매도 ----
export const fetchDirectState = () => getJson('/api/direct-trade/state')
export const toggleDirectTrade = (enabled) => sendJson('POST', '/api/direct-trade/toggle', { enabled })
// acknowledge=false면 주문 없이 미리보기({preview})만, true면 실제 주문한다.
// 수동매매 한도 설정(1건·하루, 절대 상한 100만원 — 서버가 검증). 스위치·포지션은 그대로.
export const setDirectLimits = (max_order_krw, daily_buy_krw) =>
  sendJson('PUT', '/api/direct-trade/limits', { max_order_krw, daily_buy_krw })
export const directBuy = (body) => sendJson('POST', '/api/direct-trade/buy', body)
export const directSell = (positionId, acknowledge = false) =>
  sendJson('POST', '/api/direct-trade/sell', { position_id: positionId, acknowledge })
export const updateDirectRules = (positionId, rules, acknowledge = false) =>
  sendJson('PUT', `/api/direct-trade/positions/${positionId}/rules`, { rules, acknowledge })
export const analyzeDirectRules = (code, rules, { entryPrice, peak } = {}) =>
  sendJson('POST', '/api/direct-trade/rules/analyze', {
    code,
    rules,
    ...(entryPrice != null ? { entry_price: entryPrice } : {}),
    ...(peak != null ? { peak } : {}),
  })

// 매매 기록·성적(Phase 5.149, 읽기 전용). scope=all|auto|manual ->
// { scope, stats:{all|auto|manual:{n,wins,losses,win_rate_pct,cumulative_pnl_krw,avg_pnl_krw,max_loss_krw,avg_hold_minutes,pnl_unknown,small_sample}},
//   trades:[{key,source,channel,code,name,qty,entry_ts,exit_ts,entry_price,exit_price,pnl_krw,pct_return,exit_reason,hold_minutes}], total, pnl_basis, small_sample_n }
export const fetchTradeRecords = (scope = 'all', limit = 100) =>
  getJson(`/api/trade-records?scope=${encodeURIComponent(scope)}&limit=${limit}`)

// 수동매매 매수 환경 체크리스트(Phase 5.149B, 읽기 전용·참고용) ->
// { code, name, market, asof, items:[{key,label,light:'green'|'yellow'|'red'|'na',value,reason}], note, source_errors? } (총점 없음)
export const fetchTradeChecklist = (code) => getJson(`/api/trade-checklist/${encodeURIComponent(code)}`)
