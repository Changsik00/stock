import { useCallback, useEffect, useState } from 'react'
import { fetchTradeChecklist } from '../api'
import { Collapsible } from './ManualTradePanel'

// 수동매매 '매수 환경 체크리스트' — 항목별 신호등만 보여준다(총점 없음, 매매 신호 아님).
// 신호등 색은 가격 방향색(--up/--down)과 분리된 --light-ok/--warn-text/--light-bad 토큰을 쓰고,
// 색만으로 전달하지 않도록 상태 글자(우호/주의/비우호/확인 불가)를 함께 표시한다. 30초마다 갱신.
const POLL_MS = 30_000
const LIGHT_TEXT = { green: '우호', yellow: '주의', red: '비우호', na: '확인 불가' }
const KST_TIME = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })

export default function BuyChecklist({ code }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(
    async (isAlive = () => true) => {
      try {
        const d = await fetchTradeChecklist(code)
        if (isAlive()) {
          setData(d)
          setError(null)
        }
      } catch (e) {
        if (isAlive()) setError(e.message || '요청 실패')
      } finally {
        if (isAlive()) setLoading(false)
      }
    },
    [code],
  )

  useEffect(() => {
    if (!code) return undefined
    let alive = true
    const isAlive = () => alive
    setLoading(true)
    setData(null)
    load(isAlive)
    const id = setInterval(() => load(isAlive), POLL_MS)
    return () => {
      alive = false
      clearInterval(id)
    }
  }, [code, load])

  if (!code) return <div className="at-sub bc-empty">종목을 선택하면 매수 환경이 표시됩니다.</div>

  // 접힌 요약 — 신호등 개수(색 점 + 개수, 확인 불가) + 주의 항목 이름 최대 2개. 색만으로 전달하지 않도록 점마다 글자 라벨을 둔다.
  let summary = loading && !data ? '불러오는 중…' : error ? '불러오지 못했습니다' : ''
  if (data) {
    const cnt = (l) => data.items.filter((it) => it.light === l).length
    const caution = data.items.filter((it) => it.light === 'yellow' || it.light === 'red').map((it) => it.label)
    summary = (
      <span className="bc-sum">
        {[['green', '우호'], ['yellow', '주의'], ['red', '비우호']].map(([l, t]) => (
          <span key={l} className="bc-sum-item" aria-label={`${t} ${cnt(l)}개`}>
            <span className={`bc-sum-dot is-${l}`} aria-hidden="true" />
            {cnt(l)}
          </span>
        ))}
        {cnt('na') > 0 && <span className="bc-sum-na">확인 불가 {cnt('na')}</span>}
        {caution.length > 0 && <span className="bc-sum-caution">주의: {caution.slice(0, 2).join(' · ')}</span>}
      </span>
    )
  }

  return (
    <Collapsible title="매수 환경 체크리스트" summary={summary} storageKey="bc-open" defaultOpen>
      <section className="bc" aria-label="매수 환경 체크리스트">
        <div className="at-sub bc-note">
          참고용 · 수익 연관성 검증 안 됨. 항목별 상태만 보여주며 합산 점수는 없습니다.
          {data && ` ${data.market === 'KOSDAQ' ? '코스닥' : '코스피'} · ${KST_TIME.format(new Date(data.asof))} 기준`}
        </div>
        {loading && !data && <span className="mt-skel bc-skel" aria-label="불러오는 중" />}
        {error && (
          <div className="bc-error" role="alert">
            <span>불러오지 못했습니다. {error}</span>
            <button type="button" className="btn btn-sm btn-secondary" onClick={() => load()}>
              다시 시도
            </button>
          </div>
        )}
        {data && (
          <ul className="bc-list">
            {data.items.map((it) => (
              <li key={it.key} className={`bc-row bc-${it.light}`}>
                <span className="bc-dot" aria-hidden="true" />
                <div className="bc-main">
                  <div className="bc-line">
                    <span className="bc-label">{it.label}</span>
                    <span className="bc-state">
                      <span className="bc-state-word">{LIGHT_TEXT[it.light] || LIGHT_TEXT.na}</span>
                      {it.light !== 'na' && it.value !== LIGHT_TEXT[it.light] && <span className="bc-value"> · {it.value}</span>}
                    </span>
                  </div>
                  <div className="at-sub bc-reason">{it.reason}</div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </Collapsible>
  )
}
