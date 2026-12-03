// 매매 탭 섹션 카드 공통 틀 — 4개 섹션(①~④)이 같은 구조(헤더 → 핵심 한 줄 → 그룹들)로 보이게 한다.
// 카드 하나 = 섹션 하나. 카드 안 그룹은 테두리 박스 대신 구분선(.at-block / Collapsible)으로 나눈다.

// 거래 출처 분류 배지 — 보라=자동매매, 청록=수동매매(분류 전용, 방향·경고 의미 없음).
export function SourceBadge({ kind }) {
  return <span className={`badge at-src at-src-${kind}`}>{kind === 'auto' ? '자동' : '수동'}</span>
}

export function SectionCard({ title, ariaLabel, source, aside, hero, children, innerRef }) {
  return (
    <section className="at-card at-sec" aria-label={ariaLabel || title} ref={innerRef}>
      <header className="at-sec-head">
        <div className="at-sec-title">
          <h2 className="mt-title">{title}</h2>
          {source && <SourceBadge kind={source} />}
        </div>
        {aside && <div className="at-sec-aside">{aside}</div>}
      </header>
      {hero && <div className="at-sec-hero">{hero}</div>}
      {children}
    </section>
  )
}
