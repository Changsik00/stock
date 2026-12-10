# 수급 분석 대시보드 구축 계획

> 2026-07-15 조사 기준. 키움증권 REST API 공식 문서, 한국투자증권(KIS) 공식 GitHub,
> ECOS 실호출 검증 결과를 바탕으로 작성.

## 0. 목표

로그인 없이 브라우저만 열면 바로 보이는 **나만의 수급 분석 대시보드**.
(증권사 API 키는 서버에 한 번만 심어두고, 사용자는 로그인 절차 없이 차트만 봄)

요구 기능:

1. 코스피 / 코스닥 / 선물 **투자자별 수급** (개인·외국인·기관 순매수) — 일별 시계열 차트
2. **ETF 수급 분석**
3. **원하는 종목** 분석 (검색 → 가격 + 수급 차트)
4. **주포(세력) 매집/분산 감지** 퀀트 시그널
5. **환율(USD/KRW), 유가(WTI 등)** 차트
6. 전부 **차트**로 — 상승/하락 추세가 한눈에 보이게
7. **시장 등락 현황(breadth)** — 코스피/코스닥 전 종목 중 지금 오르는/내리는 종목 수 (장중 + 일별 시계열) *(2026-07-17 추가)*
8. **시장 자금·대차 지표** — 투자자예탁금, 신용융자 잔고, **대차잔고** (시장 전체 수급의 힘) *(2026-07-17 추가)*

---

## 1. 핵심 질문: 키움증권으로 되는가?

**부분적으로 된다.** 키움 REST API(2025-03 출시, openapi.kiwoom.com)는 기존 OCX 방식과
달리 순수 HTTP/WebSocket이라 **Mac에서도 동작**하고, 실계좌 + 앱키 발급만 하면 무료다.
그러나 전부 커버하지는 못해서 **소스 조합**이 필요하다.

### 키움 REST API로 되는 것 ✅

| 기능 | TR ID |
|---|---|
| 종목별 투자자·기관별 수급 (일별) | `ka10059` 종목별투자자기관별, `ka10061` 합계, `ka10060` 차트용 |
| 외국인/기관 종목별 매매동향 | `ka10008`, `ka10009`, `ka10131` 기관외국인연속매매현황 |
| 프로그램 매매 (주포 감지 핵심 재료) | `ka90004` 종목별, `ka90010` 일자별 추이, `ka90013` 종목일별 |
| 업종별 투자자 순매수 (시장구분 입력) | `ka10051` |
| 장중/장마감 투자자별 매매 | `ka10063`, `ka10066` |
| ETF 시세/NAV/추이 | `ka40001`~`ka40010`, 실시간 `0G`(NAV) |
| 실시간 시세 (WebSocket) | `0B` 체결, `0D` 호가잔량, `0F` 당일거래원, `0w` 프로그램매매 |
| 차트 데이터 (일/분봉) | 차트 카테고리 TR |

### 키움 REST API로 안 되는 것 ❌

| 기능 | 대안 |
|---|---|
| **선물(K200) 투자자별 수급** — REST API에 선물옵션 도메인 자체가 없음 | KIS API 또는 KRX 크롤링 (아래 §2) |
| 환율/유가 | ECOS / yfinance (§3) |

> **2026-07-19 갱신**: "시장 전체(코스피/코스닥) 투자자별 순매수 일별 시계열
> 전용 TR 없음" 판단을 재검증 — `ka10051`(업종별투자자순매수,
> `/api/dostk/sect`)을 실호출 확정한 결과 **"비효율한 우회"가 아니라 유력한
> pykrx 대체 후보**로 재평가됨. 첫 번째 응답 행이 `inds_cd="001_AL"/"101_AL"`
> 종합(시장 전체) 집계이고, 13종 투자자 분류(개인/외국인/기관 세부 —
> 보험·투신·은행·연기금·사모펀드 등)를 제공하며, `base_dt` 파라미터로 과거
> 임의 일자 조회가 가능함을 확인(`backend/app/clients/kiwoom.py` docstring
> "ka10051 추가 검증" 절 참고). 날짜당 1콜이지만 rate limit(1 req/s) 기준
> 3년 백필(~750영업일)도 약 12분이면 끝남 — `KRX_ID`/`PW` 로그인 의존 없이
> 시장 수급을 확보할 수 있는 경로. **1-4(pykrx 기반 market_flow)의 소스
> 교체 여부는 별도 의사결정 필요**(pykrx는 13분류가 이미 있어 당장 급하지
> 않음 — 아래 §7 리스크 표 참고).

### 이용 조건
- 키움증권 **실계좌 필요** (비대면 개설 가능), 모의투자 지원(국내주식만)
- 포털에서 서비스 신청 → IP 등록 → 앱키/시크릿 발급. 토큰 유효 24시간
- Rate limit 공식 미공개 (커뮤니티 관측치 TR당 약 1건/초 ~ 20건/초로 상충 → 실측 필요, 보수적으로 설계)

---

## 2. 타 기관(대안 소스) 비교 — 조사 결과

| 소스 | 시장 수급 | 종목 수급 | 선물 수급 | ETF 수급 | 비고 |
|---|---|---|---|---|---|
| **키움 REST** | △ (우회) | ✅ 상세 | ❌ | 시세만 (수급은 종목 TR로) | 프로그램매매·거래원·실시간 강점 |
| **KIS (한국투자증권)** | ✅ `FHPTJ04040000` (KSP/KSQ 일별) | ✅ `FHKST01010900` (개인/외인/기관 3분류) | 전용 TR 없음 (`FHPTJ04030000` 원본 화면이 선물 포함 — 시장구분 코드 확인 필요) | ✅ (시장코드 J에 ETF 포함) | 실계좌 필요. **20건/초**로 제한 명확. 공식 GitHub 예제 풍부 |
| **pykrx** (data.krx.co.kr 크롤링) | ✅ **13개 투자자 분류** (연기금·금융투자·사모 등) | ✅ | ❌ | ✅ | 무인증·무료지만 비공식 크롤링. 2026-02 KRX 개편으로 전면 장애 이력, IP 차단 위험 → **보조/검증용** |
| KRX 공식 Open API | ❌ 시세만 | ❌ | ❌ | ❌ | 현재 프로젝트가 쓰는 것. 수급 데이터 자체가 없음 (README에 기록된 그대로) |
| 공공데이터포털 (금융위) | ❌ 시세만 | ❌ | ❌ | ❌ | 탈락 |
| 네이버 금융 크롤링 | ✅ (일별 10분류) | △ | △ (비공식 페이지) | ❌ | 백업용으로만 |

### 소스 조합 결정 (권장)

- **시장(코스피/코스닥) 수급**: KIS `FHPTJ04040000` (공식·일별) + pykrx로 13분류 상세(연기금 따로 보기) 보강
- **선물 수급**: KIS `FHPTJ04030000` 시장구분 코드로 1차 시도 → 안 되면 pykrx 아닌 KRX 파생 통계 페이지 파싱 또는 네이버 백업
- **종목·ETF 수급 + 프로그램매매 + 실시간**: **키움 REST** (TR이 가장 풍부)
- **환율/유가**: §3

> 계좌 두 개(키움 + 한투)를 파는 게 부담이면: **키움 단독 + pykrx 보조**로도 시장/선물
> 수급을 메꿀 수 있다 (pykrx가 시장 13분류를 제공하므로). 단 pykrx 장애 리스크를 안고 가는 트레이드오프.

---

## 3. 환율·유가 (조사 검증 완료)

| 데이터 | 1순위 | 백업 |
|---|---|---|
| USD/KRW 일별 | **네이버 marketIndex API** (무키) — `m.stock.naver.com/front-api/marketIndex/prices?category=exchange&reutersCode=FX_USDKRW` (User-Agent 필요, pageSize 최대 60, 페이징으로 과거 소급 — 3년 백필 실측 완료 2026-07-19, clients/naver_fx.py). 실패 시 FRED `DEXKOUS`(무키 CSV) 자동 폴백 | 한국은행 ECOS API `731Y001/D/0000001` (키 필요 — 정밀 공식 소스 옵션, clients/ecos.py 유지), 한국수출입은행 API |
| WTI/브렌트 일별 | **yfinance** `CL=F`, `BZ=F` — 현재 정상 동작 확인. 단 비공식이라 429 사태 전력(2024~2025) → **하루 1회 배치 + DB 캐싱 필수** | FRED 공식 CSV `DCOILWTICO`, `DCOILBRENTEU` (무키) |
| 두바이유 일별 | 무료 공식 API 없음. 오피넷 웹 파싱(T+1) 또는 월별(ECOS `902Y003`)로 타협 | — |

---

## 3.5 시장 자금·대차잔고 + 등락 종목수 (2026-07-17 추가)

### KOFIA freesis (freesis.kofia.or.kr) — 시장 자금·대차 통계

| 데이터 | 의미 | 비고 |
|---|---|---|
| 투자자예탁금 | 증시 대기 자금 → 유동성 방향 | 일별, T+1 |
| 신용융자 잔고 | 개인 레버리지 → 과열/투매 판단 | 일별, 코스피/코스닥 구분 |
| **대차거래 잔고** | 공매도 대기 물량 — **시장 전체 수급의 힘** | 일별, 체결/상환/잔고(주수·금액) |

- 무인증·무료. 통계 화면이 POST로 데이터를 내려주는 구조라 파싱 부담이 작다.
  단 비공식이므로 pykrx처럼 개편 리스크 있음 → collect_log로 실패 감지 (§7)
- 적재: `macro_series` 테이블 재사용 — series: `investor_deposit`, `credit_loan_kospi`,
  `credit_loan_kosdaq`, `lending_balance`(대차잔고 금액) 등, source=`kofia`
- **종목별** 대차·공매도는 별도로 키움 대차거래 TR 사용 (§4 시그널 6 — 변경 없음).
  freesis는 시장 전체 잔고, 키움은 종목 단위로 역할 분담

### 등락 종목수 (breadth) — 키움 ka20001

- `ka20001` 업종현재가 (업종코드 001=종합KOSPI, 101=종합KOSDAQ) 요청 1건으로
  상승/상한/보합/하락/하한 종목수를 받는 방식 — **2026-07-19 실전 키로 실호출
  확정**(`backend/app/clients/kiwoom.py` docstring "Phase 1.5-1 probe 실측
  확정" 참고). 필드명 `rising`(상승)/`stdns`(보합)/`fall`(하락)/`upl`(상한)/
  `lst`(하한). 같은 날 장중 실측값이 네이버 breadth와 **완전 일치**:
  KOSPI `rising=384, stdns=40, fall=488, upl=6` ↔ 네이버 384↑/40—/488↓/상한6,
  KOSDAQ `rising=501, stdns=56, fall=1182` ↔ 네이버 501↑/56—/1182↓.
- 결론: `ka20001`이 breadth 정밀 소스로 채택 가능함이 확정됨. 다만 §1.5-3/
  §3.6-2가 이미 네이버 임시 소스로 동작 중이라 교체는 급하지 않은 정밀화
  작업으로 남겨둠(값이 일치하므로 교체 효과는 "공식 소스로의 신뢰성 강화"
  수준 — 데이터 자체는 이미 맞음).
- 적재: `market_breadth` (market, date) — adv/dec/flat/limit_up/limit_down.
  장중 값은 DB에 쌓지 않고 온디맨드 프록시(짧은 캐시)로 제공

---

## 4. 주포(세력) 감지 퀀트 — 시그널 설계

"세력이 지금 사는가/파는가"를 단일 지표로 알 수는 없으므로, **여러 신호를 점수화**해서
매집(Accumulation) / 분산(Distribution) 게이지로 보여준다.

### 재료 (전부 키움 REST로 수집 가능)

1. **기관·외국인 연속 순매수** (`ka10131`, `ka10059`) — N일 연속 순매수 + 순매수 금액 증가
2. **프로그램 매매 추이** (`ka90013` 종목일별) — 비차익 순매수 누적이 우상향인가
3. **누적 순매수 vs 주가 다이버전스** — 주가는 횡보/하락인데 기관+외인 누적 순매수가
   증가하면 매집 의심 (전형적 매집 패턴)
4. **거래원 분석** (실시간 `0F` 당일거래원) — 특정 창구 집중 매수
5. **OBV / 거래량 급증일의 양봉·음봉 비율** — 차트 데이터에서 계산
6. **대차거래·공매도 추이** (키움 대차거래 카테고리) — 공매도 감소 + 순매수 증가 조합

### 산출물

- 종목 페이지 상단에 **매집/분산 스코어** (-100 ~ +100 게이지)
- 근거 시그널 목록 (예: "외국인 7일 연속 순매수", "프로그램 비차익 20일 누적 +320억")
- 캔들차트 아래 **누적 순매수 라인 오버레이** — 다이버전스를 눈으로 확인

> 주의: 이 스코어는 참고 지표다. 데이터가 일별(T+0 장마감 후 확정)이라
> "지금 이 순간"은 장중 잠정치(`ka10063`, 실시간 `0w`)로 보완한다.

---

## 4.5 수급 경로 분석 — ETF look-through (2026-07-18 추가)

**질문**: 요즘 수급이 ETF로 몰린다. (a) 오늘 순매수가 몰린 상위 종목은 무엇인가(개별주냐 ETF냐),
(b) ETF로 들어온 돈은 결국 어떤 개별 종목을 사는 것인가, (c) 특정 종목 기준으로
"직접 매수 + ETF 경유 매수"를 합쳐 누가(개인/외인/기관) 얼마나 사는지 — **수급의 경로**를 본다.

### 방법론

1. **수급 상위 랭킹**: 투자자별(외인/기관) 순매수 상위 N 종목을 일별 수집, `stocks.is_etf`로 개별주/ETF 태깅
2. **ETF 구성 매핑**: ETF 목록 + 구성종목·비중(PDF)을 일별 적재
3. **경로 분해(look-through)**: 종목 S의 ETF 경유 유입 ≈ Σ_E [ ETF E의 순유입 × E 내 S 비중 ]
   - 1차 근사: ETF **유통시장 순매수 금액** × 비중 (즉시 가능, 과대추정 위험)
   - 2차 정밀화: ETF **설정/환매(좌수 증감 × NAV)** × 비중 — 실제 실물 바스켓 유입에 근접.
     네이버가 ETF별 누적 순유입(`cumulativeNetInflowList`)을 제공하는 것 실확인(2026-07-18) → 이걸 우선 활용
4. **산출 화면**: 시장 탭 "수급 상위" 테이블(개별/ETF 배지) · 종목 페이지 "직접 vs ETF 경유" 스택 차트 + 기여 상위 ETF 목록 · 시장 단위 "ETF로 들어온 수급 총량 vs 직접 수급" 비교

### 소스 (2026-07-18 실호출 검증)

| 데이터 | 1순위 | 대안 | 검증 |
|---|---|---|---|
| ETF 목록·AUM·NAV | 네이버 `api/sise/etfItemList.nhn` (1,146종목, 무키) | 키움 ka40004 | ✅ 실확인 |
| ETF 구성종목 비중 | 네이버 `m.stock.naver.com/api/stock/{code}/etfAnalysis` — **상위 10개 + 비중** | 전체 구성: KIS `ETF 구성종목시세` TR(무료 앱키) 또는 Seibro 파싱(Playwright 방식 확보) 또는 키움 ETF TR probe | ✅ top10 실확인 |
| ETF 순유입(설정/환매 기반) | 네이버 etfAnalysis `cumulativeNetInflowList` | 좌수 증감 자체 계산(KRX/운용사) | ✅ 필드 실확인(스키마 상세 미분석) |
| 순매수 상위 종목 | 네이버 `sise_deal_rank.naver` (외인/기관, 무키) | 키움 순위정보 TR(키 해결 후 교체 — 투자자 분류 상세) | ✅ 페이지 200 |
| 종목별 투자자 수급(직접분) | 키움 ka10059 (Phase 2-3) | 네이버 종목 투자자별 페이지 | 키움 키 대기 |

### 한계·주의

- **ETF 유통시장 순매수 ≠ 구성종목 실매수**: 유통시장 손바뀜만으로는 바스켓 매수가 없고, LP가
  선물로 헤지할 수도 있음 → 유통 순매수 기반(1차)과 순유입 기반(2차)을 **병기**하고 차이를 표시
- 상위 10개 비중으로 시작(대형 ETF는 top10이 비중 50~60% 커버) → 전체 구성은 KIS/Seibro로 정밀화
- 대상 ETF 유니버스(2026-07-18 개정): **etfTabCode 1/2/3/7(국내 시총식·업종테마·국내파생·혼합) 거래대금 상위 300개**.
  이름 기반 제외(레버리지/인버스 등)는 하지 않는다 — "보유 종목이 말하게 한다" 원칙.
  구 기준(tab 1,2 + 이름 필터 + 상위 100)은 실물 주식을 90%+ 보유하는 단일종목 레버리지
  (KODEX SK하이닉스단일종목레버리지 = 거래대금 전체 1위)까지 배제해 via_etf_net을 심각하게
  과소집계했다. 해외주식(4)/원자재(5)/채권(6)만 후보에서 제외
- **인버스/선물형은 look-through 기여 0이 정상**: top10이 현금·선물뿐이라 etf_holdings에
  행이 안 생기고(주식코드 있는 행만 적재) 자연 탈락한다. 이들의 자금 유입 자체는 추후
  '파생형 ETF 자금' 지표로 별도 표시(§6 3.5-4)
- 알려진 한계: (a) 일부 채권혼합형(예: RISE 삼성전자SK하이닉스채권혼합50)은 주식 행에
  비중이 "-"로 와서 계산 불가 → 제외됨. (b) 파생형 ETF가 다른 ETF를 보유하는 경우
  (KODEX 레버리지 → KODEX 200 20.86%) **1단계 재귀 분해로 해결(2026-07-18)** —
  그 보유를 최종 목적지로 두지 않고 내부 ETF 자신의 구성종목까지 한 번 더
  분해한다(collectors/flow_path.py compute_flow_path). **2단계 이상은 드롭**
  (무한 재귀 방지, collect_log message에 드롭 건수 기록) — 실무상 관측된 체인은
  1단계뿐이라 영향 미미. 최종 flow_path 행에는 어떤 경우에도 ETF 코드가 남지
  않는다(코드 자신이 ETF면 결과에서 제외)
- 비중은 T-1 PDF 기준 — 리밸런싱 당일 오차 존재

### 스키마 추가

| 테이블 | PK | 컬럼 |
|---|---|---|
| `etf_holdings` | (etf_code, date, stock_code) | weight, shares — 일별 구성 스냅샷 |
| `etf_stats` | (code, date) | nav, aum, net_inflow — 순유입 시계열 |
| `flow_rank` | (date, investor, rank) | code, net_value, is_etf — 순매수 상위 스냅샷 |
| `flow_path` | (code, date) | direct_net, via_etf_net, top_etfs JSONB — 배치 계산 캐시 |

## 4.6 시황·자금 집중 대시보드 (2026-07-18 추가)

**요구 (사용자)**: ① 매수+매도 합쳐 **총 거래대금이 큰 종목**(돈이 모이는 곳)을 봐야 하고
② 돈이 몰린 종목이 결국 **올랐는지 내렸는지**, ③ **코스피/코스닥 어느 시장**인지,
④ ETF 경유 수급은 **매수세와 매도세 중 어디가 쌘지**, ⑤ 시장 전체로도 매수세 vs 매도세,
⑥ 시황 분위기 — **전체 종목 중 오른/내린 개수**, ⑦ **업종·테마별 강약을 박스차트(트리맵)**로.

### 구성 (전부 무키 네이버 소스로 가능 — 2026-07-18 1차 검증)

| # | 화면 | 데이터 | 소스 |
|---|---|---|---|
| 3.6-1 | **거래대금 상위 표** — 시장 배지(코스피/코스닥) + ETF 배지 + **등락률(빨/파)** + 거래대금·회전율 | `value_rank` (date, market, rank) — code/name/value/change_rate/is_etf 신설. 겸사겸사 `flow_rank`에도 market 컬럼 추가(수급 상위 표의 시장 구분 — 요구 ③) | 네이버 거래대금 상위 (PC sise 계열 vs 모바일 랭킹 API — 구현 시 실확정) |
| 3.6-2 | **등락 종목수(breadth) 배지** — "코스피 512↑ 40— 380↓" + 등락 비율 미니 막대. 장중은 짧은 캐시 프록시 | `market_breadth` (기존 §3.5 테이블) — 네이버를 임시 소스로 선(先)구현, 키움 키 해결 시 ka20001로 교체(1.5-3과 통합) | 네이버 시장 요약 (후보 복수 — 구현 시 실확정. 최후 폴백: 전 종목 리스트 카운트) |
| 3.6-3 | **업종·테마 트리맵** — 크기=거래대금(시총 토글), 색=등락률 연속 스케일(빨강↔파랑, 한국 관행) | `group_snapshot` (date, type[upjong/theme], name) — change_rate/value/market_sum 신설 | 네이버 sise_group (업종 79·테마 266개 실확인) |
| 3.6-4 | **수급 방향 종합** — (a) ETF 경유 **유출(음수) 상위** 병기 + ETF별 설정(+)/환매(−) 방향 배지, (b) ETF별 외인/기관 매수·매도 크기 비교(flow_rank buy vs sell), (c) 시장 종합 **매수세/매도세 게이지**: 등락 비율 + 외인·기관 순매수 합 + ETF 순유입 합 가중 → -100~+100 | flow_path(음수 포함 — 이미 계산됨, UI만), flow_rank, etf_stats, market_breadth 조합 — 신규 테이블 불필요 | 기존 적재분 |

### 한계·주의

- 네이버 랭킹은 상위 N만 제공 → "시장 전체" 순매수 합계는 근사치. 정밀값은 market_flow
  (KRX 로그인 또는 KIS `FHPTJ04040000`) 확보 후 게이지 입력을 교체
- 개인 투자자 수급은 랭킹 소스에 없음 — 근사로 개인 ≈ −(외인+기관) 표기, 정밀화는 키움/KIS
- 게이지·트리맵 모두 "근사/일별 스냅샷"임을 UI에 명시

## 5. 아키텍처

기존 구조(FastAPI + React/recharts)를 그대로 확장한다. KRX 클라이언트는 시세용으로 유지.

### 5.1 디렉터리 구조

```
docker-compose.yml        timescale/timescaledb:latest-pg16 (포트 5433, 볼륨 pgdata)
backend/
  app/
    main.py               FastAPI 앱 생성, 라우터 등록, lifespan에서 스케줄러 기동
    config.py             pydantic-settings — .env 로드 (DATABASE_URL, 각종 API 키)
    db.py                 SQLAlchemy 2.0 async engine + session, Base
    models.py             ORM 모델 (§5.2 스키마)
    routers/
      markets.py          /api/markets/*
      stocks.py           /api/stocks/*
      etf.py              /api/etf/*
      macro.py            /api/macro/*
      admin.py            /api/admin/* (배치 수동 트리거, 수집 상태)
    clients/
      kiwoom.py           키움 REST (토큰 24h 캐시, token-bucket rate limiter, TR 호출 공통 래퍼)
      kis.py              한국투자증권 REST (토큰 캐시, 시장/선물 수급 TR)
      ecos.py             한국은행 ECOS (환율)
      commodities.py      yfinance 호출 + 실패 시 FRED CSV 자동 폴백 (유가)
      kofia.py            KOFIA freesis POST 파싱 — 예탁금·신용융자·대차잔고 (§3.5)
      krx.py              기존 KRX 시세 (유지)
    collectors/
      scheduler.py        APScheduler AsyncIOScheduler — 평일 18:00 KST 일별 배치
      base.py             공통: 수집 → upsert → collect_log 기록, 재시도(3회, 지수 백오프)
      market_flow.py      시장별 투자자 순매수 (KIS/pykrx)
      stock_flow.py       관심종목별 투자자 수급 + 프로그램 매매 (키움)
      ohlcv.py            지수/종목 일봉 (키움 차트 TR)
      macro.py            환율(ECOS) + 유가(commodities) + 시장자금·대차잔고(kofia)
      breadth.py          등락 종목수 일별 확정치 (키움 ka20001, 장마감 후)
    quant/
      indicators.py       누적순매수, OBV, N일 연속 순매수, 이동평균 (pandas)
      whale_score.py      §4 시그널 → -100~+100 스코어 + 근거 목록(JSON)
  scripts/
    backfill.py           과거 N년 시계열 초기 적재 (rate limit 준수 순차 실행)
    smoke_test.py         (기존 유지)
frontend/
  src/
    api.js                fetch 래퍼 (기존 확장)
    App.jsx               탭 네비게이션 (시장 / 종목 / ETF / 매크로)
    pages/
      MarketPage.jsx      코스피·코스닥·선물: 지수 **캔들 + 거래량 바**(lightweight-charts, CandleChart 재사용)
                          + 투자자별 순매수 막대(스택) + 누적 라인
                          + 등락 종목수(장중 실시간 + 일별) + 예탁금·신용융자·대차잔고 보조 차트
      StockPage.jsx       종목 검색 → 캔들 + 수급 오버레이 + WhaleGauge + 시그널 목록
      EtfPage.jsx         ETF 테이블(수익률·NAV·괴리율) → 클릭 시 StockPage 재사용
      MacroPage.jsx       USD/KRW, WTI, 브렌트 라인차트 (기간 선택 공유)
    components/
      CandleChart.jsx     lightweight-charts — 캔들 + 거래량 + 누적순매수 오버레이 라인
      FlowChart.jsx       recharts — 투자자별 순매수 막대/누적 라인 (시장·종목 공용)
      WhaleGauge.jsx      매집/분산 게이지 (-100~+100) + 근거 배지
      PeriodPicker.jsx    1M/3M/6M/1Y/3Y 기간 선택 (전 차트 공용)
```

### 5.2 DB 스키마 (PostgreSQL, 전부 날짜 기준 시계열)

공통 원칙: 금액 단위는 백만 원 `BIGINT`, 날짜는 `DATE`, upsert는 `ON CONFLICT DO UPDATE`.

| 테이블 | PK | 컬럼 |
|---|---|---|
| `stocks` | code | name, market(KOSPI/KOSDAQ), is_etf, updated_at — 종목 마스터 |
| `index_ohlcv` | (market, date) | open, high, low, close, volume, value — market: kospi/kosdaq/k200_futures |
| `stock_ohlcv` | (code, date) | open, high, low, close, volume, value |
| `market_flow` | (market, date, investor) | net_value, net_volume — investor: 개인/외국인/기관계/금융투자/보험/투신/사모/은행/기타금융/연기금/기타법인/기타외국인 (KIS 3분류 + pykrx 13분류 겸용, 소스 컬럼으로 구분) |
| `stock_flow` | (code, date, investor) | net_value, net_volume — 키움 ka10059 (개인/외인/기관 세부) |
| `program_trade` | (code, date) | arb_net, non_arb_net, total_net — 키움 ka90013 |
| `macro_series` | (series, date) | value — series: usdkrw/wti/brent/investor_deposit/credit_loan_*/lending_balance, source 컬럼(ecos/yfinance/fred/kofia) |
| `market_breadth` | (market, date) | adv, dec, flat, limit_up, limit_down — 키움 ka20001 일별 확정치 |
| `whale_score` | (code, date) | score SMALLINT, signals JSONB — 재계산 가능하므로 캐시 성격 |
| `watchlist` | code | added_at — 일별 수집 대상 종목 |
| `collect_log` | (job, target_date) | status(ok/fail), rows, message, ran_at — 배치 모니터링·중복 방지 |

TimescaleDB 전환점: `stock_ohlcv`·`stock_flow`가 수백만 행을 넘거나 분봉을 쌓기 시작하면
`create_hypertable('stock_ohlcv', 'date')` 적용 (스키마 변경 불필요).

**배포**: GitHub Pages 정적 스냅샷(CI에서 일일 수집→JSON→빌드, `.github/workflows/deploy-pages.yml`,
`backend/scripts/export_static.py`) — https://changsik00.github.io/stock/ . 실시간/종목 검색 등
DB 상시 접근이 필요한 동적 기능은 대상 밖이며 추후 실서버가 필요하다.

### 5.3 백엔드 API 계약

| 엔드포인트 | 응답 요지 |
|---|---|
| `GET /api/markets/{market}/series?days=90` | 지수 OHLCV + 투자자별 일별 순매수 (프런트 한 화면 = 요청 1개) |
| `GET /api/stocks/search?q=삼성` | code/name/market/is_etf 목록 (DB `stocks` LIKE 검색) |
| `GET /api/stocks/{code}/series?days=180` | OHLCV + 투자자별 수급 + 프로그램 + 누적순매수 (한 번에) |
| `GET /api/stocks/{code}/whale` | 최신 score, signals[], 산출일 |
| `GET /api/etf/list` | ETF 목록 + 수익률/NAV (키움 ka40004, 15분 메모리 캐시) |
| `GET /api/macro/series?ids=usdkrw,wti,brent&days=365` | 매크로 라인차트용 시계열 묶음 (kofia 시리즈도 같은 엔드포인트로) |
| `GET /api/markets/{market}/breadth?days=90` | 일별 상승/하락/보합 종목수 시계열 |
| `GET /api/markets/{market}/breadth/live` | 장중 실시간 등락 현황 — 키움 ka20001 프록시, 60초 메모리 캐시 |
| `GET /api/watchlist` / `POST·DELETE /api/watchlist/{code}` | 수집 대상 관리 |
| `POST /api/admin/collect/{job}?date=` | 배치 수동 실행 (job: market_flow/stock_flow/ohlcv/macro) |
| `GET /api/admin/status` | collect_log 최근 상태 (수집 실패 감지용) |

에러 규약: 외부 API 실패는 502 + `{source, detail}` (기존 KRX 방식 유지), 데이터 없음은 빈 배열.

### 5.4 외부 클라이언트 공통 규칙

- **rate limiter**: 클라이언트별 token-bucket. 키움 기본 1 req/s (실측 후 상향), KIS 15 req/s(공식 20의 여유분), ECOS/FRED 제한 없음에 준함
- **토큰 관리**: 키움/KIS 접근토큰을 DB 또는 파일에 캐시, 만료 30분 전 자동 재발급. 발급 API 자체가 rate limit 대상(KIS 1건/초)이므로 절대 매 요청 발급 금지
- **재시도**: HTTP 429/5xx → 지수 백오프 3회. 최종 실패는 collect_log에 fail 기록하고 다음 잡 진행 (배치 전체 중단 금지)
- **환경변수**(.env): `DATABASE_URL`, `KIWOOM_APP_KEY/SECRET`, `KIS_APP_KEY/SECRET`, `ECOS_API_KEY`, 기존 `KRX_OPENAPI_KEY`

설계 원칙:

- **DB 캐싱 우선**: 모든 외부 API는 배치로 하루 1회(장마감 후 18시경) 수집해 PostgreSQL에
  적재. 프런트는 항상 DB만 조회 → rate limit·외부 장애로부터 격리, 과거 데이터 축적
- **PostgreSQL + 시계열 확장 대비**: 수급/시세 테이블은 `(종목코드, 날짜)` 복합키의
  시계열 구조로 설계. 데이터가 커지거나 분봉·실시간 틱을 쌓기 시작하면 **TimescaleDB
  확장**(하이퍼테이블·자동 파티셔닝·연속 집계)을 그대로 얹을 수 있음 — 스키마 변경 없이
  `create_hypertable()`만 적용하면 되도록 처음부터 날짜 컬럼 기준으로 테이블을 나눔.
  개발 환경은 Docker Compose로 `timescale/timescaledb` 이미지 사용 권장
- **온디맨드 보강**: 종목 검색처럼 미리 수집 못 하는 것만 실시간 API 호출 + 캐시
- **토큰/키 관리**: `.env`에 키움·KIS 앱키 저장(기존 `KRX_OPENAPI_KEY` 방식과 동일).
  토큰 24시간 자동 갱신 로직
- **차트**: 캔들·거래량·오버레이는 `lightweight-charts`(무료, TradingView제)가 recharts보다
  적합. 수급 막대/매크로 라인차트는 기존 recharts 유지
- **색상 규칙 (한국 증시 관행, 전 차트 공통)**: 전일 대비 **상승=빨간색, 하락=파란색**.
  캔들 양봉/음봉, 거래량 바, 등락 종목수, 순매수(+/-) 막대 등 등락을 표현하는 모든 요소에 적용

---

## 6. 단계별 로드맵 (작업 단위 = Sonnet 에이전트에 위임 가능한 자기완결 스펙)

> **진행 현황 (2026-07-17)**: Phase 1 다섯 작업 전부 코드 구현 완료(✅). 단 실제 백필
> 실행은 키 대기 — `.env`에 `ECOS_API_KEY`(환율), `KRX_ID/PW`(pykrx 시장 수급)가 아직
> 비어 있음. Phase 2-1(키움 클라이언트)도 구현·단위테스트 통과, **키움 앱키는 `.env`에
> 있으나 1.5-1 probe 결과 실전/모의 양쪽 호스트 모두 토큰 발급 단계에서
> `return_code=3`(8001: App Key/Secret Key 검증 실패)로 거부됨 — 재발급 또는 IP
> 등록 상태 확인 필요(`backend/app/clients/kiwoom.py` docstring 참고)**.
> 다음 착수 순서: **키움 앱키 재확인/재발급 → Phase 1.5-1 재실행 → 1.5(나머지) →
> 키 준비되는 대로 1-2/1-4 백필 → Phase 2-2**.

### Phase 0 — 사용자 준비물 (코딩과 무관, 병행 진행)
- [x] 키움 계좌 + openapi.kiwoom.com 서비스 신청 → 앱키 발급 완료 (`.env` 반영됨)
- [x] ~~ECOS 인증키 신청~~ — **불필요, 대체 소스 확정(2026-07-19)**: 환율은 무키 네이버
  marketIndex API 1차 + FRED DEXKOUS 폴백으로 전환(clients/naver_fx.py, §3). ECOS는
  키 확보 시 쓸 수 있는 정밀 소스 옵션으로만 유지(clients/ecos.py 보존)
- [x] ~~data.krx.co.kr 무료 회원가입 (KRX_ID/PW)~~ — **불필요, 대체 소스 확정(2026-07-19)**:
  시장 수급은 키움 `ka10051`(업종별투자자순매수, 종합 행 001_AL/101_AL, 13분류,
  과거 일자 조회 가능)로 전환 — KRX 로그인 의존 제거(§1 2026-07-19 갱신 참고).
  pykrx 경로(clients/pykrx_client.py)는 백업 소스로 보존
- [ ] (선물 수급용) KIS 계좌 + 앱키 — Phase 4 전까지만 결정하면 됨

### Phase 1 — 기반 골격 + 매크로 (API 키 없이도 개발·검증 가능한 것부터)

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 1-1 ✅ | 인프라 골격 | docker-compose(timescaledb), config.py, db.py, models.py(§5.2 전체), Alembic 마이그레이션, 라우터 뼈대 | `docker compose up` 후 `alembic upgrade head` 성공, `GET /api/admin/status` 200 |
| 1-2 ✅ | 매크로 수집 | naver_fx.py(네이버 1차→FRED DEXKOUS 폴백, 2026-07-19 ECOS 의존 제거) + commodities.py(yfinance→FRED 폴백) + collectors/macro.py + backfill(3년) | 환율 3년치(731건, source=naver) + WTI/브렌트 3년치 DB 적재 완료(2026-07-19) |
| 1-3 ✅ | 매크로 화면 | `GET /api/macro/series` + MacroPage + PeriodPicker | 브라우저에서 환율/유가 3개 라인차트 렌더 |
| 1-4 ✅ | 시장 수급 수집 | 키움 ka10051 기반 market_flow collector (source='kiwoom', 2026-07-19 pykrx→키움 교체 — KRX 로그인 불필요, pykrx 코드는 백업 보존) + 3년 backfill | 코스피/코스닥 13분류 일별 순매수 DB 적재 완료(2026-07-19) |
| 1-5 ✅ | 시장 화면 개편 | `GET /api/markets/{market}/series` + MarketPage (지수 라인 + 수급 스택 막대 + 누적 라인) | 기존 KRX 시세와 수급이 한 화면에 |

*(2026-07-19: 1-2/1-4의 "키 대기" 각주 해소 — 환율은 네이버, 시장 수급은 키움 ka10051로
대체 소스 확정 및 3년 백필 완료. ECOS/KRX 키는 더 이상 선행 조건이 아님, Phase 0 참고)*

### Phase 1.5 — 시장 체력 지표 (2026-07-17 추가) ★ 키움 앱키 재발급 대기로 블로킹

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 1.5-1 ✅ | 키움 probe 실측 | `scripts/kiwoom_probe.py` 실행 — TR URL 확정, rate limit 실측, **ka20001 응답에 등락 종목수 필드 존재 확정** (§3.5). **2026-07-19 실전 키로 완료**: ka10001/ka10059(`/api/dostk/stkinfo`), ka20001(`/api/dostk/sect`) 전부 200+return_code=0 실호출 확정. ka20001 필드(`rising/stdns/fall/upl/lst`)가 네이버 breadth와 완전 일치 확인. rate limit은 순간 버스트 한도 ~4(5번째부터 429), 클라이언트 기본값(1 req/s, burst 2)이 이보다 보수적이라 안전 — 변경 불필요 | 실측 결과를 kiwoom.py 주석/TR_RESOURCE_URL에 반영, 문서화 — **완료** |
| 1.5-2 ✅ | KOFIA 수집 | clients/kofia.py + macro 배치 편입 + 3년 backfill — 예탁금·신용융자·**대차잔고** | macro_series에 kofia 시리즈 3년치 적재, collect_log ok |
| 1.5-3 ✅* | breadth 수집·API | market_breadth 테이블(마이그레이션) + collectors/breadth.py(일별) + `/breadth`·`/breadth/live` | 일별 등락 종목수 적재 + 장중 live 호출 동작 — *네이버 임시 소스로 선구현(3.6-2), 키움 ka20001은 정밀화용(1.5-1 앱키 재발급 후 교체 예정)* |
| 1.5-4 ✅* | 화면 반영 | MarketPage에 등락 종목수(장중 배지 + 일별 시계열), 예탁금·신용융자·대차잔고 라인차트 | 시장 탭에서 "코스피 ○○○/△△△ 상승/하락" + 자금 차트 확인 — *자금·대차 차트 3종(MarketFundChart) 완료(2026-07-17), 등락 종목수 배지는 1.5-3 완료 후* |

의존성: 1.5-1이 1.5-3의 선행 (ka20001 필드 확정). 1.5-2는 독립 — 병렬 위임 가능.

### Phase 2 — 키움 연동 + 종목 분석 (키움 앱키 발급 후)

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 2-1 ✅* | 키움 클라이언트 | kiwoom.py: OAuth 토큰 캐시, rate limiter, TR 래퍼. **rate limit 실측 스크립트 포함** | 모의 키로 ka10001(종목정보) 호출 성공, 실측치 문서화 — *코드·단위테스트 완료, 실호출 검증은 1.5-1에서* |
| 2-2 | 종목 마스터/검색 | stocks 테이블 적재 + `GET /api/stocks/search` | "삼성" 검색 → 목록 반환 |
| 2-3 | 종목 수급 수집 | watchlist 종목의 ka10059(수급)·ka90013(프로그램)·차트 TR 일별 수집 + 1년 backfill | 워치리스트 종목 DB 적재 |
| 2-4 | 종목 화면 | StockPage: CandleChart(lightweight-charts, 캔들+거래량+누적순매수 오버레이) + FlowChart | 종목 검색→차트까지 동작 |

### Phase 3 — 주포 스코어 + ETF

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 3-1 | 지표 라이브러리 | indicators.py: N일 연속 순매수, 누적순매수, OBV, 거래량 z-score, 가격-수급 다이버전스 | pytest 단위 테스트 통과 |
| 3-2 | whale_score | §4의 6개 시그널 가중합 → -100~+100 + 근거 JSON. 일별 배치에 편입 | 워치리스트 전 종목 일별 스코어 산출 |
| 3-3 | 스코어 UI | WhaleGauge + 근거 배지 + 스코어 시계열 미니차트 | StockPage에 표시 |
| 3-4 | ETF | ka40004 목록 + EtfPage (수익률/NAV/괴리율 테이블 → 상세는 StockPage 재사용) | ETF 목록→차트 동작 |

### Phase 3.5 — 수급 경로 분석: ETF look-through (§4.5, 2026-07-18 추가)

무키 소스(네이버)로 시작 가능해 **Phase 2(키움 키)와 독립적으로 착수 가능**. 3.5-1/3.5-2는 병렬.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 3.5-1 | ETF 마스터·구성 수집 | 네이버 etfItemList(목록·AUM·NAV) + etfAnalysis(top10 비중·순유입) → stocks(is_etf)/etf_holdings/etf_stats 적재 (tab 1/2/3/7 거래대금 상위 300개 — §4.5 유니버스 개정 기준, 마이그레이션 포함). etfAnalysis의 net_inflow 스키마 상세 분석 포함 | 대상 ETF 구성·순유입 일별 적재, collect_log ok |
| 3.5-2 | 순매수 상위 수집·UI | 네이버 sise_deal_rank 파싱 → flow_rank 적재 + 시장 탭 "수급 상위" 테이블 (개별/ETF 배지, 외인/기관 탭) | 일별 상위 종목 테이블 렌더 |
| 3.5-2b | 매도·손바뀜 확장 | flow_rank에 side(buy/sell)·quantity 컬럼 추가(마이그레이션), 네이버 type=sell로 순매도 상위 수집, 랭킹 종목의 회전율(당일 거래대금÷시가총액 %) 부가 표시 — **정렬·판단은 금액이 기본, 거래량은 손바뀜 해석용 부가 지표** (순매수↑+손바뀜↓=조용한 매집 → §4 주포 시그널 재료) | 수급 상위 테이블에 매수/매도 토글 + 수량·회전율 컬럼 |
| 3.5-3 | look-through 계산·UI | flow_path 배치(직접 vs ETF 경유 분해, §4.5 방법론 1·2차 병기) + 종목 상세에 스택 차트·기여 ETF 목록 (StockPage 없는 동안은 수급 상위 테이블에서 클릭 시 모달/섹션으로) | 워치리스트+상위 종목의 경로 분해 값 산출·표시 |
| 3.5-4 | 정밀화 | 전체 구성종목(KIS `ETF 구성종목시세` TR 또는 Seibro) + 키움 순위 TR 교체 + Phase 2 연동(ka10059 직접 수급과 결합해 투자자별 경로 분해). **'파생형 ETF 자금' 지표 추가** — 주식 미보유(인버스/선물형) ETF의 순유입 합계를 별도 표시(look-through 기여 0인 자금 흐름의 가시화, §4.5 한계 절) | top10 대비 커버리지 개선 수치 보고 |

### Phase 3.6 — 시황·자금 집중 대시보드 (§4.6, 2026-07-18 추가) — 전부 무키, 즉시 착수 가능

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 3.6-1 ✅ | 거래대금 상위 | value_rank 테이블 + flow_rank.market 컬럼(마이그레이션 1개로), 네이버 거래대금 상위 수집(소스 실확정 포함), 표 UI(시장·ETF 배지, 등락률 색) | 코스피/코스닥 거래대금 상위 + 등락률이 한 표에 — *ValueRankTable + MarketPage 연동·실데이터 curl 확인 완료(2026-07-18)* |
| 3.6-2 ✅ | breadth(네이버 임시) | 상승/보합/하락/상한/하한 수집(소스 실확정) → market_breadth 적재 + 장중 프록시 + 시장 탭 상단 배지·비율 막대 | "코스피 N↑ M↓" 실데이터 표시 — *BreadthBadge + MarketPage 연동·실데이터 확인 완료(2026-07-18)* |
| 3.6-3 ✅ | 업종·테마 트리맵 | group_snapshot 테이블 + sise_group 수집(업종 79·테마 266) + recharts Treemap(크기=거래대금, 색=등락률 연속 빨↔파) | 업종/테마 토글 트리맵 렌더 — *GroupTreemap + MarketPage 연동, 업종 79·테마 266개 실데이터 확인 완료(2026-07-18)* |
| 3.6-4 ✅ | 수급 방향 종합 | ETF 경유 유출(음수) 상위 병기 + ETF 방향 배지(설정/환매) + ETF별 외인·기관 buy/sell 비교 + 시장 매수세/매도세 게이지(-100~+100, 근사 명시) | 시장 탭에서 매수세/매도세 한눈에 — *flow-path?direction=out/in(하위호환) + FlowPathTable 유입/유출 토글 + ETF 설정/환매 dot 배지 + app/sentiment.py 순수 계산부(단위테스트) + GET /api/markets/sentiment + SentimentGauge 완료(2026-07-18). (b) ETF별 buy/sell 비교는 기존 FlowRankTable(투자자·side 토글 + is_etf 배지, 3.5-2b)로 이미 충족* |

의존성: 3.6-1·3.6-2·3.6-3 상호 독립(병렬 위임 가능). 3.6-4는 3.6-2 이후.
마이그레이션(신규 테이블 2 + flow_rank.market)은 병렬 충돌 방지 위해 착수 전 메인 세션이 일괄 수행.

### Phase 3.7 — 대시보드 재구성 + 검색 + 장중 잠정치 (2026-07-19 추가, 사용자 확정)

원칙: **첫 화면은 숫자 요약 한 판** (장황한 정보·차트·긴 리스트는 뒤로). 새 '대시보드' 탭을
기본 화면으로 신설(기존 시장 탭은 상세 뷰로 보존), 트리맵은 첫 화면 유지(컴팩트).
실시간(장중)은 일단 로컬 전용 — github.io는 일별 스냅샷 유지, VPS는 추후 결정.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 3.7-1 | 대시보드 탭 | DashboardPage: KPI 타일(지수 3종·게이지·등락·예탁금·대차잔고·ETF순유입, 전일비 화살표) + 컴팩트 트리맵 + TOP5 요약 3종(수급/거래대금/ETF경유). 타일·행 클릭 → 차트/전체 리스트(100+) 모달. 기본 탭 전환 | 첫 화면 무스크롤 요약 + 모달 동작 |
| 3.7-2 | 종목 검색·미니 상세 | `GET /api/stocks/search`(마스터 4,299 LIKE) + 자동완성 검색바 + 종목 모달: 캔들(네이버 fchart 종목 일봉) + 투자자별 수급(키움 ka10059 온디맨드+캐시) | 검색→모달에서 캔들+수급 |
| 3.7-3 ✅* | 장중 잠정 수급 | `GET /api/markets/flow/live` 60초 캐시 프록시 → 대시보드 수급 KPI에 '장중 잠정' 배지, 마감 후 확정치 전환 | 장중 실시간 수급 숫자 (로컬) — *2026-07-18 완료. **ka10063→ka10051 소스 전환**: 실호출 검증 결과 ka10063(장중투자자별매매)/ka10066(장마감후투자자별매매)은 시장 합계 1행이 아니라 종목별 배열(코스피 최대 1,330종목)이라 시장 전체 순매수를 얻으려면 투자자 카테고리마다 전 종목 페이지네이션 합산이 필요(비용 큼, 상세 근거는 `backend/app/clients/kiwoom.py` 모듈 docstring "ka10063/ka10066 장중 잠정 수급 probe" 절). 대신 이미 검증된 `ka10051`(§6 1-4 배치 소스)을 `base_dt=오늘`로 재사용 — 시장당 1콜로 끝나고 ka10066 풀페이지네이션 합산과 오차 0.1% 이내로 일치함을 교차검증했다. 단, 주말 조사라 ka10051이 실제 "장중"에 분 단위로 갱신되는지(vs 장마감 후에만 최신값 반영)는 직접 확인 못 함 — **평일 장중 재검증은 사용자 몫**. ka10063/ka10066 편의 메서드(`intraday_investor_trading`/`after_hours_investor_trading`)는 종목별 스크리닝용으로 kiwoom.py에 추가해 둠. `GET /api/markets/flow/live`는 라이브 실패 시 market_flow DB 최신 확정치로 폴백(`provisional: false`), `market_closed`는 KST 15:30 이후 여부로 단순 판정. DashboardPage는 60초 setInterval 폴링(정적 배포는 시도 안 함), 장중엔 값+"장중 잠정" 주황 배지, 그 외엔 기존 확정치+"확정·날짜" 라벨로 자동 전환 |

### Phase 4.5 — 외인 양손 보기: 현선물 포지션·베이시스·파생ETF (2026-07-19 사용자 확정)

배경: 유튜브 왝더독 영상 검토 결과 "서사(의도된 함정)는 과장, 지표는 표준" — 함정
탐지기가 아닌 **중립적 상태 계기판**으로 구현. 시그널 명칭도 "현선 괴리 주의" 등
중립 표현. 데이터 축적 후 이벤트 스터디로 신호 유효성을 자체 검증(주장 신봉 금지).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 4.5-1 | 파생ETF 방향성 게이지 | 레버리지/인버스 ETF 순유입·거래대금을 배수 부호로 합산 → "개인 방향성 베팅" 지표 + LP 헤지 수요 추정(AUM변화×배수). 기존 etf_stats 데이터 활용 — 즉시 가능 | /api/etf/derivative-flow + 카드 컴포넌트 |
| 4.5-2 | 외인 선물 수급 | K200 선물 투자자별 순매수 — 소스: ①네이버 선물 투자자 동향 실확정 → ②KRX 파생 통계 파싱 → ③KIS. market_flow(market='k200_futures') 적재 + 가능한 만큼 백필 | 외인 선물 순매수 일별 시계열 |
| 4.5-3 | KOSPI200·베이시스 | KPI200 지수 수집(index_ohlcv market='kospi200', 네이버 검증됨) → 베이시스 = 선물종가−KPI200, 백워데이션 감지 API | 베이시스 시계열 + 상태 플래그 |
| 4.5-4 | 프로그램 매매 | 키움 ka90010(일자별 추이) 실측 → 차익/비차익 순매수 적재(macro_series 재사용) + 백필 | 프로그램 차익 순매수 시계열 |
| 4.5-5 ✅ | 외인 양손 카드·시그널 | 대시보드 카드: 외인 현물 vs 선물 방향 나란히 + 개인 파생ETF 베팅 + 베이시스·만기 D-n(둘째 목요일/네마녀 계산). 방향 대치·백워데이션 시 중립 경고 배지 | 카드 렌더 + 시그널 동작 — **완료(2026-07-19)**: main.py에 basis 라우터 등록 + admin.py program_flow import 배선. 백엔드 종합 API는 신설하지 않고(중복 판단) 프런트(DashboardPage.jsx)가 기존 4개 API(markets/{market}/series futures 포함, markets/basis, etf/derivative-flow, macro/series prog_arb_*)를 조합 — 이미 fetch 중이던 marketData.futures/flowInvestorSummary·flowLiveSummary를 재사용해 중복 호출 없음. "투자자별 수급 요약" 바로 아래 "외인 양손·현선물" 섹션(6개 타일: 외인 현물/선물/개인 방향성 파생ETF(EtfDirectionCard 재사용, 모달)/베이시스/프로그램 차익 순매수/다음 만기) + 시그널 배지(현·선 방향 상이=주황, 백워데이션=파랑, 만기 D-3 이내=주황) + 상세 모달(ForeignPositionChart.jsx, recharts 2선 순매수+베이시스 보조축 오버레이, 기간선택). 실데이터로 "현·선 방향 상이" 배지 실제 발동 확인(2026-07-16 기준 외인 현물 -243.1억원 vs 선물 +7,014.0억원 — 선물 수치는 §4.5-5 작업 지시가 인용한 실사례와 정확히 일치, 현물 수치는 인용값(-1.37조)과 달랐으나 부호 대치라는 정성적 패턴은 동일하게 재현됨). export_static.py에 basis.json/derivative-flow.json 덤프 + macro.json에 prog_arb_*/prog_nonarb_* 추가, api.js에 STATIC_DATA 분기 포함 fetchBasis/fetchDerivativeFlow 추가, 정적 빌드로 라이브와 동일 값 재확인. deploy-pages.yml에 backfill_futures_flow(네이버, IP 제약 없음)·backfill_program_flow(키움, IP 제약 warning 코멘트) 스텝 추가. 검증: pytest 229 passed, oxlint 신규 경고 0, npm run build(라이브/정적 둘 다) 통과, Playwright로 라이브+정적 양쪽에서 대시보드 섹션·시그널 배지·상세 모달·파생ETF 모달·다크 모드 스크린샷 확인(콘솔 에러 0)

의존성: 4.5-1~4는 상호 독립(병렬), 4.5-5는 통합 단계. §4 주포 스코어의 재료로 연결.

### Phase 4.6 — 가이드 툴팁 + 일일 자동 진단 (2026-07-19 사용자 요청, 계획 승인 대기)

목표: ① 초보도 각 타일을 읽을 수 있게 화면 안 가이드, ② "숏커버 국면" 같은 해석을
사람이 아니라 **추이 분석 규칙이 매일 자동 생성**, ③ 서버(일별 배치+CI)가 매일 수행.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 4.6-1 | 가이드 툴팁 | 각 KPI 타일·섹션에 ⓘ 툴팁(무엇/읽는 법/색 의미 — frontend/src/guides.js 상수로 중앙 관리) + 헤더 ? 버튼 → "대시보드 읽는 법" 모달(30초 루틴 포함) | 전 타일 툴팁 + 가이드 모달 |
| 4.6-2 | 진단 엔진 | **규칙 기반**(LLM 아님 — 결정적·무비용) `app/quant/diagnosis.py`: 최근 N일 추이로 태그·문장 생성. 규칙 예: 외인 선물 연속 매수/매도·급반전, 현선 방향 상이 지속일수, 베이시스 추세·백워데이션 전환, 대차잔고 급감(숏커버 정합), 개인 파생ETF 쏠림 z-score, 프로그램 차익 누적, 만기 D-3. 산출 = 태그 목록 + 근거 수치 + 템플릿 한글 요약("외인이 하락 베팅을 거두는 흐름 — 선물 2일 연속 매수, 대차잔고 -10.3조"). 신규 테이블 `daily_diagnosis`(date PK, tags/inputs JSONB, summary) — 이력 축적(추후 이벤트 스터디 원료) | 오늘 데이터로 진단 1건 생성·저장, 규칙 단위테스트 |
| 4.6-3 | 진단 카드 | 대시보드 최상단 "오늘의 진단" 카드 — 태그 배지 + 요약 2~3줄 + 근거. 클릭 → 진단 이력 타임라인 모달. "참고용·규칙 기반" 라벨 명시 | 카드·이력 모달 렌더 |
| 4.6-4 | 서버 일일 루틴 | collectors REGISTRY에 diagnosis 잡 편입 — **모든 수집 후 실행 보장**(스케줄러 실행 순서 확인·조정). CI(평일 18:30)에도 편입 → github.io 배포본에도 그날 진단 포함. 로컬 스케줄러(ENABLE_SCHEDULER=1)로도 동일 | 배치 1회 실행 시 수집→진단→정적 덤프까지 자동 |

의존성: 4.6-1 독립(병렬). 4.6-2 → 4.6-3·4.6-4. 알림(텔레그램 등)은 Phase 4 항목으로 유지.

### Phase 4.7 — 3단 갱신 주기 (2026-07-20 사용자 확정)

배경: §4.6-4/4.5-5까지 60초 능동 갱신은 등락종목수·수급잠정·관심순위 3종뿐이었다.
"대시보드 전체가 처리돼야 하지 않냐"는 지적에 "무조건 1분 통일"은 기각 —
소스 자체가 하루 1회 확정인 데이터(ETF 순유입/파생ETF, KOFIA 3종, 유가)는
아무리 자주 조회해도 값이 안 바뀌고, 유가(yfinance)는 과요청 시 재차단 위험까지
있어 오히려 해롭다. 대신 **소스별 실제 갱신 가능 여부를 실측**해 3단으로 나눈다.

| 티어 | 확정 대상 | 조건부 대상(장중 실측 필요) |
|---|---|---|
| 1분 (유지) | 등락종목수·수급잠정(ka10051)·관심순위(ka00198) | 환율(네이버, FX는 상시 변동) — 이번 세션 실측 범위 밖(아래 5개 소스만 지시됨), 별도 실측 필요 |
| 5~10분 (신규) | — | 거래대금 상위·수급 상위(flow_rank)·업종테마 트리맵(group_snapshot)·베이시스/K200선물·외인선물수급 — 네이버 소스가 장중 갱신되는지 확인 후 편입 여부·주기 확정 |
| 1일 고정 (변경 금지) | ETF 순유입·파생ETF 방향성·KOFIA 3종(예탁금/신용융자/대차잔고)·WTI·브렌트(yfinance 재차단 리스크) | — |

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 4.7-1 | 장중 실측 | 조건부 대상 소스를 실제 장중(2026-07-20 월요일)에 5~10분 간격으로 재호출해 값이 바뀌는지 확인 — 바뀌면 티어 편입, 안 바뀌면(일별 확정치임이 실증되면) 1일 고정으로 재분류하고 근거를 PLAN에 기록 | ✅ 완료 — 아래 §4.7-1 실측 결과 표 |
| 4.7-2 | 3단 스케줄러 | collectors/live_refresh.py를 확장(또는 새 인터벌 잡 추가) — 1분 잡은 기존 그대로, 5~10분 잡을 별도 IntervalTrigger로 추가(장중만). market_flow/futures_flow/basis/value_rank/flow_rank/group_snapshot의 "장중 온디맨드" 캐시 워밍 함수 필요(기존 EOD 배치와 별개 — DB에는 안 쓰고 메모리 캐시만, §3.5 원칙과 동일) | ✅ 완료 — `live_refresh_extra` 7분 인터벌 잡, 4개 소스만 편입(아래 §4.7-2 참고) |
| 4.7-3 | 프런트 반영 | 대시보드의 해당 섹션에 폴링 주기 배지(예: "5분 갱신") 표시, setInterval 주기 조정 | ✅ 완료 — "7분 갱신" 배지 4개 섹션, Playwright 스크린샷 확인 |

#### §4.7-1 장중 실측 결과 (2026-07-20 월요일, 09:22~09:47 KST, 코드 변경 없이 소스 직접 재호출)

방법: `clients/naver_value_rank.py`·`clients/naver_rank.py`·`clients/naver_group.py`·`clients/naver_index.py`·
`clients/naver_futures_flow.py`를 백엔드 컨테이너 안에서 직접 호출하는 스크립트(`scripts/_measure_live_refresh.py`,
측정 완료 후 삭제)로 09:22:18, 09:22:48, 09:47:48 KST 3회(약 25분 간격) 재호출 + 구현 중 라이브
엔드포인트(`/api/markets/basis/live` 등)로 09:29~09:39 KST 사이 추가 스팟 체크. 시장 개장(09:00) 직후부터
측정해 장 초반에도 이미 갱신되는지까지 확인했다.

| 소스 | 09:22 KST | 09:47 KST(+25분) | 판정 |
|---|---|---|---|
| **거래대금 상위** (naver_value_rank, quantTop 누적거래대금) | KODEX 200선물인버스2X `accumulatedTradingValueRaw`=231,125,000,000원 | 같은 종목 308,769,000,000원 (+33.6%) | **장중 갱신 확인** — 당일 누적 체결대금이라 시간이 지날수록 단조 증가, 값이 뚜렷하게 바뀜 |
| **수급 상위** (naver_rank, sise_deal_rank_iframe) | "최근 2거래일" = 2026-07-15/07-16 (blocks) | 동일하게 2026-07-15/07-16 — **금요일(07-17)도, 오늘(07-20)도 전혀 반영 안 됨** | **미갱신** — 09:31 KST 스팟 체크(직접 재호출)에서도 동일, `flow_rank` DB 테이블의 실제 최신 적재 날짜도 2026-07-16으로 일치(psql 확인) — 우연한 샘플링이 아니라 소스 자체가 최소 2영업일 이상 지연 발행. 5~10분 재조회는 무의미 |
| **업종·테마** (naver_group, sise_group.naver 목록) | 업종 상위: 가정용품 +1.20%, 전자장비와기기 +1.12%, 에너지장비및서비스 +0.54% | 전자장비와기기 +2.13%(1위로 교체), 석유와가스 +1.95%(신규 진입), 가정용품 +1.18%, 카드 +0.74% | **장중 갱신 확인** — 순위·수치 모두 유의미하게 변함(그룹 상세 거래대금 합산은 그룹당 345회 호출·2~3분이 걸려 라이브 대상에서 제외, 목록의 등락률만 편입) |
| **베이시스/K200선물·KOSPI200현물** (naver_index fchart "오늘" 봉) | 선물종가 1049.85(고 1051.4/저 1033.1), 현물종가 1075.96 | 선물종가 1084.0(고 1090.35), 현물종가 1073.19 | **장중 갱신 확인** — 당일 봉이 체결마다 갱신되는 진짜 장중 캔들(고가·종가 모두 상승) |
| **외인 선물 수급** (naver_futures_flow, m.stock trend bizdate=오늘) | 개인 -3,520억/외국인 -3,960억/기관계 4,410억(억원, 09:22 시점 누적) | 개인 -1조6,110억/외국인 6,300억/기관계 1조7,030억 | **장중 갱신 확인** — 당일 누적 순매수치가 25분 만에 방향까지 바뀔 정도로 크게 갱신됨(개장 초반이라 변동성이 특히 컸다) |

**최종 3단 분류 확정** (계획 대비 달라진 점: "수급 상위·flow_rank"는 5~10분 후보였으나 실측 결과 제외):

| 티어 | 확정 |
|---|---|
| 1분 (기존 유지, 변경 없음) | 등락종목수·수급잠정(ka10051)·관심순위(ka00198) |
| **5~10분(7분 채택)** | 거래대금 상위(value-rank) · 업종/테마 등락률(groups, 거래대금 합산 제외) · 베이시스/K200선물(basis) · 외인 선물수급(futures-flow) — 4종 |
| 1일 고정 (기존 + 신규 편입) | ETF 순유입·파생ETF 방향성·KOFIA 3종·WTI·브렌트(기존) + **수급 상위/flow_rank(신규)** — 소스가 2영업일+ 지연 발행이라 몇 분 간격 재조회가 무의미, 기존 일별 배치(collectors/flow_rank.py)만 유지 |
| 미검증 | 환율(네이버) — 이번 세션 지시 범위 밖, §4.7-1 표의 5개 소스만 실측 대상이었음 |

7분을 채택한 근거: 4개 확정 소스 모두 25분 창 안에서 이미 뚜렷이 바뀌었고(값이 갱신되기까지 최소 몇 분이면 충분해 보임), value-rank/live 1회 호출이 코스피+코스닥 전량 순회로 15~30초가 걸려(§4.7-2 참고) 너무 촘촘한 주기는 서버 부담 대비 이득이 작다 — 5~10분 범위의 중간값인 7분으로 결정.

#### §4.7-2 구현 — 신규 API·주기

`collectors/live_refresh.py`에 `live_refresh_extra`(7분 IntervalTrigger, 장중만)를 기존 `live_refresh`(60초)와
독립적으로 추가. 신규 라이브 엔드포인트(전부 DB에 안 쓰는 메모리 캐시, §3.5 원칙, TTL=420초):

- `GET /api/markets/value-rank/live` (routers/flow_rank.py)
- `GET /api/markets/basis/live` (routers/basis.py)
- `GET /api/groups/live?type=upjong|theme` (routers/groups.py) — 등락률만, 거래대금 합산 없음
- `GET /api/markets/futures-flow/live` (routers/markets.py)

`flow-rank/live`는 실측 근거로 **추가하지 않았다** — EOD `GET /api/markets/flow-rank`만 유지.

**부수 발견/수정(장 마감 게이트 버그)**: 구현 중 기존 60초 라이브 3종(`breadth/live`·`flow/live`·`attention`)이
`market_closed`를 응답 메타데이터로만 쓰고 실제로는 장 마감 여부와 무관하게 항상 외부 API(키움/네이버)를
먼저 호출하던 버그를 발견해 함께 수정했다 — 이제 캐시 미스 시점에 장 마감이면 외부 호출을 아예 하지 않고
DB 확정치(breadth/flow) 또는 마지막 성공 캐시(attention, DB 저장이 없어)로 즉시 응답한다
(`provisional: false`/`market_closed: true`). 신규 5~10분 티어 4종도 처음부터 이 게이트를 내장했다(DB
폴백이 없어 마지막 캐시 재사용 또는 빈 값 + `market_closed: true`). 장 마감 유닛테스트로 외부 클라이언트
호출 없음을 assert하는 테스트를 추가했다(`test_markets_breadth_router.py`·`test_markets_flow_live_router.py`·
`test_markets_attention_router.py`의 신규 케이스 + 신규 4개 라이브 엔드포인트 테스트 파일 각각).

#### §4.7-3 프런트 반영

DashboardPage.jsx에 `EXTRA_LIVE_POLL_MS = 420_000`(7분) 상수 + 4개 폴링 `useEffect`(value-rank/groups/basis/
futures-flow, 전부 `STATIC_DATA`일 때는 폴링하지 않음 — 로컬 전용 기능). "거래대금 상위" TOP5 카드와
"업종·테마 강약" 트리맵은 라이브 응답으로 완전히 대체(트리맵은 박스 크기(value)는 EOD 그대로 두고
색(change_rate)만 이름 기준 병합), "외인 선물(K200)"·"베이시스" KPI 타일은 표시값만 라이브로 오버레이하고
시그널 판정(현·선 방향 상이/백워데이션 배지)은 EOD 데이터 기준을 그대로 유지(판정 로직 안정성 우선).
배지 문구: "7분 갱신 · 장중"(거래대금 상위·외인 선물), "콘탱고/백워데이션 · 7분 갱신"(베이시스), "박스 크기 =
일별 거래대금 · 색(등락률) 7분 갱신 · 장중"(트리맵). Playwright로 렌더 확인.

#### §4.7-4 "수급 상위" 키움 TR 대체 재검토 — 재차 미채택 (2026-07-21 화요일 장중 재확인)

배경: 사용자가 "수급 상위" 카드가 항상 어제/그제 값만 보인다고 반복 지적(§4.7-1의
naver_rank 2영업일+ 지연 문제 재확인) — 다른 라이브 카드(관심순위 등)처럼 키움 TR로
대체 가능한지 다시 조사. GitHub `younghwan91/kiwoom-rest-api`의 `domestic/ranking.py`
(`/api/dostk/rkinfo`)에서 후보 2개(`ka10065` 장중투자자별매매상위요청,
`ka90009` 외국인기관매매상위요청)를 찾아 실전 키로 직접 실호출.

**실측 결과**: `ka10065`는 응답(`opmr_invsr_trde_upper`)에 금액 필드가 없고 정렬
기준도 수량이라 "외국인 순매수 상위"(금액 기준) 카드 의미와 맞지 않아 부적합
판정(실호출 1위가 시가총액 작은 흥아해운). `ka90009`는 응답(`frgnr_orgn_trde_upper`)
필드/설계는 이상적이었다 — 외국인·기관 순매도/순매수 4개 랭킹이 병렬 컬럼으로
와서 기존 flow-rank의 investor x side 2x2 토글에 정확히 대응되고 단위(백만원)도
동일. 하지만 **장중 갱신 실측에서 탈락**: 2026-07-21 09:44~09:52 KST 구간에 90초
간격 5회씩 두 차례(총 10개 관측치, 12분+) 반복 호출했지만 상위 3종목의 값(SK하이닉스
42264/삼성전자 35624/KODEX 200 11619, 백만원)이 **단 한 번도 바뀌지 않았다** — 같은
시간대 대조군으로 `GET /api/markets/attention`(ka00198, 이미 라이브로 검증된 소스)을
75초 간격으로 재호출하면 상위 3종목 등락률이 실제로 변했으므로(장이 멈춰서가
아니라는 확인), ka90009 자체가 장중 실시간 갱신을 하지 않는 소스로 최종 판정.
`date` 파라미터도 오늘/어제/생략 세 경우 응답이 완전히 동일해 무시됨을 확인 —
임의 과거일 조회도 안 되고 실시간 갱신도 안 되는 애매한 소스(EOD 대체도, 라이브
대체도 아님).

**결론**: 두 TR 모두 부적합 — §4.7-1의 "**수급 상위/flow_rank는 1일 고정**" 분류를
그대로 유지한다. `clients/kiwoom.py`에 두 TR을 `TR_RESOURCE_URL`에 등록하고
`foreign_institution_trading_top()`(ka90009) 편의 메서드를 추가했지만 **어떤
라우터도 호출하지 않는다** — ka10063/ka10066과 동일한 관례로 "탐색했으나 부적합"
근거를 코드/docstring에 남겨 향후 같은 조사를 반복하지 않도록 했다
(`routers/flow_rank.py` 모듈 docstring "키움 TR(ka10065/ka90009) 대체 재검토" 절,
`clients/kiwoom.py`의 `foreign_institution_trading_top()` docstring 참고). 프런트
"수급 상위" TOP5 카드는 변경하지 않았다 — 기존 네이버 EOD 소스 + "확정 MM-DD"
라벨이 정확한 상태 그대로다.

## Phase 5 — 일중(분봉) 차트 + 스켈핑 스크리너·진입 시그널 (2026-07-21 사용자 요청)

배경: ① 지금은 일봉만 있어 장중 추이(1/3/5/10/60분봉)를 못 본다 — 데이터가 fresh하지
않아 단타 판단에 못 씀. ② 스켈핑을 하려면 "어떤 종목을(스크리닝) 언제 들어갈지(타이밍)"
정보가 필요한데 지금은 없다.

원칙: 스크리너·시그널은 **관찰 사실만 서술**한다 — "매수/매도해라" 지시 문구 금지,
기존 게이지·시그널의 "참고용/근사치" 톤을 그대로 계승. 데이터는 **오늘 하루치만**
온디맨드+짧은 캐시로 제공(영구 분봉 저장소 아님 — §3.5 DB 캐싱 원칙과 별개로, 분봉은
저장 비용 대비 가치가 낮아 요청 시점 조회로 충분).

### 5.1 분봉 데이터 인프라

실측 확정(2026-07-21, GitHub kiwoom-rest-api 소스 대조): 키움 `/api/dostk/chart` 카테고리에
- `ka10080` 주식분봉차트요청 — 파라미터 `stk_cd`, `tic_scope`(분 단위 — 실제 허용값 1/3/5/10/…/60 실호출로 확정 필요)
- `ka20005` 업종분봉차트요청 — 파라미터 `inds_cd`(001=KOSPI, 101=KOSDAQ 종합 — ka20001과 동일 코드 체계)
- **K200 선물 분봉은 키움 REST에 없음** (§1 "선물 도메인 자체가 없음"과 일치) — 대안: 네이버 등 인트라데이 분봉 소스 실탐색, 없으면 "미지원"으로 명시(허위 데이터로 채우지 않음)

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.1-1 | 종목·지수 분봉 API | ka10080/ka20005 실호출 확정(tic_scope 허용값, 응답 필드, 하루 범위) → `GET /api/stocks/{code}/intraday?interval=` , `GET /api/markets/{market}/intraday?interval=` (온디맨드+짧은 캐시, DB 미저장) | ✅ 완료 — 1/3/5/10/15/30/45/60분봉 전부 실데이터 응답 확인(아래 §5.1 결과) |
| 5.1-2 | 선물 분봉 소스 탐색 | 네이버 등에서 K200 선물 인트라데이 분봉 소스 실측 → 되면 API 추가, 안 되면 PLAN에 한계 기록 | ✅ 완료 — **미지원 확정**(근거 아래 §5.1 결과), `GET /api/markets/futures/intraday`는 501 |
| 5.1-3 | 차트 UI | CandleChart에 "일봉 / 1·3·5·10·60분" 토글 — 시장 탭 + 종목 모달 | ✅ 완료 — Playwright 스크린샷 확인(아래 §5.1 결과) |

#### §5.1 결과 (2026-07-21 08:00~09:xx KST 실측)

**tic_scope 허용값·응답 필드**(005930, inds_cd 001/101 대상, 실전 키로 실호출):

- URL: `ka10080`/`ka20005` 둘 다 `/api/dostk/chart`.
- 파라미터: `ka10080={"stk_cd", "tic_scope", "upd_stkpc_tp": "1"}`, `ka20005={"inds_cd", "tic_scope"}`.
- `tic_scope` **8개 값 전부 실호출 확인**: `1, 3, 5, 10, 15, 30, 45, 60`(분) — 매번 200 + `return_code=0`.
- 응답: `ka10080`→`stk_min_pole_chart_qry`, `ka20005`→`inds_min_pole_qry`, 둘 다 **고정 900행**. 필드
  `cntr_tm`(YYYYMMDDHHMMSS)/`cur_prc`/`open_pric`/`high_pric`/`low_pric`/`trde_qty`/`acc_trde_qty`.
- **가격 필드는 전일대비 부호(`+`/`-`)가 개별 접두**된 문자열(예: 같은 행에 `open_pric="+654294"`,
  `cur_prc="-651627"`가 같이 옴) — 절대값을 취해야 실제 가격. 드물게 `pred_pre`(안 씀)에서 `"--30433"`
  같은 이중 부호도 관측(원인 미상, 방어적으로만 처리).
- **하루 커버리지**: 한 콜(900행)에 여러 거래일이 섞여 옴(1분봉=최근 약 3거래일치, 60분봉=약 128거래일치)
  — 최신 거래일 하루는 항상 그 안에 통째로 포함돼(1분봉도 09:00~15:35 전 구간 확인) `cont-yn`/`next-key`
  연속조회 없이 1콜로 "오늘 하루치"를 뽑을 수 있다. 행 순서는 최신이 먼저라 오름차순으로 뒤집어 반환.
- 상세 필드/파싱 근거는 `backend/app/clients/kiwoom.py` 모듈 docstring "ka10080/ka20005 실측 확정" 절.

**장중 갱신 확인 — 완료(2026-07-21 09:05~09:08 KST)**: 개장 후 `curl
"http://localhost:8123/api/stocks/005930/intraday?interval=1"`을 실제로 3분 간격 재호출 —
09:05:16 응답은 09:05까지 6개 봉, 09:08:46 응답은 09:08까지 9개 봉으로 정확히 3개 봉이
새로 채워짐(시각도 실시간과 일치). **키움 ka10080이 장중에 최신 분봉을 실시간으로 채워준다는 것,
그리고 캐시 TTL(1분봉 60초) 만료 후 재요청이 실제로 새 데이터를 반영한다는 것 둘 다 실증됨.**

**선물 분봉 미지원 확정** — 시도 목록(전부 2026-07-21 실측):
- `m.stock.naver.com/api/chart/domestic/index/FUT?periodType=minute`(및 `minuteN`/`min`/숫자 등 변형) →
  빈 응답. 같은 엔드포인트의 `dayCandle`/`weekCandle`/`monthCandle`은 정상 동작 — 엔드포인트 자체는
  살아있지만 분 단위만 미지원.
- `m.stock.naver.com/api/chart/domestic/index/FUT/minute`(서브 리소스) → `[]`(빈 배열, 404 아님). 대조군으로
  일반 종목(`item/005930/minute`)도 동일하게 `[]` — 이 리소스가 공개 웹에 비활성화된 것으로 판단(선물만의
  문제가 아님).
- `api.stock.naver.com`(m.stock과 같은 백엔드로 추정) 동일 경로도 동일하게 `[]`.
- 레거시 `fchart.stock.naver.com/siseJson.naver?symbol=FUT&timeframe=minute` → 헤더 행만 오고 데이터 행 0개
  (`timeframe=day`는 정상 동작).
- `polling.finance.naver.com/api/realtime/...` → 실시간 스냅샷 1건만 주는 시세 API라 시계열 차트에 못 씀.
- 키움 REST에는 애초에 선물 도메인 자체가 없음(§1). → **결론: 억지로 채우지 않고 `GET
  /api/markets/futures/intraday`는 501 + 위 근거를 응답 `detail`에 남김.**

### 5.2 스켈핑 스크리너 — 종목 선정

기존 수집 데이터 재사용: 회전율(flow_rank/value_rank), 거래대금 급증(오늘 vs 최근 평균),
실시간 관심순위(attention), 등락률. → 모멘텀 스코어 상위 N을 대시보드 "스켈핑 후보" 카드로.

### 5.3 진입 타이밍 시그널

분봉 기반 계산(전부 관찰 서술, 지시 아님): VWAP 이격도, 당일 신고가/신저가 돌파,
이동평균(5/20분) 크로스, 거래량 스파이크(z-score), N분 모멘텀. 종목 모달의 분봉
차트에 오버레이 + 시그널 배지 목록("거래량 급증 3.2배" 등) + "참고용, 매매 신호 아님" 명시.

### 5.4 통합

종목 상세 모달 = 분봉 차트 + 시그널 배지 완성. 대시보드에 "스켈핑 후보" 카드 신설,
클릭 시 종목 모달(분봉+시그널)로 연결. 의존성: 5.1 → 5.2/5.3(병렬 가능) → 5.4.

### Phase 5.4 — 시세 일관성 + 수급 1D 장중 누적 (2026-07-21 사용자 지적)

**배경 ①**: "실시간 관심 TOP5"와 "스켈핑 후보"에 같은 종목(예: 삼천당제약)이 뜨는데
등락률이 다르게 보임 — 캐시 타이밍 문제가 아니라 **서로 다른 소스**였다(scalp.py의
change_rate는 value-rank/live=네이버 7분 캐시, attention은 키움 60초 캐시). "데이터
하우스처럼 관리해야 하지 않냐"는 지적이 정확 — 완전한 통합 시세 저장소는 지금
규모에선 과함, **attention 캐시를 우선 참조하는 절충안**으로 두 카드의 숫자를 맞춘다.

**배경 ②**: 투자자별 수급 요약·외인 양손 상세 모달이 EOD(일별) 히스토리 차트만
보여줌(사용자가 "3M"이라 표현) — 키움 ka10051에 분단위 이력 자체가 없어 소스에서
직접 당겨올 수 없다. **이미 60초/7분마다 돌고 있는 라이브 폴링 결과를 그날그날
메모리에 스냅샷으로 적립**해 "오늘 장중 누적 추이"를 자체 생성한다(신규 외부 API
호출 없음, 자정 리셋). 일봉/분봉 토글과 같은 패턴으로 "3M(일별 히스토리)" 옆에
"1D(오늘 장중 누적)" 탭을 추가한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.4-1 | 시세 일관성 | scalp.py의 change_rate를 attention 캐시 우선 참조로 변경(있으면 attention, 없으면 value-rank 폴백) — 두 카드에 겹치는 종목의 등락률 일치 | 삼천당제약류 겹침 종목 수치 일치 |
| 5.4-2 | 장중 누적 적립 인프라 | `collectors/live_refresh.py`의 60초/7분 잡에 훅을 걸어 개인·외국인·기관계 순매수(flow/live), 외인 현물/선물(flow/live·futures-flow/live) 스냅샷을 메모리 버퍼에 적립(자정 리셋, 시리즈별 각자의 실제 갱신주기로 틱 — 선물은 7분 그대로, 억지로 60초로 안 늘림) | 장중 몇 시간 누적 시계열 확인 |
| 5.4-3 | 1D 조회 API | `GET /api/markets/flow/intraday-accumulated`, `GET /api/markets/foreign-position/intraday-accumulated` — 오늘 적립분 반환 | 실데이터 응답 |
| 5.4-4 | 상세 모달 1D 탭 | 투자자별 수급 요약·외인 양손 상세 모달에 "3M/1D" 토글, 1D는 위 API의 누적 라인 차트 | 토글 렌더·데이터 확인 |

### Phase 5.5 — 차트 기본값 통일 + 7분 티어 쪼개기 + 매크로/게이지 재검토 (2026-07-21)

사용자 지적 4건 + "왜 7분마다냐, 1분 안 되냐" 질문에 대한 실측·진단 결과.

**진단 ①(지수 차트 3M/1D 불일치)**: 대시보드 지수 타일 클릭 시 뜨는 `CandleModal`은
분봉 토글 자체가 없어 90일 EOD만 보여준다(5.4에서 수급 모달들엔 1D를 기본값으로
했지만 이 모달은 애초에 그 옵션이 없었음). 시장 탭(MarketPage.jsx)의 `intradayMode`도
기본값이 `'daily'`라 5.1에서 분봉 기능을 만들어놓고 기본은 여전히 일봉이었다.

**진단 ②(7분 티어 갱신 안 되는 것처럼 보임 + "왜 7분이냐" 질문)**: 백엔드
`_run_live_refresh_extra`는 도커 로그로 7분 간격 정상 발동 확인됨(12:55→13:02→13:09
KST). 실비용 실측: **거래대금 상위(value-rank)만 진짜 비쌈**(코스피+코스닥 전체
~4,300종목 페이지네이션, 사이클당 ~44요청·13초+ — 유가 429 차단 전례와 같은
리스크 카테고리). **업종·테마(groups)는 목록 페이지 1회, 베이시스·외인선물도
단일 조회**라 원래 가벼운데 "단순함을 위해" 같은 티어에 묶여 있었을 뿐.
프런트 폴링 코드 자체는 리뷰 결과 구조적 버그 미발견(구현 단계에서 실제 장시간
관찰로 재확인 필요).

**진단 ③(환율·유가 1D 우선)**: 유가(WTI, yfinance)는 §7에 이미 기록된 실제
사고(2024~2025 과요청 차단)로 하루 1회가 의도된 설계 — 되돌리지 않는다. 환율은
아직 실시간 소스 가능성 미확인(clients/naver_fx.py가 일별 조회만 구현돼 있음,
네이버가 장중 시세를 주는지 실측 필요).

**진단 ④(시황·자금이 오늘 날짜 아님)**: "매수세 게이지"(market_sentiment)가
MarketBreadth/FlowRank **DB(EOD)만** 조회 — breadth 자체는 라이브(/breadth/live)가
있는데 게이지 계산엔 반영 안 됨. 예탁금/신용융자/대차잔고/ETF순유입은 소스
자체가 KOFIA T+1 공시라 구조적으로 라이브 불가(이미 §3.5/§4.5-1에 문서화됨,
바꿀 수 없음 — 그대로 날짜 라벨 유지).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.5-1 | 지수 차트 1D 통일 | CandleModal에 분봉 토글 추가 + 기본값 1D, MarketPage `intradayMode` 기본값을 daily→1(분) 변경 | 지수 차트 전부 1D 기본 |
| 5.5-2 | 7분 티어 쪼개기 | value-rank만 7분 유지(비용 근거 유지), groups·basis·futures-flow를 1분 티어로 이동. 장시간(10분+) 실관찰로 프런트 렌더 실제 갱신 검증 | 3개 소스 1분 갱신 실증, 나머지는 여전히 정상 |
| 5.5-3 ✅ | 환율 라이브 소스 실측 | 네이버 환율에 장중 실시간 소스 있는지 실측 → 있으면 전환(§4.7 패턴), 없으면 현행 유지 + 이유 문서화. 유가는 손대지 않음(§7 리스크 유지) | 판정 결과 문서화 — **완료(2026-07-21)**: 아래 §5.5-3 실측 결과 참고, "된다" 판정으로 전환 |
| 5.5-4 ✅ | 게이지·시황 정합성 | market_sentiment의 breadth 요소를 라이브(breadth/live) 반영 검토, 구조적 EOD 항목은 명확한 라벨 유지(이미 있는 StaleDate 패턴 재사용) | 게이지가 오늘 등락 반영 — **완료(2026-07-21)**: 아래 §5.5-4 결과 참고 |

#### §5.5-3 환율 라이브 소스 실측 결과 (2026-07-21 화요일 장중, 13:27~13:32 KST)

기존에 이미 쓰던 `clients/naver_fx.py`의 `m.stock.naver.com/front-api/marketIndex/
prices` 응답을 60~90초 간격으로 3회 재호출(13:27:26/13:28:41/13:29:43)했을 때는
"오늘" 행이 세 번 다 동일(1,474.50)해 처음엔 "일별 배치 값"처럼 보였다. 그런데
`finance.naver.com/marketindex/exchangeDetail.naver?marketindexCd=FX_USDKRW`
페이지를 대조 확인하는 과정에서 "고시회차 281회"·"고시환율은 하루에도 여러번
재고시 될 수 있습니다"라는 문구를 발견했고, 그 iframe
(`exchangeDegreeCountQuote.naver?marketindexCd=FX_USDKRW`, "고시회차별 시세")을
25초 간격으로 재호출하자 281회→282회→283회로 고시회차 자체가 몇 분 안에 계속
올라가며 매매기준율도 1,474.50→1,474.10→1,474.30으로 실제 바뀌었다. 이 회차별
값과 `front-api/marketIndex/prices`의 "오늘" 행을 같은 시각에 나란히 비교하니
**완전히 일치**했다(13:30:36에 두 소스 모두 1,474.10, 13:31:26에 두 소스 모두
1,474.30) — 즉 처음 3회 실측이 우연히 같은 고시회차 구간(281회) 안에서 이뤄져
"안 바뀐다"는 오판을 할 뻔했을 뿐, **이미 쓰고 있던 소스의 "오늘" 행 자체가
장중 고시회차 갱신(대략 1~2분 간격)을 그대로 반영하는 준실시간 값이었다**.

**판정: 된다.** 새 소스 탐색이 필요 없었다 — `clients/naver_fx.py`의
`fetch_usdkrw_naver(start, end)`를 `[오늘, 오늘]` 구간으로 좁혀 그대로
재사용하면 라이브 조회가 된다. 유가(WTI/yfinance)는 지시대로 건드리지 않았다.

구현: `routers/markets.py`에 `_warm_fx_live()` + `GET /api/markets/fx/live`
신설(다른 1분 티어 warm 함수와 동일한 60초 캐시 + 장마감 게이트 패턴, 장마감
시 macro_series DB의 usdkrw 최신 확정치로 폴백, macro_series 테이블에는 쓰지
않음 — §3.5 원칙). `collectors/live_refresh.py`의 60초 잡에 `_warm_fx_live`
호출 추가. 프런트(`DashboardPage.jsx`)의 환율 타일이 `fxLive`(1분 폴링, 다른
1분 티어와 동일한 useEffect에 합류)를 우선 표시하고 "1분 갱신 · 장중" 라벨을
붙이며, 없으면 기존 `macroSeries`(EOD) 폴백 그대로. WTI 타일은 변경 없음.

실배포 검증: 배포 후 `GET /api/markets/fx/live`를 반복 호출해 값이
1,474.50→1,475.30(13:41 KST, live-refresh 60초 잡이 자연 갱신)으로 계속
바뀜을 재확인했다.

#### §5.5-4 게이지·시황 정합성 결과 (2026-07-21)

`routers/flow_rank.py`의 `market_sentiment`가 breadth 요소를 계산할 때
`_load_breadth_component_live(session)`을 먼저 시도하도록 변경했다 — 내부에서
`routers.markets._warm_breadth_live(session)`(이미 있는 1분 캐시 함수)를
재사용해 장중이고 라이브 조회가 성공하면 그 adv/dec/flat 합계로 breadth 요소를
계산하고(`source: "live"`), 장 마감이거나 라이브가 실패하면 기존
`_load_breadth_component`(market_breadth DB EOD, `source: "eod"`) 그대로
폴백한다 — **완전 대체가 아니라 우선순위 추가**. flow(flow_rank)·etf(etf_stats)
요소는 지시대로 손대지 않았다(flow는 §4.7-4에서 라이브 부적합 판정된 상태 유지).

실측(2026-07-21 13:37 KST 장중, `GET /api/markets/sentiment`): breadth가
`{"score": 21.5, "date": "2026-07-21", "adv": 1553, "dec": 982, "flat": 115,
"source": "live"}`로 응답(오늘 날짜, live). 같은 시각 DB EOD 경로만 직접 호출한
값과 대조하면 `{"score": -52.9, "adv": 556, "dec": 1944, "flat": 126, "source":
"eod"}`로 완전히 다르다 — EOD가 실제로는 장중에 이미 적재된 "오늘" 날짜의
불완전한 스냅샷이라 라이브와 크게 어긋나는 사례가 실증됐고(정확히 이런
어긋남 때문에 라이브 우선이 필요했다는 진단④가 재확인됨), flow/etf 요소는
여전히 전일(2026-07-20) EOD 그대로다.

프런트: `SentimentGauge.jsx`(대시보드 모달 + `MarketPage.jsx` 양쪽에서 재사용)의
breadth 요소 라벨 옆에 `components.breadth.source === "live"`일 때만 작은
"장중" 배지를 추가(최소 침습, 별도 상태/폴링 신설 없음 — 이미 있는
`sentiment.components` 응답을 그대로 사용).

### Phase 5.6 — 남은 EOD 항목 라벨링 정직성 점검 (2026-07-21)

"아직도 최신 정보가 아닌게 많아" 지적에 대한 전수 점검(Playwright 스크린샷 +
API date 필드 대조) 결과. 이번엔 "라이브로 못 바꾼다"가 아니라 **라이브 불가
항목의 날짜 표시 자체가 없거나 혼란스러운 케이스**를 찾는 게 목적 — 데이터
소스 구조적 한계(§4.7-4, §7)는 이미 충분히 실측·기록됐으므로 재조사하지 않음.

발견:
- **투자자예탁금 / 신용융자(코스피·코스닥) / 대차잔고** 3개 카드에 날짜 배지가
  아예 없음 — 실제로는 각각 07-16(예탁금·신용융자, KOFIA 5영업일 지연)·
  07-20(대차잔고)로 서로 다르게 지연되는데 오늘 값처럼 보임
- **ETF 경유 상위** 카드는 형제 카드(수급상위="확정 MM-DD", 거래대금상위="7분
  경신")와 달리 헤더에 날짜/갱신주기 배지가 없음. 모달은 "YYYY-MM-DD 기준"
  단일 날짜를 표기하지만 내부 `top_etfs[].date`는 기여 ETF마다 제각각(예:
  07-20/07-15 혼재)이라 단일 날짜 라벨이 실제 혼재를 감춤

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.6-1 ✅ | 예탁금·신용융자·대차잔고 날짜 배지 | ETF순유입/WTI 카드와 동일한 "MM-DD" 날짜 배지 패턴을 3개 카드에 통일 추가 | 3개 카드 모두 실제 데이터 날짜 노출 — **완료(2026-07-21)** |
| 5.6-2 ✅ | ETF 경유 상위 라벨 보강 | 카드 헤더에 "확정 [top-level date]" 배지 추가, 모달의 기여 ETF 배지에 개별 날짜(툴팁 또는 인라인) 노출 | 카드·모달 모두 날짜 불일치를 사용자가 알 수 있음 — **완료(2026-07-21)** |
| 5.6-3 ✅ | 업종·테마/베이시스/외인선물 1분 티어 회귀 수정 | §5.5-2가 프런트 폴링 주기만 옮기고 백엔드 TTL(420초)·스케줄러 잡 배정을 안 옮긴 회귀 발견·수정 | 3개 소스 실제로 60초 캐시 + 60초 스케줄러 잡에서 갱신 — **완료(2026-07-21)** |

#### §5.6-3 1분 티어 회귀 수정 결과 (2026-07-21)

사용자가 "업종·테마 강약, 종목 랭킹 요약의 일부가 최신 정보가 아니야.. 정보
갱신이 없어"라고 재차 지적. `GET /api/groups/live`를 90초 간격으로 재호출해
byte-for-byte 동일 응답(변동 없음)을 실측 확인, 코드 추적 결과 원인 발견:
§5.5-2에서 groupLive/basisLive/futuresFlowLive를 7분→1분 티어로 옮긴다며 실제로는
**프런트 폴링 주기(setInterval)만** 옮겼고, 백엔드 쪽 두 군데(`routers/groups.py`·
`routers/basis.py`·`routers/markets.py`의 `LIVE_TTL_SECONDS`/
`_FUTURES_FLOW_LIVE_TTL_SECONDS` 캐시 TTL 420초, `collectors/live_refresh.py`의
스케줄러 잡 배정 — 셋 다 여전히 7분 잡 `_run_live_refresh_extra` 소속)를 옮기는
걸 빠뜨렸다. 결과: 프런트는 60초마다 요청했지만 서버는 여전히 7분에 한 번만
실제로 네이버를 재조회하고 있었다 — 요청 빈도만 늘고 데이터 신선도는 그대로인
회귀. (§5.5-2 완료 보고의 "8분 간격 실관찰로 값 변화 증명"도 이 버그를 놓친
원인 중 하나였다 — 8분 창이 7분 캐시 경계를 우연히 하나 걸쳐서 "변한다"로
보였을 뿐, 60초 단위 세밀 검증은 안 됐었다.)

수정: 세 warm 함수(`_warm_basis_live`/`_warm_groups_live`/`_warm_futures_flow_live`)
호출을 `_run_live_refresh_extra`(7분)에서 `_run_live_refresh`(60초)로 옮기고,
세 라우터의 TTL 상수를 420→60초로 맞췄다. 7분 잡은 이제 `_warm_value_rank_live`
하나만 남는다(코스피+코스닥 전량 페이지네이션이 유일하게 비싼 소스라는 원래
근거 그대로 유지).

검증: 백엔드 로그에서 `cache warmed` 로그가 15:26:37→15:27:34→15:28:34로 정확히
60초 간격 발동 확인. 같은 60초 창 안에서 basis(11.41→11.31)·futures-flow 개인
순매수(175,400→190,900) 실제 값 변화 확인(groups 상위 3개는 우연히 같은 값이
반복됐지만 cached_at 자체가 06:27:35→06:29:01로 전진해 재조회가 실제로
일어났음은 로그로 별도 확인). pytest 344개 전체 통과(회귀 재현/방지용 신규
테스트 2개 추가 — 7분 잡이 basis/groups/futures-flow를 더 이상 호출하지
않는지 어서션하는 테스트 포함).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.6-4 ✅ | 지수 일봉/등락종목수 얼어붙은 스냅샷 정정 | 오늘(2026-07-21) 도중 언젠가 한 번 조회된 "잠정 스냅샷"이 index_ohlcv·market_breadth에 굳어져 하루 종일 안 바뀌던 문제 발견·수동 배치로 정정 | 1D/1M 지수 차트 일치, 게이지 EOD 값 정상 — **완료(2026-07-21)** |
| 5.6-5 ✅ | 종목 상세 모달 SOT 회귀 수정 | `/api/stocks/{code}/series`의 캔들·수급 캐시가 "오늘 행 존재=끝"으로 장중 내내 얼어붙던 구조적 버그 — 장중엔 쿨다운(60초)마다 재조회하도록 수정 | 리스트 카드와 종목 상세 모달이 같은 값을 보여줌 — **완료(2026-07-21)** |

#### §5.6-4 지수 일봉/등락종목수 얼어붙은 스냅샷 정정 (2026-07-21)

사용자가 "코스피 1D 1분봉과 1M 1D가 안 맞아, 전체적으로 어제 정보 같아 —
로컬 문제냐 서버 문제냐"고 지적. DB(index_ohlcv)를 직접 조회해 원인 확인:
오늘(2026-07-21) 행이 `close=6519.16`으로 박혀 있었는데, 그 시각 라이브
1분봉은 이미 6747선까지 올라 있었다 — open(6553.88)·high(6556.57) 범위가
오전 초반 구간과 일치해, 정식 18:00 배치(아직 안 돎, 그때는 15시대)가 아니라
이 세션 도중 다른 작업 검증용으로 한 번 실행됐던 백필/배치 호출이 그 순간의
장중 잠정치를 그대로 확정치처럼 남겨둔 것으로 보인다. 같은 증상이
market_breadth에도 있었다(코스피 상승202/하락658 — 실제 라이브는 상승
1500+대였는데 완전히 역행하는 이른 시간대 스냅샷).

로컬도 서버 코드도 아니라 **DB에 박힌 하나의 오래된 잠정 스냅샷이 "오늘
확정치"인 척** 하고 있던 것 — API/JSON 로직 자체는 정상이었다.

조치: 마침 조사 도중 정규장이 마감(15:30 KST)돼서, 18:00 예정이던 일별
배치(`collectors.scheduler._run_all_jobs`, REGISTRY 11개 잡)를 즉시 수동으로
한 번 실행해 오늘자 실제 마감 데이터로 전부 갱신했다. 검증: 1분봉·일봉 코스피
종가 6747.95로 일치, 등락종목수 코스피 상승485/하락382로 정상화(게이지도
"eod" 소스로 정확히 반영), 나머지 9개 잡 전부 정상 완료(수급 상위만 여전히
07-16/07-20 — 소스 자체가 최신일 쿼리를 지원 안 하는 기존에 알려진 구조적
한계, 문제 아님). 코드 변경 없음(순수 데이터 정정), 18:00 정식 배치가 한 번
더 돌면 최종 확정치로 다시 덮어써질 예정.

#### §5.6-5 종목 상세 모달 SOT 회귀 수정 (2026-07-21)

이어서 사용자가 "리스트마다 삼천당제약 세부 정보가 다르다 — SOT(source of
truth) 이슈"라고 지적. `routers/stocks.py`의 `_ensure_candles_cached`/
`_ensure_flows_cached`(종목 상세 모달이 쓰는 `/api/stocks/{code}/series`의
DB 캐시 워머)를 추적해 원인 확인: 두 함수 다 "`stock_ohlcv`/`stock_flow`에
오늘 날짜 행이 이미 있으면 무조건 캐시 히트, 외부 호출 생략"이었다 — 장중이든
아니든 상관없이. 즉 **그날 그 종목 상세를 처음 연 사람이 그 순간의 장중
잠정 스냅샷을 하루 종일 고정**시켜버리고, 이후 아무리 다시 열어도 그 값 그대로
나온다. 반면 리스트 카드들(attention/value-rank/live 등)은 각자 60초~7분
TTL로 계속 새로 받아온다 — 그래서 같은 종목인데 "리스트에선 -29.75%인데
모달 열면 다른 값"이 나왔다. §5.6-4(index_ohlcv/market_breadth)와 같은
계열의 문제지만 원인은 다르다 — 5.6-4는 일회성 오염(잘못된 수동 배치
실행분), 이건 상시 재현되는 구조적 캐시 설계 버그다.

수정: 두 함수에 `market_hours.is_market_closed` 체크를 추가 — **장 마감**일
때만 "오늘 행 존재"를 진짜 캐시 히트로 취급한다. 장중이면 오늘 행이 있어도
기존 쿨다운(60초, 원래 "휴일에 매 요청마다 재시도" 방지용으로 있던 장치)이
지날 때마다 다시 외부(네이버/키움)를 불러 최신 잠정치로 갱신한다 — 쿨다운
자체는 그대로 둬 과호출은 막는다. 회귀 재현/방지 테스트 2개 추가
(`test_stocks_router.py`): 기존 "두 번째 요청은 캐시 히트" 테스트는
`is_market_closed=True`로 명시 고정하도록 수정(원래 벽시계 시각에 우연히
의존하던 취약한 테스트였다), 신규 테스트가 "장중이면 오늘 행이 있어도
쿨다운 지나면 다시 호출해 값이 갱신됨"을 검증한다. pytest 345개 전체 통과.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.6-6 ✅ | NXT 확장세션 반영 | 개별 종목 라이브 소스(attention·value-rank·종목 상세)의 "장 마감" 판정을 KRX 정규장(09:00~15:30)에서 NXT 확장세션(08:00~20:00)으로 분리 | 15:30~20:00에도 개별 종목 라이브가 계속 갱신됨 — **완료(2026-07-21)** |

#### §5.6-6 NXT 확장세션 반영 (2026-07-21)

사용자가 "NXT 장이 있어서 오전 8시부터 오후 8시까지 장이 열려 있어, 지금
끝난 게 아니야"라고 지적(18:3x KST, §5.6-4에서 "정규장 마감(15:30)"이라고
판단해 배치를 앞당겼던 시점 이후). 이 앱의 모든 "장 마감" 판정은 그때까지
`market_hours.is_market_closed`(KRX 정규장 09:00~15:30) 단 하나뿐이었다 —
NXT(넥스트레이드, 2025년 개설된 국내 대체거래소) 존재를 반영하지 못했다.

실측(18:36 KST)으로 두 부류가 다르게 움직임을 확인:
- 키움 ka20005(지수 분봉) — 마지막 봉이 정확히 `15:30:00`에서 끊김, 그 이후
  봉 없음 → **KOSPI/KOSDAQ 공식 지수는 정규장 마감에 고정**(NXT 거래는
  개별 종목 호가일 뿐 공식 지수 산출엔 반영 안 됨).
- 키움 ka00198(관심순위) — 18:36에도 `tm=183600`으로 살아있는 응답, 삼성전자
  등락률이 15시대와 다르게 계속 갱신 → **개별 종목은 NXT에서 20:00까지
  계속 거래**.
- 네이버 개별 종목 거래대금 목록(value-rank 소스) — 삼천당제약 거래대금
  242,510→244,400백만원, 등락률 -29.75%→-29.79%로 15시대 캡처와 18시대
  재조회 사이 실제 변동 확인 → 이것도 NXT 반영.

즉 §5.6-4에서 "정규장 마감했으니 배치를 앞당겨도 된다"고 판단한 건 지수/
등락종목수 등 **집계·지수 통계**에 대해서는 맞았지만(그것들은 실제로 정규장
마감에 고정됨), 개별 종목 데이터 전반의 "장 마감" 게이트가 전부 이 좁은
창 하나만 썼던 건 NXT 도입 이전 가정이 그대로 남아있던 구조적 누락이었다.

수정: `market_hours.py`에 `NXT_OPEN_TIME_KST`(08:00)/`NXT_CLOSE_TIME_KST`
(20:00)/`is_nxt_closed()`를 추가하고, 개별 종목 라이브 소스 3곳의 장 마감
게이트를 `is_market_closed`→`is_nxt_closed`로 교체했다:
- `routers/markets.py::_warm_attention`(ka00198)
- `routers/flow_rank.py::_warm_value_rank_live`(네이버 거래대금 목록)
- `routers/stocks.py::_ensure_candles_cached`/`_ensure_flows_cached`(§5.6-5에서
  방금 추가한 `is_market_closed` 체크를 `is_nxt_closed`로 재교체 — 5.6-5의
  "장중엔 재조회" 원칙 자체는 맞았지만 "장중"의 정의가 너무 좁았다)
- `collectors/live_refresh.py`의 두 스케줄러 잡(60초/7분) **잡 레벨** 게이트도
  더 넓은 NXT 창으로 바꿔 15:30~20:00에도 잡 자체가 계속 돌게 했다 — 잡
  안에 섞여 있는 지수/집계 함수(breadth·flow·index-tiles·fx·basis·groups·
  futures-flow)는 각자 내부의 좁은 `is_market_closed` 체크로 스스로
  건너뛰므로 이중 게이트가 안전하게 공존한다.

지수/집계 통계(index-tiles·breadth·basis·groups·futures-flow) 게이트는
그대로 뒀다 — 실측상 정규장 마감에 정말로 고정되기 때문에 바꾸면 오히려
"이미 끝난 지수를 계속 호출"하는 낭비가 된다. 환율(fx)도 이번 범위 밖으로
남겨뒀다 — NXT와 무관한 별도 시장이라 여전히 `is_market_closed`를 쓰는데,
저녁 시간대 환율 라이브가 과도하게 막힐 수 있는 별도의 알려진 한계로 문서화만
해둔다(추후 과제).

검증: `GET /api/markets/attention`·`GET /api/markets/value-rank/live`·
`GET /api/markets/scalp-candidates`를 18:43 KST(NXT 세션 중, KRX 정규장은
이미 마감)에 재호출 — 셋 다 `market_closed: false`로 정상 응답하고 실제
값도 15시대 대비 갱신됨을 확인. 같은 시각 `GET /api/markets/index-tiles/live`·
`GET /api/markets/breadth/live`는 여전히 `market_closed: true`로 응답해
지수/집계 쪽은 의도대로 정규장 마감에 고정된 채임을 확인. 영향받은 기존
테스트 4개 파일(`test_markets_attention_router.py`·`test_stocks_router.py`·
`test_live_refresh_snapshot_wiring.py`·`test_value_rank_live_router.py`)의
monkeypatch 대상을 `is_market_closed`→`is_nxt_closed`로 맞춰 pytest 345개
전체 통과.
- [ ] KIS 클라이언트 + `FHPTJ04040000`으로 market_flow 소스를 pykrx→KIS 교체 (pykrx는 검증용 강등)
- [ ] 선물 투자자별: KIS `FHPTJ04030000` 시장구분 코드 실호출 검증 → 실패 시 KRX 파생 통계 파싱
- [ ] 키움 WebSocket: 장중 잠정 수급(ka10063 폴링 or `0w` 프로그램매매), StockPage 실시간 갱신
- [ ] 매집 시그널 조건 충족 시 알림 (초기엔 대시보드 배지, 이후 텔레그램 등)

### Phase 5.7 — 스켈핑 후보 추적 기록 (2026-07-21 사용자 제안, 관찰 로그)

사용자 제안: "스켈핑 후보가 유효한지 추이분석을 기록해서 모의투자 했다면
어떻게 될지 기록해 두면서 로직을 개선해 볼까?" — score(§quant/screener.py)가
실제로 의미 있는지 지금은 검증 없이 쓰고 있다. 픽을 DB에 기록하고 이후 가격을
샘플링해두면 나중에 score와 실제 추이의 상관관계를 볼 수 있는 근거가 쌓인다.

**원칙**: §5 전체 원칙 그대로 — "매매 추천 성과"가 아니라 **관찰 기록**이다.
실제 매매를 시뮬레이션하는 게 아니라 "이 시점에 이 종목이 후보였다 → 이후
등락률이 이렇게 흘러갔다"는 사실만 중립적으로 쌓는다. 진입/청산가 매매
수수료·슬리피지 등 실제 매매 조건은 반영하지 않는다(그 정밀도가 필요하면
나중 단계).

**설계**:
1. **진입 기록(1일 1종목 1회)** — 그날 스켈핑 후보 상위 N(예: 10위)에 어떤
   종목이 "처음" 등장하면 그 순간을 기록한다(같은 날 재등장은 중복 기록
   안 함 — 반복 등장을 서로 다른 신호로 세면 자기상관으로 통계가 왜곡됨).
   기록 항목: date, code, name, market, entry_time(KST), entry_rank,
   entry_score, entry_change_rate(그 시점 attention/value-rank 우선순위
   그대로, scalp.py 기존 관례 재사용), entry_turnover, in_attention_top_at_entry.
2. **추이 샘플링(고정 호라이즌)** — 진입 후 5분/15분/30분/60분/당일 마감
   시점에 그 종목의 change_rate를 다시 조회해 기록한다(호라이즌 컬럼을
   미리 만들어두고 해당 시각이 지나면 채우는 방식 — 매 폴링마다 "아직 안 채운
   호라이즌 중 시각이 지난 것"만 처리). 조회 우선순위는 scalp.py와 동일하게
   attention 우선, 없으면 value-rank/live 폴백(§5.4-1 관례 재사용) — 새 외부
   호출을 늘리지 않고 이미 도는 60초/7분 캐시만 재사용한다.
3. **저장 위치**: 반드시 DB(§5.6 "1D 누적 버퍼가 재배포마다 날아간 문제"
   교훈 — 메모리 저장 금지). 새 테이블 `scalp_pick`(entry 정보 + 호라이즌별
   change_rate 컬럼, PK: date+code). Alembic 마이그레이션 필요(레포 컨벤션).
4. **스케줄링**: 기존 60초 라이브 티어(collectors/live_refresh.py)에
   "신규 진입 기록 + 도래한 호라이즌 채우기" 단계를 추가 — 이미 그 안에서
   워밍된 attention/value-rank 캐시를 재사용하므로 새 외부 API 호출이
   없다(예산 불변).
5. **조회 API**: `GET /api/markets/scalp-candidates/track-record` — 최근
   N일의 pick 목록 + 각 호라이즌 change_rate를 그대로 반환(집계·상관계수
   계산은 이번 단계에서 안 함 — 데이터가 며칠~몇 주 쌓이기 전엔 표본이 너무
   작아 의미가 없다, §"scalp 유효성 검증" 대화에서 이미 합의된 제약).
6. **로직 개선(score 가중치 조정 등)은 이번 phase 범위 밖**이다 — 기록
   인프라만 먼저 깔고, 데이터가 쌓인 뒤 별도 phase에서 분석·조정한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.7-1 ✅ | DB 스키마 + 진입 기록 | `scalp_pick` 모델 + 마이그레이션, 신규 진입 감지·기록 로직 | 스켈핑 후보 신규 진입 시 DB에 정확히 1행 기록 — **완료(2026-07-21)** |
| 5.7-2 ✅ | 호라이즌 샘플링 | 5/15/30/60분 + 당일 마감 change_rate 채우기, live_refresh 60초 잡에 배선 | 시간 지나면 해당 컬럼이 채워짐, 새 외부 호출 없음 — **완료(2026-07-21)**, 실서비스에서 5분 호라이즌 자동 채움 확인 |
| 5.7-3 ✅ | 조회 API | `GET /api/markets/scalp-candidates/track-record` | 최근 N일 pick + 호라이즌 값 반환 — **완료(2026-07-21)** |

### Phase 5.8 — 전일 미국장 + 필라델피아반도체지수(SOX) (2026-07-22 사용자 제안)

사용자: "오전에 어제 미국장에서 열린 내용과... 필라델피아반도체 지수 같은 특정
ETF도 알아야 할 것 같고" — 지금 대시보드는 국내장 전용이라 오늘 국내장 움직임의
전제가 되는 전일 미국장 맥락이 빠져 있었다.

**실측(2026-07-22)**: yfinance로 S&P500(`^GSPC`)·나스닥종합(`^IXIC`)·다우(`^DJI`)·
필라델피아반도체지수(`^SOX`) 전부 정상 조회 확인(전일 07-21 종가까지 정상 수신,
rate limit 없음) — 유가(WTI)와 동일한 안전한 패턴(하루 1회 배치)으로 바로 적용
가능. **야간선물은 범위 밖**(사용자와 별도로 조사·합의 완료 — 키움 REST API
공식 문서 527p 전체 검색 결과 선물/옵션 카테고리 자체가 없음 확인, 대신증권/
LS증권/KIS 중 하나의 신규 계좌가 있어야 하는 영역이라 이번 phase에서 제외).

**설계**:
1. **소스**: `clients/us_indices.py` 신규(commodities.py의 yfinance→FRED 폴백
   패턴 그대로 재사용). FRED 대체 시리즈가 있는 건 S&P500(`SP500`)·나스닥
   (`NASDAQCOM`) 정도이고, 다우·SOX는 FRED에 없어 yfinance 단일 소스로 문서화
   (§7 리스크 표에 추가).
2. **저장**: 기존 `macro_series` 테이블 재사용(새 테이블 불필요) — series 키
   `us_sp500`/`us_nasdaq`/`us_dow`/`us_sox` 4개 추가. `collectors/macro.py`의
   `collect_macro`에 이 4개 시리즈 fetch+upsert를 추가(WTI/Brent와 동일한
   자리, 하루 1회 배치 그대로).
3. **API**: 기존 `GET /api/macro/series?ids=...`가 이미 범용이라 프런트에서
   새 id 4개를 그냥 요청하면 된다 — 백엔드 라우터 변경 불필요.
4. **프런트**: "시황·자금" KpiTile 행에 환율/WTI와 같은 자리에 4개 타일 추가
   (라벨: S&P500/나스닥/다우/SOX, 등락 화살표+StaleDate 배지 동일 패턴).
   상세는 기존 `MacroModal`을 확장하거나 새 섹션으로 분리 — 구현 에이전트
   재량(레이아웃 자연스러운 쪽으로).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.8-1 ✅ | 소스 + 수집 | `clients/us_indices.py` + `collectors/macro.py` 4개 시리즈 추가 | 매크로 배치 실행 시 macro_series에 4개 시리즈 upsert — **완료(2026-07-22)** |
| 5.8-2 ✅ | 프런트 타일 | 시황·자금 행에 4개 KpiTile 추가 + 상세 모달 | 대시보드에 전일 미국장 4개 지수 표시, 날짜 배지 정상 — **완료(2026-07-22)** |

### Phase 5.9 — 장 상태 배너 (2026-07-22 사용자 지적)

사용자가 아침 8:48(정규장 09:00 개장 12분 전)에 "업종·테마 강약이 어제 걸로
보여서 헷갈린다", 이어서 "전체적으로 모두 어제꺼가 대부분이야"라고 지적.
직접 전수 점검해보니 **이 시점엔 실제로 정상**이었다 — 실시간 관심 TOP5만
NXT 프리마켓(08:00~)이라 라이브고, 나머지(지수타일·등락종목수·게이지·
수급·거래대금·업종테마·베이시스·외인선물·환율)는 정규장(09:00)이 열려야
"오늘" 계산이 시작되는 공식 통계들이라 어제 확정치로 있는 게 맞는다.

문제는 데이터가 아니라 **"지금이 장 시작 전이라 그렇다"는 걸 화면이 알려주지
않는다**는 것 — 그래서 매번 "고장났나?" 헷갈림이 반복된다(이번이 벌써
여러 번째 유사 지적). 이미 서버가 알고 있는 신호(`indexTilesLive.market_closed`,
`attentionTop`의 `market_closed` 유무)만으로 3단계 장 상태를 판정해 배너로
보여준다 — 새 API·새 시간 로직 없이 이미 폴링 중인 값만 재사용:

1. **정규장 중**: `indexTilesLive?.market_closed === false`
2. **NXT만 열림**(프리마켓 08:00~09:00 또는 애프터마켓 15:30~20:00):
   `indexTilesLive?.market_closed === true` && attention이 살아있음
   (`attentionTop`에 `market_closed:true`가 없음, 즉 실제 rows가 옴)
3. **완전 마감**(주말/야간 20:00~08:00): 둘 다 마감

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.9-1 ✅ | 장 상태 배너 | 대시보드 상단에 3단계 상태 배너(정규장/NXT만/완전마감) + 짧은 설명 문구 | 09:00 전·15:30~20:00·야간에 각각 올바른 배너, 정규장엔 배너 없음(또는 최소화) — **완료(2026-07-22)** |

### Phase 5.10 — 투자자별 수급 요약 코스피/코스닥 분리 (2026-07-22 사용자 요청)

사용자: "투자자별 수급 요약을 코스피, 코스닥을 유분리 해줘야 해.. 어차피
코스피로 다 몰려 있어서.. 코스닥이 주목 받는 날을 좀 봐야 하거든" — 지금은
3M(일별 히스토리)·1D(장중 누적) 둘 다 코스피+코스닥을 항상 합산해서만
보여준다(프런트 `mergeFlows` 함수, 3M은 `/api/markets/{market}/series` 두
번 호출 후 프런트에서 합산, 1D는 백엔드 `intraday_snapshot.record_flow_snapshot`이
애초에 합산해서 버퍼에 적립). 사용자에게 "합계/코스피/코스닥 토글" 방식으로
확인받음(기존 1D/3M 토글과 같은 UI 패턴, 클릭 시 그 시장만의 차트로 전환,
기본은 지금처럼 합계).

**주의(중요)**: `intraday_snapshot.py`의 "외국인" 버퍼는 "투자자별 수급 요약"
뿐 아니라 **"외인 양손" 모달의 현물(spot) 시리즈도 재사용** 중이다
(`get_foreign_position_series`). 이번 작업으로 코스피/코스닥을 분리해도
"외인 양손" 쪽은 지금처럼 코스피+코스닥 합산 그대로 유지해야 한다(그
모달은 이번 요청 범위 밖) — 회귀시키지 마라.

**설계**:
1. **백엔드 버퍼 구조 변경**: `_buffers`를 `{"kospi": {"개인": [], "외국인": [],
   "기관계": []}, "kosdaq": {...}, "외인선물": [...]}`로 재구성(시장별 3개
   투자자 시리즈를 따로 적립). `record_flow_snapshot`은 더 이상 kospi+kosdaq을
   합산하지 않고 각 시장 값을 각자의 버퍼에 append한다.
2. **`get_flow_series()` 응답 변경**: `series.kospi.{개인,외국인,기관계}` /
   `series.kosdaq.{개인,외국인,기관계}` 두 블록으로 반환(합계는 프런트가
   필요하면 그때그때 더해서 계산 — 백엔드가 굳이 세 번째 "합계" 블록을
   미리 계산해서 얹지 않는다).
3. **`get_foreign_position_series()`는 회귀 없이 그대로**: "외국인" spot
   시리즈는 kospi+kosdaq 버퍼를 합산해서(시간 키 기준으로 매칭 — 같은
   warm 호출에서 항상 같은 시각에 같이 적립되므로 인덱스가 맞는다) 지금과
   동일한 모양으로 응답한다. "외인선물"은 그대로.
4. **프런트 — FlowSummaryModal(투자자별 수급 요약)**: 3M/1D 각 탭 안에
   `marketFilter` 토글(합계/코스피/코스닥, 기본 합계) 추가.
   - 3M: 지금처럼 kospi/kosdaq series를 각각 fetch해두고(이미 그렇게 하고
     있음), `marketFilter`에 따라 `mergeFlows(양쪽)`(합계) 또는 한쪽만
     그대로 쓰도록 분기.
   - 1D: `get_flow_series()`의 새 응답(kospi/kosdaq 분리)을 받아
     `marketFilter`에 따라 두 시장을 더하거나(합계) 한쪽만 쓰도록 분기
     (시간 축이 같은 warm 틱에서 나온 거라 그대로 맞춰 더하면 된다).
5. **ForeignPositionModal은 건드리지 않는다** — 이번 phase 범위 밖, 회귀
   테스트로 기존 동작 유지를 확인한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.10-1 ✅ | 백엔드 버퍼 분리 | `intraday_snapshot.py` 코스피/코스닥 버퍼 분리, `get_flow_series` 응답 변경, `get_foreign_position_series`는 합산 유지(회귀 없음) | 유닛테스트로 분리·합산 둘 다 검증 — **완료(2026-07-22)**, 외인 양손 회귀 테스트 포함 |
| 5.10-2 ✅ | 프런트 토글 | FlowSummaryModal 3M/1D 양쪽에 합계/코스피/코스닥 토글 | 코스닥만 선택 시 코스닥 수급만 표시, 외인 양손 모달은 그대로 — **완료(2026-07-22)**, Playwright로 Y축 스케일 재조정 확인(코스닥 단독 시 ±12억 vs 합계 ±160억) |

### Phase 5.11 — 평일 18:00 배치 misfire 버그 (2026-07-22 발견) ✅

사용자가 "개인 방향성(파생ETF) 차트가 07-15/07-20 이틀치뿐이라 이상하다"고
지적해 추적하다 발견한 심각한 운영 버그. `collectors/scheduler.py`의
`add_job`에 `misfire_grace_time`을 지정하지 않아 APScheduler 기본값(사실상
초 단위)이 적용됐다 — 이벤트 루프가 몇 분만 늦어도(도커 컨테이너 CPU 경합
등) 그날 18:00 배치 전체(11개 잡)가 예외/로그 없이 조용히 스킵된다.

**실증**: collect_log 전수 조회 결과 지난 일주일 중 11개 잡이 전부 완주한
날은 07-17·07-21 단 둘뿐이었는데, 둘 다 ran_at이 18:00대가 아니라 오후
3시대 — 전부 이 세션에서 사람(나)이 수동으로 `_run_all_jobs`를 직접
실행한 시각과 정확히 일치했다(§5.6-4 등). worker 컨테이너 로그를 타임스탬프까지
까보니 07-21 18:03:56 KST에 `"Run time of job ... was missed by 0:03:56"`
경고만 있고, `_run_all_jobs` 진입 시 무조건 찍히는 "scheduled batch
starting..." INFO 로그가 전혀 없었다 — 트리거는 맞았지만 실행 자체가
스킵된 것.

**수정**: `misfire_grace_time=3600`(1시간) 추가. 정시 실행보다 "그날 안에
한 번은 확실히 도는 것"이 하루 1회뿐인 배치에는 훨씬 중요하다. 회귀 방지
테스트(`test_daily_batch_scheduler.py`) 추가 — `misfire_grace_time`이
최소 30분 이상인지 고정.

**영향 범위**: 이번 세션 내내 반복됐던 "어제/그제 정보로 멈춰있다"류
지적(§5.6-4 지수/등락종목수, 오늘 §5의 ETF 파생 방향성 등) 중 상당수가
사실 이 버그가 근본 원인이었을 가능성이 높다 — 각 사례를 그때그때 수동
배치로 땜질했지만, 이 misfire_grace_time 수정이 향후 재발을 막는
근본 조치다. `net_inflow` 계열처럼 소급 불가능한 소스(§4.5-1)는 이미
지나간 날짜(07-16/07-18/07-19)를 복구할 수 없다 — 앞으로의 재발만 막는다.

**후속 실수 + 교훈(2026-07-23)**: 사용자가 "ETF 경유 수급 상위가 2일째
같은 정보 같다"고 재차 지적 — 확인해보니 **07-22 18:00 배치도 여전히
안 돌았다**. 원인은 이 수정 자체가 아니라 **배포 방식**이었다:
`worker` 컨테이너는 의도적으로 `--reload`가 없다(스케줄러 상태를
지키려고, §Phase 1 참고) — 그래서 `scheduler.py` 코드 파일은 고쳐져도
**이미 떠 있던 worker 프로세스는 재시작 전까지 옛 코드를 메모리에 그대로
쓴다**. 이 misfire 수정을 커밋한 게 07-22 09:19 KST였는데 worker는
07-21 09:41부터 계속 떠 있던 채였다 — 즉 수정이 파일로는 존재했지만
**단 한 번도 실행된 적이 없었다**(07-22 18:08 로그에 똑같은 "8분 25초
missed" 패턴이 재현돼 확인됨). `docker compose restart worker`로 재시작한
뒤에야 실제로 적용됐다(재시작 로그에 새 job 목록 12개 — Phase 5.14의
`intraday_compaction`도 이때 같이 뒤늦게 등록됨, 그것도 같은 이유로
미적용 상태였다).

**교훈**: **`worker` 서비스에 영향을 주는 코드(collectors/*, scheduler.py,
worker.py, live_refresh.py 등)를 고친 뒤에는 `docker compose restart
worker`를 반드시 해야 한다** — `backend`는 `--reload`가 있어 자동
반영되지만 `worker`는 아니다. 앞으로 이 카테고리 파일을 수정하면 세션
끝에 자동으로 반영됐다고 가정하지 말고 명시적으로 재시작을 확인한다.
(`backend`를 재생성/재시작하면 프런트-백엔드 도커 네트워크가 끊기는
문제와는 별개 — `worker`는 재시작해도 그 문제가 없다, HTTP를 안 서빙하기
때문.)

### Phase 5.12 — 업종·테마 트리맵 클릭 → 대장 종목 TOP10 (2026-07-22 사용자 제안)

사용자: "트리차트에서 해당 항목을 누르면 대장 종목을 찾을수 있게.. 해당
분류에서 탑10을 찾아서 넣는건 어때?" — 실측 결과 이미 이 프로젝트가 쓰는
`clients/naver_group.py`의 그룹 상세 페이지(`sise_group_detail.naver`)에
구성 종목별 데이터가 전부 있음을 확인(2026-07-22): 종목코드
(`<a href="/item/main.naver?code=131400">`)·종목명·등락률·거래대금까지
한 행에 다 나온다. 지금은 `fetch_group_value`가 거래대금 **합계**만
뽑고 개별 종목 정보는 버리고 있다 — 새 외부 소스 없이 파싱 함수만
추가하면 된다. 시가총액 컬럼은 이 소스에 없어(§4.6 3.6-3 기존 한계와
동일) "대장 종목" 기준은 **거래대금 내림차순**으로 한다.

**주의**: 그룹의 상세 페이지 조회에는 `no`(그룹 내부 ID)가 필요한데,
이건 목록 페이지(`fetch_group_snapshot`) 호출로만 얻을 수 있고 현재
`GroupSnapshot` DB 모델에도 저장되지 않는다 — 이름→no 매핑을 캐싱하거나
매 요청마다 목록을 다시 조회해야 한다.

**설계**:
1. `clients/naver_group.py`에 `fetch_group_constituents(group_type, no,
   limit=10) -> list[{"code","name","change_rate","value"}]` 신규 —
   기존 `_DETAIL_ROW_RE`/`_NUMBER_TD_RE` 재사용, 종목코드·종목명 추출
   정규식만 추가(`<a href="/item/main\.naver\?code=(\d+)">([^<]*)</a>`).
   거래대금 내림차순 정렬 후 상위 `limit`만 반환.
2. 새 라우터 `GET /api/groups/top-stocks?type=upjong&name=...&limit=10`
   — 이름→no 매핑은 인메모리 캐시(그룹 목록은 자주 안 바뀌므로 TTL
   길게, 예: 1일 또는 앱 수명 동안 1회) + 캐시 미스 시 목록 재조회.
   상세 페이지 결과는 몇 분(예: 5분) TTL 캐시 — 클릭할 때마다 새로
   불러올 필요 없고, 반복 클릭으로 소스에 과호출하지 않기 위함.
3. 프런트 — `GroupTreemap.jsx`에 박스 클릭 핸들러 추가(현재 없음, 순수
   시각화 컴포넌트) → 클릭 시 새 모달(`groupTopStocks` 타입)을 열어
   위 API를 호출, TOP10 리스트를 기존 `Top5RowTile`/`ValueRankTable`류
   패턴으로 렌더(종목명·등락률·거래대금). 행 클릭 시 기존 종목 상세
   모달로 이어지게(다른 랭킹 카드들과 동일한 관례).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.12-1 ✅ | 백엔드 | `fetch_group_constituents` + `GET /api/groups/top-stocks` + 이름→no 캐싱 | 실제 업종/테마 이름으로 TOP10(코드·이름·등락률·거래대금) 반환 확인 — **완료(2026-07-22)** |
| 5.12-2 ✅ | 프런트 | 트리맵 박스 클릭 → TOP10 모달, 행 클릭 → 종목 상세 | 트리맵 아무 박스나 클릭 시 그 분류의 실제 대장주 상위 10개 표시 — **완료(2026-07-22)**, Playwright로 반도체와반도체장비 클릭·종목 상세 연결까지 확인 |

### Phase 5.13 — 등락 종목수 1D 상승비율 추이 그래프 (2026-07-22 사용자 요청)

사용자: "등락 종목수를 50%를 기준으로 그래프로 만들수 없나? 오늘 오르는
종목이 많은지 적은지를 라인그래프로 보는거야 시간순으로.. 그래야 투심을
정확하게 보지.. 그냥 현재 오른종목 숫자만 보면 시간흐름을 놓쳐" — 지금
"등락 종목수" 타일은 순간 스냅샷(현재 상승/하락 개수)만 보여준다. §5.4-2/
§5.7에서 이미 만든 "장중 자체 샘플링 누적" 패턴(`intraday_snapshot.py`)을
그대로 재사용한다 — 새 외부 호출 없이 이미 60초 잡이 워밍하는
`_warm_breadth_live` 결과를 그대로 적립만 하면 된다.

**지표 정의**: 상승비율 = adv / (adv + dec) × 100(코스피+코스닥 합산,
보합(flat)은 분모에서 제외 — 사용자가 "50% 기준"이라고 명시했으니 상승
대 하락만의 비율이 중립점 50%에서 자연스럽게 시작하는 게 맞다). 60초마다
한 점씩 적립.

**설계**:
1. `intraday_snapshot.py`에 `record_breadth_snapshot(payload)` 신규 —
   `_warm_breadth_live`가 반환한 값(이미 60초 잡이 fetch 완료)을 받아
   상승비율을 계산해 새 시리즈("등락비율" 등 1개 키)에 append. 장 마감이면
   스킵(`record_flow_snapshot`과 동일 원칙). `collectors/live_refresh.py`의
   60초 잡에서 `_warm_breadth_live` 호출 직후 배선(새 외부 호출 없음).
2. `get_breadth_series()` 신규 — `{"date", "series": [{"time","value"}...],
   "market_closed"}` 반환(플로우 시리즈와 동일한 모양).
3. 새 라우트 `GET /api/markets/breadth/intraday-accumulated`.
4. 프런트 — "등락 종목수" KpiTile의 상세 모달(BreadthModal)에 1D 탭 추가
   (기존 FlowSummaryModal의 1D/3M 토글 패턴 재사용). 1D 탭은 라인차트 +
   **y=50 기준선**(ReferenceLine, IntradayFlowChart의 y=0 기준선 패턴과
   동일) — 50 위/아래로 상승 우세/하락 우세가 한눈에 보이게. 값 포맷은
   억원이 아니라 "%"(기존 `eokLabel` 재사용 불가, 새 포맷터 필요).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.13-1 ✅ | 백엔드 | `record_breadth_snapshot`/`get_breadth_series` + 라우트, live_refresh 60초 잡 배선 | 장중 60초마다 상승비율 한 점씩 실제로 쌓임 — **완료(2026-07-22)** |
| 5.13-2 ✅ | 프런트 | BreadthModal에 1D 라인차트 + 50% 기준선 | 시간순 상승비율 추이가 50% 선 기준으로 보임 — **완료(2026-07-22)**, mocked 데이터로 차트 렌더 확인(장마감 시점이라 실데이터는 빈 상태) |

### Phase 5.14 — 장중 누적 데이터 DB 영속화 + 다운샘플링 (2026-07-22 사용자 요청)

사용자: "정보를 흘려 보내는게 문제야.. 이전 정보는 볼 수 있어야 하자나...
정보에 대해서 실시간 처리 하고.. 압축해서 저장해 놓는 방법을 고안해야
할 것 같아.. 왜 아까운 정보를 흘려 보내지? 무턱대고 정보를 추가만 하면..
비대해 지니 차후 압축으로 정리해 놔야 할 것 같아.. 다른 서비스들은 어떻게
처리를 하고 있지?"

`intraday_snapshot.py`가 지금까지 순수 메모리 버퍼(재배포마다 소실, §5.6
사고 원인)였던 세 기능(투자자별 수급 1D/외인 양손 1D/등락비율 1D, §5.4-2·
§5.9-2·§5.13)을 전부 **DB 영속화 + 다운샘플링**으로 전환한다. 사용자
확인: 최근 7일은 원본(60초 틱) 그대로, 8일 전부터는 15분 단위로 압축.

**참고(다른 서비스 사례, 사용자 질문에 대한 답)**: TradingView/증권사
HTS는 최근 며칠만 1분봉을 주고 그 이상 과거는 5분봉·일봉만 준다.
Prometheus/Grafana도 최근 데이터는 원본, 오래된 건 시간당 평균으로
룰업(rollup)한다 — "최근 고해상도, 과거 저해상도" 다운샘플링이 업계
표준이다. 이 프로젝트가 이미 index_ohlcv/stock_ohlcv에 쓰는 "일봉" 개념도
근본적으로 같은 압축 원리다. docker-compose의 db 이미지가 TimescaleDB지만
이 프로젝트는 아직 hypertable 등 Timescale 전용 기능을 쓴 적이 없다 —
이번에도 일반 Postgres 테이블 + 배치 압축(plain SQL)으로 간다(더 단순하고
기존 패턴과 일관됨, Timescale 전용 기능은 필요해지면 나중에 고려).

**설계**:
1. **신규 테이블** `intraday_sample(series_key, time, value, resolution_seconds)`
   — PK `(series_key, time)`. `series_key`는 8종 고정 문자열: 투자자별 수급
   6개(`flow_kospi_개인`/`flow_kospi_외국인`/`flow_kospi_기관계`/
   `flow_kosdaq_개인`/`flow_kosdaq_외국인`/`flow_kosdaq_기관계`) + 외인선물
   1개(`futures_외국인`) + 등락비율 1개(`breadth_ratio`). "외인 양손"의
   현물(spot) 시리즈는 저장하지 않는다 — 지금처럼 `flow_kospi_외국인`+
   `flow_kosdaq_외국인`을 시간 매칭으로 합산해 조회 시점에 계산한다(§5.10
   에서 이미 검증된 방식 그대로, 중복 저장 안 함). `resolution_seconds`는
   원본 0, 압축 후 900(15분).
2. **기록부 재작성** — `intraday_snapshot.py`의 `record_flow_snapshot`/
   `record_futures_flow_snapshot`/`record_breadth_snapshot`이 이제 메모리
   append 대신 `session`을 받아 `intraday_sample`에 INSERT(+즉시 commit,
   `collectors/base.py`의 커밋 관례 참고). `_buffers`/`_buffer_date`/
   `_reset_if_new_day`/`MAX_POINTS_PER_SERIES`는 전부 제거 — 더는 메모리에
   아무 것도 안 든다.
3. **조회부 재작성** — `get_flow_series`/`get_foreign_position_series`/
   `get_breadth_series`가 이제 `session`과 `days`(기본 1 = 오늘만, 과거
   조회 시 늘림, 상한 30 정도)를 받아 DB를 쿼리한다. 반환 모양(`series`
   구조, 필드명)은 최대한 지금과 동일하게 유지해 프런트 변경을 최소화한다.
4. **다운샘플링 배치 잡** — 새 collector `collectors/intraday_compaction.py`,
   REGISTRY에 등록(18:00 배치에 같이 돎). `resolution_seconds=0`이고
   `time < now() - 7일`인 행을 `series_key`+15분 버킷으로 묶어 평균값을
   `resolution_seconds=900`로 upsert한 뒤, 방금 압축한 원본 행을 삭제한다.
   이미 압축된 구간을 다시 건드리지 않아 매일 돌아도 안전(idempotent) —
   압축 대상은 항상 `resolution_seconds=0`인 것만이므로 재실행해도 같은
   행을 두 번 압축하지 않는다.
5. **API**: 기존 3개 라우트(`/api/markets/flow/intraday-accumulated` 등)에
   `days` 쿼리 파라미터 추가(기본 1, 기존 동작 그대로 유지). `GET
   /api/markets/breadth/intraday-accumulated?days=14` 처럼 과거 조회 가능.
6. **프런트**: 세 모달(FlowSummaryModal/ForeignPositionModal/BreadthModal)의
   1D 탭에 기간 선택(예: 1일/7일/30일 토글 또는 기존 `PeriodPicker` 재사용)
   추가 — 7일 넘어가면 자동으로 15분 단위 점이 섞여 나오지만 차트는
   똑같이 그리면 된다(해상도가 달라도 문제없이 렌더되게).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.14-1 ✅ | DB 스키마 | `intraday_sample` 모델(models.py) + 마이그레이션(`a22f6b66dffe_intraday_sample_table.py`) | 테이블 생성 확인 — **완료(2026-07-22)**, `\d intraday_sample`로 PK(series_key, time) 확인 |
| 5.14-2 ✅ | 기록/조회 재작성 | 세 record_*/get_*가 메모리 대신 DB 사용(collectors/intraday_snapshot.py 전면 재작성, live_refresh.py 세션 배선) | 재배포해도 오늘치 데이터 안 사라짐(핵심 검증) — **완료(2026-07-22)**, `docker compose restart backend` 전후로 `GET .../intraday-accumulated` 응답이 동일함을 실측 확인 |
| 5.14-3 ✅ | 다운샘플링 배치 | 7일 지난 원본을 15분 단위로 압축(collectors/intraday_compaction.py 신규, REGISTRY 등록) | 배치 실행 후 오래된 원본 삭제 + 압축본 존재 확인 — **완료(2026-07-22)**, `/api/admin/collect/intraday_compaction` 실행으로 4행(60초틱)→2행(15분 평균) 압축 + 원본 삭제 + 재실행 시 멱등(0행) 확인 |
| 5.14-4 ✅ | API + 프런트 기간 선택 | `days` 파라미터(routers/markets.py), 3개 모달(FlowSummaryModal/ForeignPositionModal/BreadthModal)에 1일/7일/30일 토글칩 | 7일/30일 선택 시 과거 데이터 표시 — **완료(2026-07-22)**, Playwright로 세 모달 모두 토글 클릭 시 재조회 + "MM/DD HH:MM" 포맷 렌더 확인 |

### Phase 5.15 — 검증 기반 시장 우세 판정 + 종목 연결 (2026-07-23 사용자 전략)

**배경**: 사용자가 "지금까지 만든 게 쓸모가 없는 게 문제, 매몰비용 신경 쓰지 말고
쌓은 걸 활용하자"고 지적 — 뉴스·공시(정성적) 대신 이미 쌓인 숫자로 먼저 검증하기로
합의. `index_ohlcv`/`market_flow`에 이미 ~3년치(2023-07-18~) 일별 데이터가 있어
실제 백테스트가 가능했다. 메인 세션이 직접 쿼리로 4개 가설을 검증했고, 결과를
아래에 남긴다 — **이 수치들은 일회성이 아니라 §5.15-1의 정식 백테스트 함수로
승격해 데이터가 쌓일 때마다 재계산되게 한다.**

#### 검증 결과 (2026-07-23, n은 표본 거래일수)

1. **백워데이션(선물<현물) → 다음날 지수 하락? — 근거 없음.**
   백워데이션 162일: 다음날 평균 +0.266%, 하락확률 43.8%. 콘탱고 567일: 평균
   +0.119%, 하락확률 43.0%. 거의 차이 없음(오히려 백워데이션 쪽이 평균은 더
   높음) — §4.5-5에서 "차익 매도 유의" 배지를 근거 없다며 이미 문구를
   순화했는데(중립 계기판 원칙, 2026-07-22), 이번 실측으로 **배지 자체를
   제거해도 된다는 근거**가 생겼다.
2. **외인 선물(K200) 연속 순매수/매도일수 → 다음날 코스피 방향 — 약한 신호.**
   베이스라인(평균 +0.151%, 상승확률 56.8%, n=731) 대비 "2일 연속매도"만
   뚜렷하게 약세(평균 -0.403%, 상승확률 50.6%, n=85) — 3일+ 매도는 다시
   베이스라인 근처로 돌아옴(평균 0.001%, n=108), 매수 쪽은 베이스라인과
   큰 차이 없음. 일관성이 약해 "약한 신호"로만 채택.
3. **코스피/코스닥 × 외국인/기관 연속 순매수·매도일수 → 다음날 그 시장 방향
   — 코스닥·외국인만 뚜렷, 나머지는 노이즈.**
   - **코스닥 외국인**(베이스라인 평균 -0.006%, 상승확률 51.6%, n=731):
     3일+매수 평균 **+0.522%**(상승확률 65.2%, n=69), 1일매수 +0.225%(59.3%,
     n=182), 1일매도 -0.181%(47.0%, n=183), **2일매도 -0.463%**(41.8%,
     n=98) — 방향이 바뀔 때마다 일관되게 부호가 맞음. **가장 신뢰도 높은
     패턴**, §5.10(코스피/코스닥 분리)이 정확히 맞는 방향이었음을 실증.
   - 코스피·외국인, 코스피·기관, 코스닥·기관은 버킷 간 부호가 들쭉날쭉해
     신호로 채택하지 않는다(예: 코스피·기관 "2일매도"는 오히려 평균
     +0.554%인데 "3일+매도"는 다시 0 근처로 — 일관성 없음).
4. **스켈핑 스코어 → 실제 수익률(§5.7), 등락비율 극단값 → 되돌림(§5.13) —
   표본 부족(각각 2일치·3일치)으로 아직 결론 불가.** §5.14로 DB 영속화를
   고쳐뒀으니 앞으로 자동으로 쌓인다 — 몇 주 뒤 재검증.

#### 사용자 제안(실시간 활용 전략, 2026-07-23)

"코스피, 코스닥 현물 상황 + 선물 동향 + 수급을 보고, 지금 유입이 잘 되는
시장에서 유입이 잘 되는 종목을 찾아 거래한다" — 위 3번 검증 결과(코스닥
외국인 연속매수/매도)를 1차 필터로 삼아 "지금 어느 시장이 유리한지" 판정하고,
그 시장의 기존 종목 랭킹 카드(거래대금 상위/실시간 관심 TOP5/스켈핑 후보)로
바로 연결한다. **정직성 원칙**: 코스닥·외국인만 근거가 있고 나머지(코스피
전반)는 신호가 약하다는 걸 판정 결과에 그대로 노출한다 — 억지로 코스피도
판정해서 "있어 보이게" 만들지 않는다.

**설계**:
1. **백테스트 함수 승격** — `app/quant/regime_backtest.py`(신규): 오늘
   메인 세션이 애드혹 스크립트로 돌린 로직(스트릭 계산 + 버킷별 평균수익률/
   상승확률/표본수)을 정식 함수로 만든다. `compute_streak_buckets(session,
   market, investor) -> list[{streak_bucket, n, avg_return_pct,
   positive_rate_pct}]` 같은 시그니처. 순수 계산부는 DB 세션 인자로 받아
   언제든 재계산 가능해야 한다(§5.7 track-record와 같은 "쌓일수록 갱신"
   철학).
2. **오늘의 스트릭 계산** — 어제까지 확정된 `market_flow`(코스피/코스닥 ×
   외국인/기관) 스트릭 + 오늘 `flow/live`의 잠정 방향을 반영해 "지금 몇 일째
   연속인지" 계산.
3. **API** `GET /api/markets/regime` — 코스피/코스닥 각각의 현재 스트릭 +
   그 스트릭 구간의 백테스트 통계(1번에서 계산) + 종합 판정(코스닥우세/
   코스피우세/중립 — **코스닥·외국인 신호만 판정 근거로 쓰고 나머지는
   참고 수치로만 노출**, 판정 이유를 문장으로 설명).
4. **프런트** — 대시보드에 "지금 유입 우세" 배너/카드 신설: 판정 결과 +
   근거(스트릭 일수, 과거 상승확률·표본수) 표시. "종목 랭킹 요약" 섹션에
   판정된 시장으로 필터하는 버튼(예: "코스닥만 보기") 추가 — 거래대금
   상위/실시간 관심 TOP5/스켈핑 후보 3개 카드가 그 시장 종목만 보이게.
   **문구는 항상 관찰+확률로 서술**("코스닥 외국인 3일 연속 매수 중 —
   과거 이 구간 다음날 상승확률 65%(n=69)"), "사라", "지금이 기회" 같은
   명령형 금지(§5 전체 원칙).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.15-1 ✅ | 백테스트 함수 | `regime_backtest.py` — 스트릭·버킷 통계 계산을 재사용 가능한 함수로 | 오늘 애드혹 결과와 동일한 수치가 함수 호출로 재현됨 — **완료(2026-07-23)**, 코스닥·외국인 baseline/버킷 수치 전부 일치 확인 |
| 5.15-2 ✅ | 오늘의 판정 API | `GET /api/markets/regime` — 현재 스트릭 + 백테스트 통계 + 판정 | 코스닥 외국인 스트릭이 실시간 반영, 코스피는 "신호 약함" 명시 — **완료(2026-07-23)**, 코스피 3일 연속매수(53.9%)로도 "코스피우세" 안 뜸 확인 |
| 5.15-3 ✅ | 프런트 배너 + 필터 연결 | "지금 유입 우세" 카드 + 종목 랭킹 3종 시장 필터 버튼 | 판정된 시장 클릭 시 3개 카드가 그 시장으로 필터링 — **완료(2026-07-23)**, 백워데이션 배지 제거 포함 |

**후속 발견(2026-07-23, 구현 검증 중)**: 테스트 스위트 자체가 실제 운영
데이터를 훼손하는 버그를 발견·수정했다 — `test_intraday_compaction.py`가
"실 데이터와 안 겹치게" 2099년을 TEST_DAY로 썼는데, `compact_intraday_samples`
가 series_key로 스코프하지 않는 전역 함수라 "2099년 기준 8일 이전"이 사실상
"모든 실제 2026년 데이터"에 걸려버렸다 — 테스트를 돌릴 때마다 그날 막 쌓인
운영 데이터(원본 60초 틱)가 조기에 15분 평균으로 압축돼버리는 사고였다(실측:
오늘 새벽 원본 32건이 이미 조기 압축됨, 되돌릴 수 없음 — 손실은 해상도
저하뿐이라 치명적이진 않으나 반복되면 안 됨). `compact_intraday_samples`에
`series_keys` 필터 파라미터를 추가해(기본 None=전체, 운영 동작 그대로) 테스트가
자기 series_key만 스코프하도록 고쳤다 — 재실행해도 실데이터 압축 건수가 더
안 늘어나는 것 확인.

### Phase 5.16 — 종목 상세: 개인 수급 "집계 중" 라벨 + 회전율 추가 (2026-07-23)

사용자 제보 2건. **① 개인 0원**: 실측(ka10059 직접 호출) 결과 오늘(2026-07-23)
날짜의 `ind_invsr`(개인)만 소스 자체가 0을 반환 — 외국인(`frgnr_invsr`)·
기관계(`orgn`)는 오늘도 실제 값이 들어온다. 과거 날짜(07-21/07-22)는 개인도
정상적으로 채워져 있어(-940,343/-109,576) 파싱 버그가 아니라 **개인 수급이
당일 중에는 소스에서 아직 집계되지 않는 구조적 특성**으로 보인다(정확한 집계
시점은 미확인 — 장마감 후인지 D+1인지). 코드로 억지로 채우지 않고, 화면에서
"진짜 0"과 "아직 집계 안 됨"을 구분되게 라벨링한다(§ 전체 원칙 "정직한 표시").
**② 회전율 부재**: 종목 상세 모달에 회전율이 아예 없다 — `value_rank` 테이블에
이미 있는 회전율(거래대금 상위 등에서 쓰는 것과 동일 계산)을 그대로 가져다
쓰면 된다(새 소스 불필요, `value_rank`는 상위 종목만 있어 없는 종목도 있을 수
있음 — 그 경우 정직하게 "데이터 없음").

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.16-1 ✅ | 개인 "집계 중" 라벨 | 오늘 날짜 + 개인 net_value=0 + 다른 투자자군은 0 아님 → "집계 중" 표시(진짜 0과 구분) | 실제 0원인 날/종목과 구분되게 렌더 — **완료(2026-07-23)**, 삼성전자로 실측 확인(개인 "집계 중" vs 외국인 1,390억/기관계 -325억) |
| 5.16-2 ✅ | 회전율 추가 | `/api/stocks/{code}/series`에 `value_rank` 최신 회전율 조인, 종목 상세 모달에 표시 | 값 있으면 %, 없으면 생략 — **완료(2026-07-23)**, 삼성전자 0.38%(07-22) 확인, value_rank 미등재 종목은 turnover:null 확인 |

### Phase 5.17 — 수급 가속도(실시간 반응성 지표) (2026-07-23 사용자 제안)

사용자: "그냥 평균값으로 좋다 나쁘다가 아니라.. 기준점에서 변동에 대한 반응성을
지표로 실시간으로 계속 뭔가 대응해 줘야 하지 않을까?" — §5.15의 "며칠 연속
매수/매도" 스트릭은 하루 단위 이산값이라 오늘 하루 안에서 매수/매도 속도가
빨라지는지 느려지는지는 전혀 못 본다. §5.14로 어제부터 쌓기 시작한 장중 60초
틱(`intraday_sample`)이 정확히 이걸 계산할 재료다. 사용자 확인: 스트릭(느리지만
검증된 신호)과 가속도(빠르지만 아직 검증 안 된 신호)를 합치지 않고 **따로**
보여준다 — 가속도는 처음엔 그냥 숫자만 보여주고(과거 기준 없음), 데이터
쌓이면 나중에 정규화(§5.15처럼 검증)를 고려한다.

**지표 정의**: `intraday_sample`의 값은 "오늘 누적 순매수"(계속 오르내리는
절대 수준, `_warm_flow_live`가 ka10051의 당일 누적치를 그대로 담아온다) —
그래서 시간 구간의 차분이 곧 그 구간의 순매수 "속도"다.
- `recent_velocity` = 지금 값 − 30분 전 값(그 구간 순매수 속도)
- `prior_velocity` = 30분 전 값 − 60분 전 값(그 이전 구간 속도)
- `acceleration` = `recent_velocity` − `prior_velocity` — **양수면 순매수 속도가
  빨라지는 중(더 강하게 사거나 덜 팔거나), 음수면 느려지는 중**(부호 일관된
  단일 스케일이라 해석이 간단하다)
- 오늘 아직 60분치 틱이 안 쌓였으면(장 시작 직후 등) "데이터 부족"으로 응답,
  억지로 계산하지 않는다.

**설계**:
1. `app/quant/regime_backtest.py`(같은 파일 재사용, 성격이 비슷함) 또는
   신규 `app/quant/flow_acceleration.py`에 `compute_flow_acceleration(session,
   series_key, now, window_minutes=30) -> dict | None` 추가 — `intraday_sample`
   에서 지금/30분전/60분전 시점에 **가장 가까운 이전 틱**(정확히 그 시각의
   틱이 없을 수 있음, `time <= target` 중 최댓값)을 찾아 위 계산. 데이터
   부족이면 None.
2. `GET /api/markets/regime` 응답에 각 조합(코스피/코스닥 × 외국인/기관계)마다
   `acceleration` 필드 추가(위 4개 재사용 — series_key는 `flow_kospi_외국인`
   등, §5.14/§5.15에서 이미 쓰는 것과 동일). 새 외부 호출 없음(DB 조회만),
   기존 60초 캐시에 그대로 얹는다.
3. 프런트 — 기존 "지금 유입 우세" 카드의 콤보 타일(4개)에 가속도 줄 추가:
   "최근 30분 순매수 +12억(직전 30분 대비 가속)" / "…(감속)" / "데이터 부족"
   중 하나. 색은 §5 원칙대로 중립 톤(등락 색과 안 겹치는 계열, 기존
   `.regime-combo-reversal` 스타일 참고) — "좋다/나쁘다" 판단 문구 금지,
   관찰 서술만.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.17-1 ✅ | 가속도 계산 함수 | 신규 `app/quant/flow_acceleration.py`의 `compute_flow_acceleration` — 지금/30분전/60분전 각각 "그 시각 이전 가장 가까운 틱"(time<=target desc limit 1) 조회 후 속도·가속도 계산, 셋 중 하나라도 없으면 None | 실제 오늘 데이터로 가속/감속 값이 정확히 계산됨 — **완료(2026-07-23)**, 실 DB로 코스피/코스닥 × 외국인/기관계 4개 조합 전부 값 산출 확인(예: `flow_kosdaq_외국인` recent_velocity=194.0/prior_velocity=227.0/acceleration=-33.0, 단위 백만원) |
| 5.17-2 ✅ | API + 프런트 | `routers/markets.py` `_compute_regime_combo`에 `acceleration` 필드 추가(series_key=`flow_{market}_{investor}`), `DashboardPage.jsx` 콤보 타일에 "최근 30분 순매수 속도 {부호}{억원}(가속/감속/속도 유지)" 또는 "가속도 데이터 부족(적립 중)" 표시(`.regime-combo-reversal` 스타일 재사용) | 60초마다 갱신되는 실시간 가속도가 화면에 보임 — **완료(2026-07-23)**, curl로 `/api/markets/regime` 4개 콤보 전부 acceleration 필드 확인 + Playwright로 "지금 유입 우세" 카드 4개 타일 모두 가속도 줄 렌더 확인(장중 실데이터라 4개 전부 실값, None 분기는 별도 단위테스트로 검증) |

### Phase 5.18 — 코스피/코스닥 쏠림 비율 추이 (2026-07-23 사용자 요청)

사용자: "외인, 기관이 적극적으로 매수를 해야 코스피, 코스닥이 오르는거 같아..
코스피로 쏠리는지 코스닥으로 쏠리는지 분포되는지도 알아야 해... 오늘은
대체로 골고루 수급이 퍼지는거 같고" + "이게 추이 분석으로 가야해 아까까진
골고루 펼쳐졌는데 점점 쏠리거나 하락추세로 변경될 수 있으니.. 그당시의
수치만 보여주면 안 된다는거야.. 추이 그래프가 있어야 해."

**실측 확인(2026-07-23 12:52 KST)**: 사용자 관찰이 맞았다 — 코스피 상승796:
하락104(87%), 코스닥 상승1314:하락367(78%)로 양쪽 다 광범위한 상승. 다만
외국인 순매수는 코스피(187.9억)에 코스닥(4.6억)보다 절대금액으로 압도적으로
쏠려있었다 — "골고루 오르지만 돈은 코스피에 더 쏠린다"는 게 동시에 사실.

**확산도(얼마나 골고루 오르는지) 추이는 이미 있다** — §5.13 "등락 종목수"
모달의 1D 추이(상승비율 50% 기준선)가 정확히 이 지표다, 재작업 불필요.
**이번엔 "코스피/코스닥 쏠림 비율" 추이만 신규**로 만든다.

**지표 정의**: 쏠림% = |코스피 활동량| / (|코스피 활동량| + |코스닥 활동량|)
× 100, 활동량 = |외국인 순매수| + |기관계 순매수|(방향과 무관하게 "어디에
돈이 몰리는지"를 보는 것이라 절댓값 사용 — 사용자가 "외인/기관이 적극
매수해야 오른다"고 했으니 이 둘을 "스마트 머니"로 묶는다). 50%=균등 분산,
100%=코스피 완전 쏠림, 0%=코스닥 완전 쏠림 — §5.13 등락비율과 동일하게
50% 기준선을 쓰는 게 자연스럽다.

**설계**: 새 저장소 불필요 — `intraday_sample`에 이미 있는
`flow_kospi_외국인`/`flow_kospi_기관계`/`flow_kosdaq_외국인`/
`flow_kosdaq_기관계` 4개 시리즈를 시간 매칭으로 조합해 조회 시점에
비율을 계산한다(§5.10의 "외인 양손 spot = kospi+kosdaq 외국인 시간매칭
합산"과 같은 패턴).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.18-1 ✅ | 쏠림 비율 조회 함수 | `intraday_snapshot.py`에 4개 시리즈를 시간매칭해 쏠림%를 계산하는 함수 추가 | 오늘 실데이터로 정확한 쏠림% 시계열 산출 — **완료(2026-07-23)**, 228개 포인트로 95%대 코스피 쏠림 확인(외국인 수급 절대금액 비교와 방향 일치) |
| 5.18-2 ✅ | API + 프런트 | `GET /api/markets/flow-concentration/intraday-accumulated` + 1D 추이 차트(50% 기준선, `BreadthRatioChart` 패턴 재사용) | 대시보드에서 쏠림 추이가 시간순 그래프로 보임 — **완료(2026-07-23)**, "코스피/코스닥 쏠림" 카드+모달(현재/1D 추이) Playwright로 확인, 오전 내내 95~100% 쏠림 유지 추이 확인 |

### Phase 5.19 — 쏠림 비율 시총 편향 보정 (2026-07-23 사용자 지적, 5.18 직후)

사용자: "생각해보니 코스피, 코스닥 단순 쏠림 비교는 시총 차이가 너무 생겨서
코스피로만 발생할거야.. 전일 비례 코스피에서 코스피, 코스닥에서 코스닥..
쏠림 가중 차이를 알아야 해."

**문제**: §5.18 지표(`쏠림% = 코스피_활동량/(코스피+코스닥_활동량)×100`)는
절대 금액을 직접 비교한다. 코스피 시장 규모(시총·거래대금)가 코스닥보다
구조적으로 훨씬 커서, "오늘 특별히 코스피에 쏠렸다"와 "그냥 평소에도
코스피가 원래 더 크다"를 구분하지 못한다 — 평범한 날에도 90%대가 나올
가능성이 높아 변별력이 없다(실측: 오전 내내 95~100% 고정, 이게 "이례적
쏠림"인지 "원래 그런 것"인지 이 지표만으로는 알 수 없었다).

**해결**: 각 시장을 절대금액이 아니라 **"그 시장 자신의 평소 활동량 대비
오늘 몇 배인지"**로 먼저 정규화한 뒤 비교한다.

- `평소_활동량(시장)` = `market_flow`에서 최근 20거래일(확정치)의
  일별(|외국인 순매수|+|기관계 순매수|) 평균 — `regime_backtest.py`에
  `compute_activity_baseline(session, market, days=20)` 신규 추가, 기존
  `compute_baseline`(다음날 수익률용)과 나란히 같은 파일에 둔다.
- `오늘_배율(시장)` = `오늘_활동량(시장) / 평소_활동량(시장)` — 오늘_활동량은
  §5.18과 동일한 계산(intraday_sample 4개 series_key 시간매칭).
- `가중쏠림% = 코스피_배율 / (코스피_배율 + 코스닥_배율) × 100` — 50%=양쪽
  다 "평소 대비" 똑같이 늘거나 줄었다, 코스피_배율이 상대적으로 더 크면
  "코스피가 평소보다 유독 더 활발"이라는 뜻.
- **단위가 달라도 무관**: `intraday_sample`(오늘 활동량, 단위 A)과
  `market_flow`(평소 활동량, 단위 B)가 다른 단위여도 상관없다 — 단위 배율은
  두 시장에 동일하게 곱해지는 공통 상수라 비율(분자/분모) 계산에서 그대로
  약분된다. 정확한 단위 일치를 신경 쓸 필요가 없다는 뜻(수학적으로 증명
  가능 — 구현 시 주석으로 남긴다).
- 베이스라인이 없으면(market_flow에 해당 시장 데이터가 전혀 없음, 실전에선
  거의 발생 안 함 — 3년치 있음) 그 틱은 건너뛴다(§5.18과 동일하게 "억지로
  채우지 않는다" 원칙 유지).
- 7일/30일 조회에서도 베이스라인은 "지금 시점 최근 20거래일" 하나로
  통일해서 전체 구간에 적용한다(과거 시점마다 그때의 20일 베이스라인을
  다시 계산하는 것보다 단순하고, 베이스라인이 몇 주 사이 급변하지 않는다는
  전제하에 실용적으로 충분하다 — 정밀도보다 단순성 우선).

**중복 계산 방지**: `GET /api/markets/regime`이 이미 60초 TTL로 시장별
루프를 돌며 `compute_baseline`을 호출하고 있으니(routers/markets.py
`_warm_regime`), 같은 루프에서 `compute_activity_baseline`도 같이 호출해
`kospi`/`kosdaq` 응답 안에 `activity_baseline` 필드로 얹는다 — 프런트가
이미 1분 티어에서 폴링 중인 `regime`을 그대로 재사용해 KPI 타일/모달
"현재" 탭 계산에 쓸 수 있다(새 API 호출 없음, §5.18의 "이미 fetch한 값
재사용" 관례 유지). `flow-concentration/intraday-accumulated` 엔드포인트는
자체적으로 `compute_activity_baseline`을 한 번 호출해 1D 시계열 계산에
쓴다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.19-1 | 활동량 베이스라인 함수 | `regime_backtest.py`에 `compute_activity_baseline(session, market, days=20)` 추가 — `market_flow`에서 최근 20거래일 (|외국인|+|기관계|) 일별 합의 평균 | 실 DB로 코스피/코스닥 각각 평소 활동량(억원 단위)이 산출되고, 코스피 평소값이 코스닥 평소값보다 몇 배 큰지(=시총 편향의 크기) 확인 |
| 5.19-2 | regime 응답에 얹기 | `_warm_regime`의 market 루프에서 `compute_activity_baseline` 같이 호출, `kospi`/`kosdaq` 딕셔너리에 `activity_baseline: {"n", "avg_daily_activity"}` 필드 추가 | `GET /api/markets/regime` curl로 두 시장 모두 activity_baseline 필드 확인 |
| 5.19-3 | 쏠림 계산 정규화 | `get_market_concentration_series`가 `kospi_baseline`/`kosdaq_baseline` 인자를 받아 배율로 정규화 후 비율 계산(둘 중 하나라도 없으면 그 틱 스킵), 라우터가 `compute_activity_baseline` 호출해 전달 | 오늘 실데이터로 정규화 전/후 쏠림% 비교 — 절대금액 비교(95~100%)와 다른(더 50%에 가까운, 또는 반대로 더 극단적인) 값이 나올 수 있음을 실측으로 확인 |
| 5.19-4 | 프런트 정규화 반영 | `computeConcentration(flowLive, baseline)`이 `regime.kospi.activity_baseline`/`regime.kosdaq.activity_baseline`을 받아 배율 계산, KPI 타일/모달 "현재" 탭 3곳 모두 반영, 모달 설명 문구를 "평소 대비 배율 비교"로 갱신 | Playwright로 "코스피/코스닥 쏠림" 카드+모달이 새 정의로 렌더되고 배율(예: "코스피 평소 대비 N배 · 코스닥 평소 대비 M배") 표시 확인 |

### Phase 5.20 — 종목별 당일 수급 유입 스크리닝 → 스켈핑 스코어 반영 (2026-07-23 사용자 요청)

사용자: "알테오젠 수급으로 들어오는거 같거든.. 오늘 같은날 수급 받는걸
찾는건 없을까? 지금 우리가 수급이 어디에서 어디로 가는지 분석하고
있잖아.. 당일 스켈핑 추천을 하자."

**문제**: 지금까지 §5.15~§5.19가 분석한 수급은 전부 **시장 전체**(코스피/
코스닥 합계) 단위였다 — 개별 종목 수준에서 "오늘 외국인/기관 돈이 어디로
들어오는지"는 스크리닝하지 못했다. 기존 "스켈핑 후보"
(`app/quant/screener.py::compute_scalp_scores`)도 등락률·회전율·거래대금
순위·관심순위 4개뿐이라 **수급(외국인/기관 순매수)이 전혀 안 들어간다** —
지금 프로젝트가 가장 공들여 쌓아온 재료가 정작 스켈핑 추천에는 반영이
안 되고 있었다는 뜻이다.

**왜 지금까지 없었나(중요한 선행 조사, 재조사 불필요)**: `routers/flow_rank.py`
모듈 docstring "flow-rank/live는 만들지 않는다" / "키움 TR(ka10065/ka90009)
대체 재검토" 절에 이미 결론이 나 있다 — **시장 전체를 한 번에 보여주는
"외국인/기관 순매수 상위 랭킹" 소스는 네이버·키움 둘 다 장중 실시간 갱신이
안 된다**(2영업일 이상 지연 또는 값이 안 바뀜, 2026-07-20/21 실측 확정).
이번엔 그 랭킹 TR이 아니라 **종목별 개별 조회 TR(`ka10059`, 종목별
투자자기관별요청)을 후보 종목마다 순회 호출**하는 다른 방법을 쓴다 — 이미
`routers/stocks.py`가 종목상세에서 온디맨드로 쓰고 있고(§5.16 "개인 0원"
조사에서 확인했듯 외국인/기관은 당일 실시간 값이 나온다, 개인만 0), 이걸
스켈핑 후보군(이미 있는 값-랭크 상위 종목, 최대 200개)에 대해 주기적으로
전부 순회하면 "그 시각 기준 외국인+기관 당일 누적 순매수"를 종목별로
얻을 수 있다.

**설계**:

1. **후보군**: `routers/flow_rank.py::_warm_value_rank_live()`가 이미 캐시해
   둔 코스피+코스닥 거래대금 상위(최대 200개, ETF 제외) — `scalp-candidates`가
   쓰는 후보군과 동일(새 유니버스 아님, §5.2 "신규 수집 불필요" 원칙 계승).
2. **신규 주기 잡(10분 티어)**: `collectors/live_refresh.py`에 세 번째
   인터벌 잡 `_run_stock_flow_scan`(`STOCK_FLOW_SCAN_INTERVAL_SECONDS = 600`)을
   추가한다. 후보군 코드마다 `KiwoomClient.stock_investor_daily(code)`(ka10059)를
   순회 호출해 `routers/stocks.py`의 기존 `_parse_ka10059_rows`/
   `_upsert_flow_rows`를 그대로 재사용, `stock_flow` 테이블(스키마 변경 없음,
   종목상세가 이미 쓰는 그 테이블)에 upsert한다. NXT 게이트(`is_nxt_closed`,
   개별 종목이라 08:00~20:00) — attention/value-rank와 동일 기준.
   **중요(실제 외부 API 안전장치)**: 키움 클라이언트의 rate limiter(`_bucket`,
   1req/s)는 **인스턴스 속성**이라 종목마다 새 `KiwoomClient()`를 열면 매번
   토큰 버킷이 리셋돼 사실상 무제한 버스트가 되어 버린다 — 반드시 **스윕
   전체를 위해 `KiwoomClient()` 인스턴스 하나만 열고** 그 안에서 최대 200개
   종목을 순차 호출한다(1req/s면 최악 200초 ≈ 3.3분, 10분 창 안에 여유).
3. **읽기**: `routers/scalp.py`에 `_stock_flow_lookup(session, codes)` 추가 —
   `stock_flow`에서 오늘 날짜 + investor in (외국인, 기관계)를 후보 코드로
   필터링해 코드별 net_value 합을 반환. `_scored_candidates`가 이 lookup을
   후보 dict에 `flow_net_value`로 붙여 `compute_scalp_scores`에 넘긴다.
   스윕이 아직 안 돈 종목(신선한 데이터 없음)은 lookup에 없음 → None →
   중립(0) 처리(기존 change_rate/turnover의 None 처리와 동일 관례).
4. **스코어 반영**: `quant/screener.py::compute_scalp_scores`에 5번째 요소
   `flow`(오늘 외국인+기관 net_value, **부호 있는 그대로** z-score — 등락률과
   달리 수급은 "순매수 방향"이 의미가 있다, abs 쓰지 않음) 추가. 가중치
   재배분 — 사용자가 반복 강조한 우선순위(수급이 핵심 재료)를 반영해 flow를
   가장 높은 가중치로: `{"change": 0.20, "turnover": 0.20, "value_rank": 0.10,
   "attention": 0.10, "flow": 0.40}`(합 1.0). **이 가중치는 검증된 값이
   아니라 첫 배정이다** — §5.15가 시장 단위 백테스트로 가중치를 정한 것과
   달리 종목 단위 수급→수익률 관계는 아직 검증 안 됨. 이미 있는
   `scalp_pick`/`scalp_tracker`(§5.7, 진입 시점·이후 5/15/30/60분·EOD
   수익률 기록)가 그대로 이 새 스코어의 사후 검증 근거가 된다 — 데이터가
   쌓이면 가중치를 재검토한다.
5. **응답 필드**: `/api/markets/scalp-candidates` 각 행에 `flow_net_value`
   (int|null, 백만원 단위 — stock_flow.net_value 그대로, market_flow/종목상세
   수급 차트와 동일 컨벤션) 추가해 "왜 이 종목이 상위인지" 투명하게 보이게 한다.
6. **원칙 유지(§5 그대로)**: "참고용 스크리닝 — 매매 신호 아님" 문구는
   그대로 유지한다. 수급이 크다고 "사라"가 아니라 "오늘 외국인/기관 순매수가
   유입되고 있다"는 관찰 서술만.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.20-1 ✅ | 종목별 수급 스윕 잡 | `live_refresh.py`에 `_run_stock_flow_scan`(10분 티어, NXT 게이트, 단일 `KiwoomClient()` 재사용 필수) 추가, `stocks.py`의 `_parse_ka10059_rows`/`_upsert_flow_rows` 재사용해 `stock_flow`에 upsert | 실 DB로 후보군 종목들의 오늘 날짜 `stock_flow` 행이 주기적으로 갱신됨을 확인 — **완료(2026-07-23)**, 알테오젠(196170)이 실제로 후보군에 있고 오늘 외국인+기관 순매수 6,340백만원(63.4억원) 확인 |
| 5.20-2 ✅ | 조회 + 스코어 반영 | `scalp.py::_stock_flow_lookup` 추가, `compute_scalp_scores`에 `flow` 요소(부호 있는 z-score) + 가중치 재배분, `flow_net_value` 필드를 `/api/markets/scalp-candidates` 응답에 노출 | curl로 스켈핑 후보 상위 종목에 수급 유입이 큰 종목이 실제로 상위권에 반영됨을 확인 — **완료(2026-07-23)**, 삼성전자 flow_net_value=106,457백만원으로 스코어 1위, 단위테스트로 가중치 합 1.0·None→중립·양수/음수 방향성 검증 |
| 5.20-3 ✅ | 프런트 반영 | 대시보드 "스켈핑 후보" 카드에 종목별 `flow_net_value`(수급 유입 억원 등) 표시, "참고용 · 매매신호 아님" 문구 유지 | 빌드 성공 확인(브라우저 자동화 도구 미가용이라 Playwright 스크린샷 대신 `vite build` 클린 확인 + 코드 리뷰로 대체) — **완료(2026-07-23)** |

### Phase 5.21 — K200 선물 일봉에 오늘 잠정치 봉 추가 (2026-07-23 사용자 지적)

사용자: "선물 (코스피200) · 캔들차트 이건 실시간 1D는 안되는건가? 그리고
몇일째 후일 차트로 보이는데..?"

**조사 결과(재조사 아님, 이미 있는 결론 재확인)**: K200 선물은 분봉 소스가
없다(§5.1에서 이미 네이버 여러 엔드포인트를 탐색했지만 실패 — 프런트
`CandleModal`이 이미 `market==='futures'`면 분봉 토글을 비활성화하고
"K200 선물은 분봉 데이터 소스가 없습니다" 툴팁을 보여주는 것도 그 결론의
반영이다, 재작업 대상 아님).

**실제 증상 진단**: DB(`index_ohlcv`)를 직접 확인한 결과 코스피/코스닥/선물
세 시장 모두 최신 날짜가 동일(어제, 정상 — 일봉 배치가 18시에 돈다)했다 —
데이터 파이프라인 자체는 멈춰있지 않다. 사용자가 "며칠째 멈춘 것처럼
보인다"고 느낀 진짜 원인은 **두 증상이 하나의 원인에서 나온다는 것**이다:
코스피/코스닥은 일봉이 어제까지만 있어도 분봉 탭으로 전환하면 오늘 실시간
움직임이 보이지만, **선물은 분봉이 없어 일봉이 유일한 뷰라서 매번 볼 때마다
"어제 그대로"**로 보인다 — 실제로 안 멈췄지만 유독 정체돼 보이는 구조적
문제.

**해결 방향(사용자 확인)**: 완전한 실시간 분봉은 여전히 불가능하지만(소스
자체가 없음), **일봉 차트 맨 끝에 "오늘 잠정치" 봉 하나를 추가로 보여줘서
멈춘 느낌을 없앤다**. 이미 `routers/basis.py::_warm_basis_live`가 베이시스
계산을 위해 `clients/naver_index.py::fetch_index_series(FUTURES_MARKET, ...)`
로 "오늘" 행(`futures_row`)을 이미 가져오고 있다 — 이게 2026-07-20 장중
실측으로 **체결마다 갱신되는 진짜 장중 캔들**임을 이미 확인해 뒀다(basis.py
모듈 docstring "GET /api/markets/basis/live" 절 참고, live_refresh.py 60초
잡이 이미 이 캐시를 선제적으로 채우는 중이라 새 외부 호출 없음). 지금은
`futures_row`에서 `close`만 꺼내 베이시스 계산에 쓰고 나머지(open/high/low/
volume)는 버리고 있었다 — 이걸 그대로 노출하면 새 소스 없이 끝난다.

**설계**:
1. `basis.py::_warm_basis_live` payload에 `futures_today`
   `{date, open, high, low, close, volume}`(이미 fetch한 `futures_row`
   그대로) 필드 추가 — 새 외부 호출 없음.
2. `routers/markets.py::_build_prices`(또는 `market_series` 핸들러)가
   `market == "futures"`이고 장 마감이 아니면 `basis._warm_basis_live()`를
   호출해 `futures_today`를 받는다. 그 날짜가 DB `prices`의 마지막 행
   날짜보다 **더 최신**일 때만(EOD 배치가 아직 그 날짜를 안 채웠다는 뜻)
   `prices` 끝에 합성 행을 추가한다 — `changeRate`는 기존 방식(직전 종가
   대비)과 동일하게 계산, `"provisional": true` 플래그를 얹어 확정치와
   구분한다. 이미 DB에 그 날짜가 있으면(배치 완료 후) 추가하지 않는다(중복
   방지).
3. 코스피/코스닥은 건드리지 않는다 — 이 문제는 선물에만 있다(분봉 대안이
   있어 필요 없음).
4. 프런트 `CandleModal`/`CandleChart`: 마지막 행이 `provisional`이면 차트
   아래 "마지막 봉은 장중 잠정치 · 체결마다 갱신, 확정 아님" 안내 문구를
   추가한다(§5 "관찰 사실만" 원칙 — 확정치인 것처럼 보이면 안 됨). 캔들 자체
   색상 구분까지는 과설계이므로 하지 않는다(텍스트 안내로 충분).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.21-1 ✅ | basis/live에 오늘 선물 OHLCV 노출 | `_warm_basis_live` payload에 `futures_today` 추가(새 외부 호출 없음, 이미 fetch한 값 재사용) | **완료(2026-07-23)** — 단위테스트로 3개 분기(라이브 성공/마감-캐시없음/마감-캐시재사용 carry-over) 전부 확인. 검증 시점이 마침 15:30 장마감 직후라 실시간 curl 시연은 다음 거래일 장중에 가능(로직은 테스트로 검증 완료) |
| 5.21-2 ✅ | 선물 일봉에 잠정치 합성 행 추가 | `market_series`가 `market=="futures"`일 때 `futures_today`를 조회해 DB 마지막 행보다 최신이면 `provisional:true` 행을 append | **완료(2026-07-23)** — 단위테스트로 확인(신규 행 추가/중복 스킵/장마감 스킵/라이브 실패시 우아한 축소/코스피코스닥 영향없음 5종), 462 passed |
| 5.21-3 ✅ | 프런트 안내 문구 | `CandleModal`이 마지막 가격 행의 `provisional`을 보고 안내 문구 표시 | **완료(2026-07-23)** — 코드 리뷰 + `vite build` 클린 확인(브라우저 자동화 미가용) |

### Phase 5.22 — 미국장 지표 아침 조기 수집 (2026-07-24 사용자 지적)

사용자: "나스닥, 다우존스 같은 어제자 정보가 안맞는거 같아.. 정보 갱신에서
오전에 8시 이전에 필수로 해야 할 게 있을거 같은데.. 뭔가 안맞음."

**진단(실측)**: `macro_series` DB를 직접 조회한 결과, 2026-07-24(오늘, 오전
7시대) 시점 기준 나스닥/다우/S&P500/SOX 전부 최신 날짜가 **07-22**에 멈춰
있었다 — 07-23(엊그제 KST 새벽에 이미 마감된 미국장) 데이터가 아직 없었다.
원인은 타임존 계산: 미국 정규장은 한국시간 기준 밤 22:30~23:30에 열려
다음날 새벽 05:00~06:00에 마감한다(서머타임에 따라 ±1시간) — 즉 "어젯밤
미국장"은 한국시간 새벽에 이미 완전히 끝나 있다. 그런데 이 프로젝트의 유일한
배치 스케줄은 평일 **18:00** 한 번뿐이라(`collectors/scheduler.py`
`_run_all_jobs`), 이미 새벽에 끝난 미국장 데이터를 그날 저녁 18시에야 처음
수집한다 — 사용자가 아침에 대시보드를 열면, "어젯밤 미국장이 어땠는지"를
정작 그날 저녁까지 알 수 없는 구조였다. 사용자의 "8시 이전에 뭔가 해야
한다"는 직관이 정확했다.

**해결**: 미국장 데이터(`collectors/macro.py::collect_macro` — 환율/유가/
미국지수 4종/KOFIA 전부 한 잡으로 묶여 있음, `REGISTRY["macro"]`)는 이미
`LOOKBACK_DAYS=10` 창 + upsert로 **하루 두 번 실행해도 안전**(idempotent,
모듈 docstring 그대로) — 새 잡을 만들 필요 없이 **같은 `collect_macro`를
아침에 한 번 더 돌리는 두 번째 cron만 추가**하면 된다. 시각은 미국장 마감
(새벽 05~06시, 서머타임 변동 감안)보다 넉넉히 늦고 NXT 프리마켓 시작(08:00)
보다는 이르게 **07:30 KST**로 잡는다 — 그러면 사용자가 아침에 대시보드를 볼
때 이미 전날 미국장 확정치가 반영돼 있다. `misfire_grace_time`은 §5.11에서
이미 겪은 사고(그레이스 없으면 조용히 스킵)를 반복하지 않도록 기존 18시
잡과 동일하게 넉넉히(3600초) 준다.

**KOFIA(예탁금/신용융자/대차잔고)는 같은 잡 안에 있지만 문제 없음** —
한국 시장 통계라 07:30에 다시 불러도 최신 확정치가 아직 그대로일 뿐(전날
18시에 이미 받은 값과 동일), 중복 조회가 무해하다(idempotent upsert).
굳이 이 잡을 쪼개서 US지수만 분리할 필요는 없다 — 지금 이대로도 안전하고,
분리하면 오히려 관리할 잡이 하나 더 늘 뿐이다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.22-1 ✅ | 아침 07:30 macro 재실행 cron 추가 | `collectors/scheduler.py`에 `_run_macro_job()`(REGISTRY["macro"]만 `run_job`으로 실행) 신규 함수 + `CronTrigger(day_of_week="mon-fri", hour=7, minute=30, timezone="Asia/Seoul")` + `misfire_grace_time=3600`으로 두 번째 `add_job` 등록 | **완료(2026-07-24)** — `docker compose restart worker` 후 실 로그로 "weekday 18:00... + weekday 07:30 Asia/Seoul macro-only catch-up" 두 스케줄 모두 등록 확인, 465 passed(신규 3개: 07:30 잡 등록/misfire_grace_time, macro만 단독 실행 확인, REGISTRY 누락시 안전 스킵) |

### Phase 5.23 — 코스피/코스닥 쏠림 비율 백테스트 (2026-07-24 사용자 요청)

사용자: "그러면 50% 기준으로 코스닥이 좋은지 코스피가 좋은지 표시 해주면
되는거 아닐까?" → 내가 "이 지표는 검증 안 됐다(§5.15 백워데이션처럼 근거
없이 '좋다'라고 하면 안 됨)"고 답하자 → "그거 백테스트 해보자."

**가설**: §5.18/§5.19의 "쏠림 비율"(코스피_배율/(코스피_배율+코스닥_배율),
배율=오늘활동량/최근20거래일 평소활동량, 활동량=|외국인|+|기관계| 순매수)이
50%를 넘겨 코스피 쪽으로 쏠린 날, 다음날 실제로 코스피가 코스닥보다 더 잘
가는지(또는 코스피 자체가 상승하는지) — 반대로 코스닥 쪽 쏠림일 때도 대칭.
검증되면 §5.15 방식 그대로 "우세" 판정에 반영, 안 되면(백워데이션과 같은
결말이면) 지금처럼 관찰 서술("코스피 쪽 활동이 더 많다")만 유지.

**방법론(§5.15와 동일한 엄밀함)**: `market_flow`(3년치)로 날짜별 쏠림%를
과거 전체 기간 재구성한다 — **미래참조(lookahead) 없이** 각 날짜 D의
베이스라인은 D 이전(D 미포함) 20거래일 평균만 사용한다(라이브 버전은
"현재" 기준 20일을 쓰지만 매 순간 다시 계산되므로 이 롤링 방식이 라이브
동작을 그대로 재현하는 것과 같다). 계산된 쏠림%를 4구간(코스피강쏠림
≥60%/코스피약쏠림 50~60%/코스닥약쏠림 40~50%/코스닥강쏠림 <40%)으로 나눠,
각 구간의 "다음날" 코스피 수익률·코스닥 수익률·상대수익률(코스피-코스닥)
평균과 표본수를 `regime_backtest.py`의 `_daily_returns`를 그대로 재사용해
계산한다(§5.15와 같은 "다음날 수익률" 정의 공유, 로직 이원화 방지).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.23-1 ✅ | 백테스트 함수 구현 | `app/quant/concentration_backtest.py` 신규(regime_backtest.py 패턴) — 날짜별 쏠림% 재구성(롤링 20일 베이스라인, 미래참조 없음) + 4구간 버킷별 다음날 코스피/코스닥/상대 수익률 통계 | **완료(2026-07-24)** — 단위테스트 7개(롤링 베이스라인 미래참조 없음 포함) + 472 passed, 실 DB(2023-08~2026-07, 766일)로 4구간 전부 n=118~236 실제 수치 산출 |
| 5.23-2 ✅ | 결과 해석 + 반영 여부 결정 | 메인 세션이 실제 백테스트 수치를 검토해 신호가 있는지 판단 | **완료(2026-07-24) — 신호 없음, 반영 안 함(백워데이션과 같은 결말)**. 아래 실측 결과·판단 근거 참고 |

**실측 결과(2026-07-24, `compute_concentration_buckets` 실 DB 실행)**:

| 버킷 | n | 코스피 다음날 평균수익률 | 코스닥 다음날 평균수익률 | 상대수익률(코스피-코스닥) | 코스피가 다음날 우세할 확률 |
|---|---|---|---|---|---|
| 코스피강쏠림(≥60%) | 225 | +0.016% | -0.208% | +0.224%p | 58.7% |
| 코스피약쏠림(50~60%) | 118 | +0.144% | -0.049% | +0.194%p | 61.9% |
| 코스닥약쏠림(40~50%) | 132 | -0.017% | -0.268% | +0.251%p | 57.6% |
| 코스닥강쏠림(<40%) | 236 | +0.406% | +0.389% | +0.017%p | 49.6% |

**판단 — 신호 없음, 채택 안 함**: 가설대로라면 코스피 쪽으로 쏠릴수록(왼쪽 버킷)
"코스피가 다음날 우세할 확률"이 단조 증가하고, 코스닥 쪽으로 갈수록(오른쪽 버킷)
50% 밑으로 떨어져야 한다. 실제로는:
- **단조성이 없다** — "코스피약쏠림"(61.9%)이 오히려 "코스피강쏠림"(58.7%)보다
  높다. 쏠림이 강할수록 신호도 강해져야 하는데 거꾸로다.
- **정반대 구간이 있다** — "코스닥약쏠림"(코스닥 쪽으로 쏠린 날)인데도 코스피가
  다음날 우세할 확률이 57.6%로 오히려 "코스피강쏠림" 구간과 비슷하다. 가설이
  맞다면 이 구간은 50% 밑으로 가야 한다.
- **상대수익률도 같은 패턴** — 코스피 우위(+0.017%p~+0.251%p)가 4구간 모두에서
  나타나고 쏠림 방향과 무관하게 비슷한 크기다. 이건 "쏠림 신호"가 아니라
  그냥 코스피가 평균적으로 코스닥보다 변동성이 낮아 생기는 배경 편향으로 보인다
  (코스닥강쏠림 구간의 코스피 평균수익률 +0.406%가 4구간 중 가장 높다는 것도
  같은 정황 — 가설대로면 이 구간에서 코스피가 가장 부진해야 하는데 반대다).

§5.15의 백워데이션(43.8% vs 43.0%)과 같은 결론 — **겉보기엔 그럴듯해도 실제
검증하면 예측력이 없다**. 그래서 이 쏠림 비율 지표는 §5.18/§5.19의 현재 표현
그대로(모달의 "코스피 쪽 활동이 더 많다"처럼 관찰 서술만, "우세"/"좋다" 판정
언어 추가 안 함) 유지한다. `concentration_backtest.py`는 삭제하지 않고 남겨둔다
— 나중에 다른 조합(예: 방향성 있는 순매수로 재정의, 더 긴/짧은 베이스라인
윈도우)으로 재검증하고 싶을 때 재사용 가능한 인프라로 §5.15의
`regime_backtest.py`와 같은 위치에 둔다.

### Phase 5.24 — 시장 전체 거래량 급증 감지 (2026-07-24 사용자 요청)

사용자: "대체로 보면 수치로만 평가하니.. 방향성을 알지 못하는거 같아..
지금 추세가 바닥을 치고 오르는건지 이런걸 못느끼겠어.. 아니면 반등
하려고 거래대금(량)이 방금 많이 이 수치를 치고 올라왔다 라는거 같은것도
못느껴.. 즉 거래량과 수급, 방향성, 시간 이런거 말야." 두 갈래(거래량 급증
감지 / 바닥·반등 추세 감지)로 나눠 제안했고, 사용자가 "거래대금 급증
감지"를 "시장 전체(코스피/코스닥)" 단위로 먼저 만들자고 확인. 추세 전환
감지는 §5.15/§5.23처럼 반드시 백테스트를 먼저 거쳐야 하는 더 큰 작업이라
이번 범위에서 제외.

**설계**: 새 외부 호출/DB 테이블 불필요 — `routers/markets.py::
_index_tile_from_intraday`가 이미 60초 잡(`_warm_index_tiles_live`,
collectors/live_refresh.py)에서 ka20005 1분봉(`_warm_market_intraday`)을
매번 가져와 `bars[-1].close`만 쓰고 나머지(각 봉의 `volume`, §5.21/§5.19와
같은 "이미 fetch한 값 중 버려지던 필드 재사용" 패턴)는 버리고 있었다.
`app/quant/volume_surge.py`(신규, flow_acceleration.py와 같은 위치·스타일)에
순수 함수 `compute_volume_surge(bars, recent_minutes=5, baseline_minutes=30)`
추가 — 최근 5분 평균 분당 거래량이 그 직전 30분 평균 분당 거래량 대비 몇
배인지 계산(§5.17 flow_acceleration이 이미 쓰는 "최근 30분 vs 그 이전"
윈도우 관례와 통일 — 새 윈도우 개념 발명 안 함). bars가 35개(5+30)보다
적으면(장 시작 직후 등) None(§5.17과 동일한 "데이터 부족 시 None" 관례).
`_index_tile_from_intraday`가 이 값을 계산해 index-tiles/live 응답에
`volume_surge` 필드로 얹는다. 프런트는 코스피/코스닥 지수 타일에 "거래량
평소(직전 30분) 대비 N배" 문구를 추가한다 — §5 원칙 그대로 "많다/적다"
관찰 서술만, "그래서 사라/팔아라" 언어 없음.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.24-1 ✅ | 거래량 급증 계산 함수 | `app/quant/volume_surge.py` 신규 — `compute_volume_surge(bars, recent_minutes=5, baseline_minutes=30)` 순수 함수(DB 무관, 단위테스트 대상) | **완료(2026-07-24)** — 단위테스트 7개(정상 계산/데이터부족 None/경계값/베이스라인 0 방어/volume 누락 방어), 480 passed |
| 5.24-2 ✅ | index-tiles/live 반영 | `_index_tile_from_intraday`가 이미 갖고 있는 `bars`로 `compute_volume_surge` 호출, 응답에 `volume_surge: {recent_minutes, baseline_minutes, recent_avg_volume, baseline_avg_volume, multiple}` \| null 추가 | **완료(2026-07-24)** — curl로 장중 실데이터 확인: 코스피 0.75배(평소보다 감소), 코스닥 0.71배, futures는 이 필드 자체가 없음(별도 경로, 영향 없음) |
| 5.24-3 ✅ | 프런트 반영 | 코스피/코스닥 지수 타일에 "거래량 평소(직전 30분) 대비 N배" 표시(관찰 서술만) | **완료(2026-07-24)** — 코드 리뷰 + `vite build` 클린 확인(브라우저 자동화 미가용) |

### Phase 5.25 — ETF 비중 변화 감지 (2026-07-24 사용자 요청, 알테오젠 사례)

사용자: "알테오젠이 수급을 받는거 같아... 외인, 기관은 팔고 있는데.. 개인은
사고 있어.. 개별종목을 사는게 아니라 ETF로 사는거 같아.. 아무래도 ETF
비중이 바뀐거 같아.. active도 있잖아.. 이거 확인 좀 해줘봐. 그리고 이렇게
바뀐게 있는지 감별도 하자."

**알테오젠(196170) 직접 확인 결과(2026-07-24, 실 DB 조회)**:
- **투자자별 직접 수급은 사용자 설명과 다르다** — `stock_flow`(ka10059)로
  보면 07-23 확정치는 외국인 +39,769(매수) · 기관계 +20,531(매수) · 개인
  -60,818(매도)로 **오히려 외인·기관이 사고 개인이 판** 날이었다. 오늘(07-24
  장중)은 외국인 +3,732(매수) · 기관계 -1,246(소폭 매도) · 개인은 항상
  0(§5.16에서 이미 확인한 대로 장중 개인 수치는 실시간 집계가 안 되는
  소스 특성 — 실제 매수/매도 여부를 이 수치로 알 수 없음). "외인·기관
  팔고 개인 산다"는 설명과는 안 맞는다 — 아마 다른 화면(가격/거래량
  패턴)에서 받은 인상일 수 있다.
- **ETF 비중 변화는 사용자 관찰이 실제로 맞다** — `etf_holdings`(일별 top10
  구성 스냅샷, 07-18/21/22/23 4개 날짜 보유) 조회 결과, 알테오젠을 담은
  **액티브 펀드 다수가 최근 며칠 사이 비중을 꾸준히 늘리고 있었다**:
  - RISE 바이오TOP10액티브: 8.75%→9.09%→9.09%→**9.40%**
  - TIGER 기술이전바이오액티브: 8.00%→8.34%→8.34%→**8.60%**
  - KoAct 바이오헬스케어액티브: 7.56%→7.85%→7.85%→**8.61%**(07-23 하루에
    +0.76%p 급등)
  - TIME K바이오액티브: 9.74%→10.04%→10.04%→**10.20%**
  - **ACE K바이오코스닥액티브: 07-23에 처음 등장(9.07%)** — 이전 3개
    스냅샷엔 알테오젠이 이 펀드 top10에 없었다(신규 편입 가능성, 다만
    top10 스냅샷이라 "이전에도 보유했지만 top10 밖이었다가 올라온 것"과
    "진짜 신규 매수"를 이 데이터만으로 완전히 구분할 순 없음).
  - 반대로 KODEX 헬스케어(266420)는 07-21(9.84%) 이후 스냅샷에서 사라짐
    (top10 이탈 — 매도인지 다른 종목이 더 커져 순위 밀림인지는 불명).
  - `via_etf_net`(§4.5 flow_path)도 07-23 +3,360으로 양수 — 다만 그날
    외국인+기관 직접 매수(+60,300)에 비하면 작은 비중이라, "그날의
    주된 매수 주체"는 ETF 경유보다는 직접 매수 쪽이었다(과대해석 주의).

**"감별" 기능 설계**: `etf_holdings`가 이미 매일 스냅샷을 쌓고 있으니(새
수집 불필요), 최근 2개 스냅샷 날짜를 비교해 종목별·ETF별 비중 변화를
분류하는 스크리너를 만든다.

- **이벤트 분류**: 신규편입(이전 top10에 없었다가 등장) / 비중확대(있었고
  비중 증가, 임계값 이상만) / 비중축소(있었고 비중 감소) / 편출(있었다가
  사라짐). **"top10 스냅샷"이라는 한계를 항상 명시**한다 — 신규편입/편출이
  "매수/매도 시작"이 아니라 "top10 안/밖으로 들고남"일 수 있다는 걸
  숨기지 않는다(§5 "관찰 사실만 서술" 원칙, flow_path.py가 이미 쓰는
  것과 동일한 정직한 한계 고지 관례).
- **액티브 펀드 식별**: `stocks.name`에 "액티브" 포함 여부로 판정(전체
  ETF 358개 중 65개, 실측 확인 — 한국 ETF 네이밍 규정상 액티브 펀드는
  이름에 "액티브"를 반드시 포함해야 해서 신뢰할 수 있는 판별 기준). 액티브
  펀드의 변화는 펀드매니저 재량(종목 선택)을 반영할 가능성이 커서 패시브
  (지수 추종) ETF의 기계적 리밸런싱과 구분해 표시한다.
- **범위**: 시장 전체 스크리닝(어떤 종목이 최근 ETF 비중 변화를 겪었는지
  찾기, 사용자의 "감별" 요청 그대로) + 종목 지정 조회(특정 종목, 예:
  196170을 담은 ETF들의 변화만) 둘 다 하나의 엔드포인트에서 옵션 파라미터로
  처리한다(엔드포인트 두 개로 나누지 않음, 과설계 방지).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.25-1 ✅ | 비중 변화 계산 함수 | `app/quant/etf_weight_changes.py` 신규 — 최근 2개 `etf_holdings` 스냅샷 날짜를 찾아 종목×ETF별 비중 변화를 신규편입/비중확대/비중축소/편출로 분류, `is_active`(이름에 "액티브" 포함) 플래그, 임계값 미만 변화는 제외 | **완료(2026-07-24)** — 실 DB로 재검증: 196170(알테오젠) 조회 결과 RISE 바이오TOP10액티브 비중확대 +0.31%p, KoAct 바이오헬스케어액티브 +0.76%p, ACE K바이오코스닥액티브 신규편입(9.07%) 등 손계산과 정확히 일치, 497 passed |
| 5.25-2 ✅ | API 엔드포인트 | `GET /api/markets/etf-weight-changes`(옵션: `code`=특정 종목 필터, `active_only`=액티브 펀드만, `event`=이벤트 타입 필터, `limit`) | **완료(2026-07-24)** — curl로 `code=196170` 조회 시 위 손계산 결과와 일치, 시장 전체 스크리닝(레버리지 ETF들의 큰 비중 변화 등 실데이터) 확인, 잘못된 `event` 값 400 확인 |
| 5.25-3 ✅ | 프런트 반영 | 종목상세 모달에 "이 종목 담은 ETF 중 최근 비중 변화" 섹션 추가(해당 종목 조회 시), 대시보드에 "ETF 비중 변화 상위" 카드/모달 신규(시장 전체 스크리닝) | **완료(2026-07-24)** — 코드 리뷰(top10 스냅샷 한계 문구가 화면에 노출됨, 상승=빨강/하락=파랑 색 규칙 적용 확인) + `vite build` 클린 확인 |

### Phase 5.26 — ETF 비중 변화 ↔ 실제 수급/가격 연관 분석 (2026-07-24 사용자 요청)

사용자: "ETF 비중 변화 상위가 의미가 있으려면 단순 변화만 비교하는게
아니라 수급에 의해서 비중이 변화한게 결국 가격 변동에 효과가 있는지
알아야해.. 하이닉스의 경우 어떤건 비중이 있고 어떤건 내리고 하잖아..
비중에 의해서 수급이 붙고 외인,기관과 같은 수급에 의해서 움직이는지
관계를 따져야 해.. 더 의미 있는 상관·연관 관계를 통해서 분석기를
만들어야 해." → SK하이닉스(000660) 실측 확인 결과, "KODEX
반도체레버리지"의 비중이 하루 만에 46.87%→53.41%(+6.54%p)로 급등한 사례가
있었는데, 레버리지 ETF는 매일 목표 배율(2배)을 유지하려고 기계적으로
리밸런싱하므로 이 변화가 "의미 있는 자금 유입"이 아니라 **레버리지
구조 자체의 기계적 효과**일 가능성이 크다는 게 사용자 우려의 핵심 사례로
확인됨(추적 358개 ETF 중 48개가 레버리지/인버스).

**중대한 데이터 제약(정직하게 인정)**: `etf_holdings`(ETF 구성 스냅샷)는
현재 **4일치(07-18/21/22/23)뿐**이다 — §5.15/§5.23처럼 "비중 변화 →
다음날 수익률" 관계를 통계적으로 검증하려면 최소 수십~수백 일치가
필요한데, 지금은 비교 가능한 날짜 쌍이 3개뿐이라 **지금 당장 통계적으로
의미 있는 백테스트는 불가능하다**. 여기서 억지로 "상관관계 있음/없음"을
결론 내리면 §5.23(쏠림 백테스트)이 경계했던 것과 같은 실수 — 표본이
너무 적어 신호와 노이즈를 구분할 수 없는 상태에서 판정하는 것 —
반복이다. 사용자에게 이 제약을 명시하고 "둘 다" 진행하기로 확인:
(A) 지금 당장 가능한 것(레버리지/인버스 구분 + 종목별 실제 수급·가격 변동
나란히 보여주기 — 통계적 검증은 아니지만 대시보드에서 바로 판단 가능한
근거 자료), (B) `etf_holdings`가 몇 주~몇 달 쌓인 뒤 재실행할 수 있는
백테스트 인프라를 지금 미리 만들어 둔다(regime_backtest.py/
concentration_backtest.py와 같은 위치·패턴).

**(A) 스크리너 보강**: `etf_weight_changes.py`의 각 변화 행에 두 가지를
추가한다 — ① `is_leveraged`(이름에 "레버리지" 또는 "인버스" 포함 — §5.25의
`is_active` 판정과 동일한 이름 기반 휴리스틱 방식, 358개 중 48개 확인),
② 그 종목의 같은 기간(prev_date~curr_date) 실제 수급(`stock_flow`의
외국인+기관계 net_value 합, 65일치 축적됨 — §5.20이 이미 쌓아 둔 데이터
재사용)과 가격 변동률(`stock_ohlcv`의 종가 기준, 107일치 축적됨). 새
엔드포인트를 만들지 않고 기존 `GET /api/markets/etf-weight-changes`
응답에 필드를 추가한다(엔드포인트 증식 방지). `exclude_leveraged` 쿼리
파라미터(기본 False — 숨기지 않고 플래그로 노출, `active_only`와 동일한
관례)로 필터링 옵션만 추가한다.

**(B) 백테스트 인프라(결과는 아직 신뢰 구간 밖임을 명시)**: 신규
`app/quant/etf_weight_backtest.py` — `etf_holdings`에 존재하는 **모든**
연속 날짜 쌍(현재는 3쌍뿐)에 대해 종목별 비중변화 합계(레버리지 제외
옵션) vs 그 종목의 실제 수급 변화·가격 변동률의 상관계수를 계산하는
함수. 표본수(n)를 항상 결과에 포함하고, 호출부(관리자 전용, 대시보드
카드 아님 — 표본 부족 상태에서 일반 사용자에게 "상관관계"를 보여주면
과신을 유발하므로 이번 단계에서는 노출하지 않는다)가 "n이 통계적으로
의미 있는 최소치(예: 30) 미만이면 참고용 이하로도 취급하지 말 것"을
docstring에 명시한다. `etf_holdings`가 충분히 쌓인 뒤 재실행해 §5.15/
§5.23처럼 정식 결과 판정을 내리는 건 별도 후속 작업으로 남긴다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.26-1 ✅ | 스크리너에 레버리지 플래그 + 실제 수급/가격 컨텍스트 추가 | `etf_weight_changes.py`에 `is_leveraged` 판정, `stock_flow`/`stock_ohlcv` 조회로 각 변화 행에 `stock_flow_delta`·`price_change_pct` 추가, `exclude_leveraged` 파라미터 | **완료(2026-07-24)** — 실 DB 재검증: 하이닉스(000660) "KODEX 반도체레버리지" 행 `is_leveraged: true`, `stock_flow_delta`/`price_change_pct` 값을 raw SQL로 교차검증해 정확히 일치(1,242,934원, +5.41%) 확인, 510 passed |
| 5.26-2 ✅ | 백테스트 인프라 함수 | `app/quant/etf_weight_backtest.py` 신규 — 모든 연속 스냅샷 쌍에 대해 종목별 비중변화 vs 실제 수급/가격 변동 상관계수 계산, n 항상 노출, 표본 부족 경고 docstring 명시 | **완료(2026-07-24)** — 실 DB 재실행 결과 `n_date_pairs=3, n_stock_observations=995, correlation_weight_vs_flow=0.197, correlation_weight_vs_price=0.109, reliable=true`. **중요 발견**: `n_stock_observations`가 995로 30을 넘어 `reliable=true`가 나오지만, 실제 독립 표본 단위는 `n_date_pairs`(3)이고 995는 같은 3개 날짜쌍을 종목 단위로 쪼갠 횡단면 유사상관(cross-sectional pseudo-replication)이라 신뢰할 수 없음을 모듈 docstring에 명시 — 라우터/UI 미배선(의도) |

### Phase 5.27 — 스켈핑 후보 가격제한폭 근접/과도한 하락 처리 (2026-07-24 사용자 지적)

사용자: "스켈핑 후보에서 하한가, 상한가에 근접한 놈도 있는데 이게 추천대상에
맞을까? 1. 움직임에 대한 Room이 없음 2. 하한가 혹은 마이너스 폭이 큰 녀석은
위험한 상태로 볼 수 있음. 기타.. 근거 이유가 부족한 상태로 추천하는거 같음."

**실측 확인**: `/api/markets/scalp-candidates` 실 데이터에서 정확히 이 문제가
보였다 — 1위 "에이치엘지노믹스"가 등락률 **-24.60%**(회전율 279.66%, 사실상
거래 폭주하며 무너지는 종목)로 스코어 1위, "일승"은 **+29.86%**로 이미
사실상 상한가(KRX 가격제한폭 ±30%, 틱 단위 반올림 때문에 정확히 30.00%가
아니라 29.86%처럼 찍힘)에 도달해 있었다.

**문제 진단**: `quant/screener.py`의 `change` 요소가 `abs(change_rate)`를 써서
"변동성 크기 자체가 기회"로 취급한다(§5.2 원 설계 의도 — 방향 무관하게 스켈핑
기회로 본다는 전제). 이 전제가 두 가지 경우에 깨진다:
1. **가격제한폭(±30%) 근접/도달**: 그 방향으로는 오늘 더 움직일 "room"이
   물리적으로 없다(상한가 도달 시 매수 체결 자체가 막히고, 하한가는 매수
   호가가 사라져 유동성이 증발하는 경우가 흔함) — 스켈핑(당일 변동성 포착)의
   전제 자체가 성립하지 않는다.
2. **큰 폭 하락**은 상승과 "변동성 크기"는 같아도 리스크 성격이 다르다 —
   악재/유동성 위기로 인한 붕괴일 가능성이 높아 "기회"보다 "위험"에 가깝다.
   `abs()` 하나로 뭉뚱그리면 이 구분이 사라진다.

**해결**:
1. **가격제한폭 근접 종목은 후보에서 아예 제외**(스코어 조정이 아니라 구조적
   배제 — ETF 제외와 같은 카테고리의 "애초에 후보 자격이 없음" 처리, §5.2
   "ETF는 제외" 원칙과 동일선상). 임계값은 실측 데이터(29.86%가 실질적으로
   상한가)에 맞춰 `abs(change_rate) >= 29.5`로 잡는다(정확히 30.00%만
   걸러내면 틱 반올림으로 실질 제한폭 종목을 놓친다).
2. **큰 폭 하락(제한폭까지는 아님)은 배제하지 않되 별도 플래그로 노출** —
   `change_rate <= -15.0`이면 `at_risk`(가칭) 플래그를 응답에 추가해 프런트가
   "하락폭 과다 · 참고" 배지로 보여준다. 스코어 산식 자체(`abs(change_rate)`
   유지)는 건드리지 않는다 — 과설계 방지, 이미 검증 안 된 가중치(§5.20 comment
   그대로)를 또 손대는 대신 투명한 플래그로 사용자가 직접 판단하게 한다.
3. 두 임계값 모두 모듈 상수로 빼서 나중에 조정 가능하게 한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.27-1 ✅ | 가격제한폭 근접 종목 후보 제외 | `routers/scalp.py`의 후보 구성 단계(`_scored_candidates`)에서 `abs(change_rate) >= PRICE_LIMIT_THRESHOLD_PCT`(29.5) 종목을 후보 리스트에서 제외(ETF 제외와 동일한 필터링 단계) | **완료(2026-07-24)** — 실시간 데이터 재검증: value-rank/live엔 "일승"(+29.86%)·"코오롱티슈진"(-29.93%)이 있지만 scalp-candidates 응답에는 0건, 정상 제외 확인 |
| 5.27-2 ✅ | 큰 폭 하락 플래그 추가 | `change_rate <= LARGE_DECLINE_WARNING_PCT`(-15.0)이면 응답 행에 `at_risk: true` 필드 추가(스코어 산식은 변경 안 함) | **완료(2026-07-24)** — curl로 실데이터 재확인: 에이치엘지노믹스(-27.81%)·티에스이(-15.66%)·한솔아이원스(-15.93%) 모두 `at_risk: true`로 정상 표시되면서 결과에서 배제되지 않음(스코어 그대로 유지), 516 passed |
| 5.27-3 ✅ | 프런트 반영 | 스켈핑 후보 카드/모달에 `at_risk` 종목에 "하락폭 과다" 배지 표시(중립 톤, 매매 판단 문구 없음) | **완료(2026-07-24)** — 코드 리뷰(중립색 Badge kind="info", 매매 판단 문구 없음 확인) + `vite build` 클린 확인 |

### Phase 5.28 — 종목상세 FK 위반 크래시 수정 (2026-07-24 사용자 제보)

사용자가 스켈핑 후보의 "에이치엘지노믹스"(0156T0) 종목상세를 열었다가
502 에러를 만났다: `IntegrityError: ForeignKeyViolationError: insert or
update on table "stock_ohlcv" violates foreign key constraint
"stock_ohlcv_code_fkey" ... Key (code)=(0156T0) is not present in table
"stocks"`.

**원인 진단(실 DB 확인)**: `routers/stocks.py::stock_series`가
`stock = await session.get(Stock, code)`로 마스터 존재 여부를 확인하지만,
없어도(`stock is None`) 그냥 `stock_name/market/is_etf = None`으로 두고
계속 진행해 `_ensure_candles_cached`를 호출한다 — 그 함수는 `stock_ohlcv`에
그 code로 INSERT를 시도하는데, `stocks.code`에 대한 FK 제약이 있어서
마스터에 없는 code는 무조건 실패한다. "0156T0"이 마스터에 없는 이유:
`collectors/value_rank.py::_upsert_stock_master`가 매일 전 종목을
`stocks`에 upsert하긴 하지만(EOD 배치), 이 종목이 그 소스의 "전체 목록"에
아직 안 잡혔거나 최근 상장/코드체계 변경(0156T0처럼 문자 포함 신형
코드 — 실측: `stocks`에 이미 361개의 문자 포함 코드가 있고 대부분 ETF,
"에이치엘지노믹스"만 아직 없음) 등으로 배치가 아직 못 따라잡은 것으로
보인다 — **근본 원인은 배치 커버리지 공백이지만, 이 공백 자체를 없애는
것과 별개로 앱이 이런 공백을 만나도 크래시하지 않게 방어하는 게 이번
수정의 목표**(배치가 언제 이 종목을 따라잡을지와 무관하게 즉시 고쳐야
하는 방어 코드).

**해결**: `stock_series`가 `stock is None`이면 `stock_ohlcv`/`stock_flow`
INSERT를 시도하기 **전에** 최소 정보로 `stocks`에 stub 행을 먼저
upsert한다(FK를 항상 만족시킨다). 프런트가 이미 알고 있는 이름/시장
정보(스켈핑 후보·검색·랭킹 카드에서 종목상세를 열 때 `initial` prop으로
갖고 있음, `DashboardPage.jsx`의 `openStockModal(code, name, {market,
is_etf})` 패턴)를 옵션 쿼리파라미터로 전달받아 정확한 값으로 stub을
채우고, 힌트가 없으면 `name=code`/`market="KOSPI"`(임의 기본값, 다음
EOD 배치가 `_upsert_stock_master`의 `on_conflict_do_update`로 정확한
값으로 자동 교정함 — 영구 오류 아님)로 채운다. `stocks.market`은
대문자로 저장하는 기존 관례(`value_rank.py`의 `MARKET_LABEL`)를 그대로
따라 전달받은 값을 대문자로 정규화한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.28-1 ✅ | 종목상세 stub 마스터 upsert | `routers/stocks.py::stock_series`에 `name`/`market`/`is_etf` 옵션 쿼리파라미터 추가, `stock is None`이면 `_ensure_candles_cached` 호출 전 `stocks`에 stub 행 upsert(ON CONFLICT DO NOTHING — 기존 배치 데이터를 덮어쓰지 않는다) | **완료(2026-07-24)** — 0156T0 재현 curl 결과 502→200(캔들/수급 정상), `stocks` 테이블에 `에이치엘지노믹스`/`KOSDAQ` 정확히 기록 확인, 520 passed(신규 4개: 힌트 있음/없음/기존 행 보존/DO NOTHING 단위테스트) |
| 5.28-2 ✅ | 프런트 힌트 전달 | `fetchStockSeries`가 옵션 인자로 name/market/is_etf를 받아 쿼리파라미터로 전달, `StockDetailModal`이 `initial` prop 값을 그대로 넘긴다 | **완료(2026-07-24)** — 코드 리뷰 + `vite build` 클린 확인 |

### Phase 5.29 — 프로그램매매 비차익 노출 + 종목별 프로그램매매 (2026-07-26, 외부 강의 검토)

사용자가 yt-dlp로 파생상품 전문가 강의(미래에셋 최창규 이사, 외국인
선물수급으로 시황 예측)를 확인해보라고 요청 → 검토 결과 3가지 아이디어
중 "순서대로 모두 적용"하기로 확인. 첫 번째: 프로그램매매(차익/비차익
거래) 데이터 활용.

**실측 확인(코드 조사)**: 시장 단위 프로그램매매(`macro_series`의
`prog_arb_kospi`/`prog_arb_kosdaq`/`prog_nonarb_kospi`/`prog_nonarb_kosdaq`,
`collectors/program_flow.py`, ka90010, PLAN.md §4.5-4)는 **이미 전부
수집되고 있다.** 그런데 프런트(`DashboardPage.jsx`)는 `PROGRAM_ARB_IDS`로
**차익거래(prog_arb_*)만** 타일로 보여주고 있고, **비차익거래
(prog_nonarb_*)는 DB에 매일 쌓이기만 할 뿐 화면 어디에도 없다.** 강의의
핵심 조언이 정확히 "비차익거래(대량 바스켓 매매)가 펀드 리밸런싱·ETF
설정/환매 등 큰손 움직임을 가장 잘 보여주는 지표"라는 것 — 이미 수집
중인 데이터를 그대로 노출만 하면 되는 손쉬운 개선.

**종목별 프로그램매매**는 완전히 새로 만들어야 한다 — `models.py`의
`ProgramTrade`(code, date, arb_net, non_arb_net, total_net, 키움 ka90013
용도로 스키마만 미리 만들어 둠)는 수집기도 라우터도 프런트도 전혀 없어
**만들어놓고 방치된 상태**였다(실측 확인: `grep -rln "ProgramTrade"
backend/app`이 models.py 하나만 나옴). `ka90013`은 아직 실호출로 확정된
적이 없는 TR이라(ka90010과 달리 `clients/kiwoom.py`에 편의 메서드 없음)
먼저 실호출로 URL·파라미터·응답 스키마를 확정해야 한다(이 프로젝트의
기존 관례 — `ka10051`/`ka20005` 등도 전부 이렇게 확정한 뒤 구현).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.29-1 ✅ | 비차익거래 프런트 노출 | `DashboardPage.jsx`에 `PROGRAM_NONARB_IDS = ['prog_nonarb_kospi', 'prog_nonarb_kosdaq']` 추가, 기존 차익 타일과 나란히 "프로그램 비차익 순매수" 타일(같은 macro/series 패턴 재사용, 새 API 호출 없음 — 이미 fetch 중인 macro series에서 뽑아 쓴다) | **완료(2026-07-26)** — `fetchMacroSeries` 호출을 `PROGRAM_ARB_IDS`+`PROGRAM_NONARB_IDS` 통합 1콜로 확장(새 네트워크 호출 추가 없음), `programNonarbKospi`/`Kosdaq`/`Date`를 `programArb*`와 동일한 패턴으로 파생. curl로 `/api/macro/series?ids=prog_arb_kospi,prog_arb_kosdaq,prog_nonarb_kospi,prog_nonarb_kosdaq&days=5` 교차 확인 — 2026-07-24 KOSPI 비차익 -3,593,288/KOSDAQ -215,314(백만원) 등 실데이터 확인. `vite build` 클린 |
| 5.29-2 ✅ | ka90013 실호출 확정 | `clients/kiwoom.py`에 ka90013(종목별프로그램매매 추정, 정확한 TR명/URL/파라미터는 실호출로 확정) 편의 메서드 추가 — Github `younghwan91/kiwoom-rest-api` 참고 + 실전 키로 실호출해 URL/파라미터/응답 스키마 확정(이 프로젝트 기존 관례) | **완료(2026-07-26)** — GitHub 소스에서 TR 정체 확인(`program_trading_by_stock_day`, 종목일별프로그램매매추이요청, `/api/dostk/mrkcond`). 실호출(총 약 12건)로 URL/파라미터/응답 스키마 전부 확정, `stock_program_trading` 편의 메서드 추가, `clients/kiwoom.py` 모듈 docstring에 "ka90013 실측 확정" 절 기록. **핵심 발견(중요한 스코프 축소)**: 이 TR은 ka90010(시장 단위)과 달리 **차익/비차익 분리 필드가 없다** — `prm_netprps_amt`(순매수 총계) 하나만 준다. `mrkt_tp`/`stex_tp` 파라미터는 실측상 결과에 영향이 전혀 없었고(4종/3종 조합 전부 바이트 단위 동일 응답), 음수는 `"--676861"`처럼 부호가 두 번 겹치는 인코딩 버그가 있다(전담 파서로 처리) |
| 5.29-3 ✅ | 종목별 프로그램매매 수집기 + 라우터 | `collectors/program_stock.py` 신규(REGISTRY 등록) — ka90013을 후보군(예: value-rank 상위) 또는 종목상세 온디맨드로 조회해 `program_trade`에 upsert. `routers/stocks.py`의 종목상세 응답에 프로그램매매 필드 추가 | **완료(2026-07-26) — 설계를 온디맨드로 변경(REGISTRY 미등록, 근거는 아래)**. `collectors/program_stock.py`는 순수 파싱 함수(`parse_program_trade_rows`, `_parse_signed_amount`)만 제공 — DB/스케줄러 무관. `routers/stocks.py`에 `_ensure_program_trade_cached`/`_read_program_trade`를 `_ensure_flows_cached`/`_read_flows`(ka10059)와 완전히 동일한 온디맨드+DB캐시 패턴으로 추가해 `stock_series`에 배선(`program_trade` 필드, 실패 시 `meta.program_trade_error`로 부분 성공). **온디맨드 vs 스윕 잡 판단**: `ProgramTrade`가 이미 `stock_flow`와 동일한 (code, date) PK 모양이라 `_ensure_flows_cached`가 이미 푼 문제를 그대로 재사용하는 게 새 `live_refresh.py` 스윕 잡을 또 만드는 것보다 단순했고, 아직 시장 전체 스크리닝(랭킹) 소비처가 없어(§5.29-4는 종목상세 섹션 하나뿐) 스윕으로 승격할 이유가 아직 없다 — 나중에 "프로그램매매 상위 종목" 같은 스크리닝이 필요해지면 그때 승격 검토. ka90013이 차익/비차익 분리를 안 줘서 `ProgramTrade.arb_net`/`non_arb_net`는 항상 `None`, `total_net`만 채운다(스키마 변경 안 함). 실 DB로 검증: 삼성전자(005930) curl 결과 `program_trade` 20행 적재/응답 확인(2026-07-24 total_net=-676861백만원 등, DB `select`로 교차 확인), 신규 단위/라우터 테스트 10개 추가 |
| 5.29-4 ✅ | 프런트 반영 | 종목상세 모달에 "프로그램매매(차익/비차익)" 섹션 추가 | **완료(2026-07-26)** — `StockDetailModal.jsx`에 `ProgramTradeSection` 추가(최근 10거래일 `total_net` 리스트, 등락 색 규칙 적용). ka90013엔 차익/비차익 분리가 없어(§5.29-2) 섹션 제목은 "프로그램매매"로 두고 toggle-hint로 "차익/비차익 세부 구분 없이 합계만 제공, 대시보드 타일과는 별개 소스"를 명시(정직한 표시 원칙 — 있지도 않은 차익/비차익 분리를 있는 것처럼 보이지 않게). 데이터 없으면 섹션 자체 생략(EtfWeightChangeSection과 동일 관례). 코드 리뷰 + `vite build` 클린 확인 |

### Phase 5.30 — K200 선물 미결제약정(open interest) 조사 (2026-07-26, 외부 강의 검토 두 번째)

외부 강의 검토 아이디어 두 번째: "외국인 선물 순매도가 3천 계약인데
미결제약정은 5천 계약 늘었다면, 단순 매도가 아니라 저가 매수(신규
포지션)도 섞여 있다"는 식으로 순매수/매도 수치와 미결제약정 증감을
같이 봐야 신규 진입인지 청산인지 구분할 수 있다는 조언. 우리 시스템은
지금 외국인 선물 "순매수 금액"만 보고 미결제약정 자체는 전혀 수집하지
않는다 — 완전히 새로운 데이터 축.

**선행 리스크(이미 알고 있는 사실, 재확인 불필요)**: 이 프로젝트는 이미
"키움 REST에는 애초에 선물 도메인이 없다"는 걸 K200 선물 분봉 조사에서
확인한 바 있다(§5.1, `/api/markets/futures/intraday`가 501을 반환하는
근거). 그래서 미결제약정도 키움에 없을 가능성이 있다 — 이번 작업은
**조사 우선**이다. 조사 결과 데이터가 없으면(키움도 네이버도) 그 자체가
유효한 결론이고, 억지로 구현하지 않는다(§5.1의 "K200 선물 분봉 소스
없음" 결론과 동일한 정직한 dead-end 문서화 원칙).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.30-1 ✅ | 미결제약정 소스 조사 | 키움(GitHub `younghwan91/kiwoom-rest-api` 참고 + 실호출)과 네이버(basis.py가 이미 쓰는 fchart 계열, m.stock.naver.com 등) 양쪽에서 K200 선물 미결제약정(또는 전체/투자자별) 데이터 소스를 탐색 | 소스를 찾으면 실호출로 URL/파라미터/응답 확정, 못 찾으면 시도한 것·근거를 명확히 문서화(§5.1과 동일한 dead-end 기록 원칙) — **완료(2026-07-26), 소스 없음으로 결론**. 키움: GitHub 저장소 전체 클론해 grep한 결과 `domestic/` 14개 파일 전부 국내 주식 관련이고 선물/옵션/파생 전용 파일·TR·메서드가 0건(공식 가이드 페이지도 재확인 — "국내주식"/"미국주식" 두 카테고리뿐). 네이버: `naver_index.py`(fchart FUT)의 원본 헤더가 `[날짜,시가,고가,저가,종가,거래량,외국인소진율]` 7개뿐이고, `naver_futures_flow.py`(trend API)도 개인/외국인/기관 3필드가 전부 — 신규 발견한 `/api/index/FUT/integration`, `/basic`, `/price` 및 `openInterest`류 추측 경로 다수 실호출·페이지 grep까지 전부 미결제약정 필드 없음. 상세 근거는 `backend/app/routers/basis.py` 모듈 docstring "K200 선물 미결제약정 조사 — 소스 없음, dead end" 절 참고 |
| 5.30-2 (조건부, 스킵) | 수집기 + 노출 | 5.30-1에서 소스를 찾은 경우만 진행 — 일별 시계열로 수집(신규 테이블 또는 macro_series 재사용), 외국인 선물 순매수와 나란히 보여줘서 "신규/청산" 해석에 참고할 수 있게 함 | 실 DB로 데이터 적재 확인, 프런트에 노출 — **5.30-1이 소스를 찾지 못해 조건 미충족, 진행 안 함**(억지 구현 금지 원칙) |

### Phase 5.31 — 선물 만기 롤오버 검토 (2026-07-26, 외부 강의 검토 세 번째) — 결론: 추가 조치 불필요

외부 강의 검토 세 번째 아이디어: "만기 임박 시 월물 롤오버(예: 9월물
매도 + 12월물 매수)로 인해 그날 순매수/매도 누적치만 보면 방향을
오판할 수 있다"는 지적.

**분석(메인 세션, 기존 코드 재검토 — 새 조사/구현 불필요)**: 우리
시스템이 쓰는 외국인 선물 데이터(`clients/naver_futures_flow.py`,
`m.stock.naver.com/api/index/FUT/trend`, itemCode="FUT"="코스피 200
선물")는 **애초에 계약월 구분 없는 시장 전체(전 종목월 합산) 순매수
집계치**다 — 비디오가 예로 든 "9월물 팔고 12월물 산 것"처럼 특정
월물 하나만 떼어서 보는 경우에만 롤오버가 착시를 일으키는데, 우리는
그 특정 월물 데이터 자체를 수집하지도, 보여주지도 않는다. 전체
집계치는 롤오버(같은 크기로 매도+매수)가 있으면 두 다리가 서로
상쇄돼 자동으로 "순수한 신규 방향성 변화"만 남는다 — 즉 **우리가 이미
쓰고 있는 지표 자체가 롤오버에 영향받지 않는 형태**라서 비디오가
경고하는 오판 함정이 원천적으로 발생하지 않는다.

만기와 관련해 실제로 남는 잔여 위험(프로그램매매 만기효과, 네 마녀의
날의 변동성 급증)은 §4.5-5에서 **이미 "만기 임박"(D-3 이내) 배지 +
"네 마녀의 날" 배지로 처리돼 있다**(`derivatives.py`의
`next_futures_expiry`/`is_quadruple_witching`/`days_to_expiry`,
`DashboardPage.jsx`의 `EXPIRY_SOON_D_DAY`). 새로 만들 게 없다.

**결론**: 새 데이터 수집도, 새 UI도 필요 없음 — 조사만으로 완료.
"세 가지 아이디어 모두 적용" 요청을 이렇게 마무리한다: (1) 프로그램매매
비차익 노출 + 종목별 수집 완료(§5.29), (2) 미결제약정 조사 결과 소스
없음(§5.30), (3) 만기 롤오버는 우리 데이터 구조상 애초에 문제가 안 되고
잔여 위험은 이미 기존 배지로 커버됨(§5.31, 이번 절).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.31-1 | 롤오버 영향 분석 | `naver_futures_flow.py`/`futures_flow.py`가 쓰는 데이터가 계약월 구분 없는 전체 집계치임을 확인, 롤오버가 이 집계치에 미치는 영향(자동 상쇄) 분석 | **완료(2026-07-26)** — 위 분석 참고, 추가 구현 불필요로 결론 |

### Phase 5.32 — 공매도(short selling) 데이터 추가 (2026-07-27, 벤치마킹 결과 1순위)

경쟁 서비스 벤치마킹(조사 에이전트 위임) 결과: 키움 영웅문·삼성증권·
네이버페이 증권 PC·KRX 오픈데이터까지 조사한 거의 모든 곳에 공매도
거래/잔고 데이터가 있는데 우리만 없다는 게 확인됨. 우리가 가진
"대차잔고"(KOFIA, 시장 전체 합계, 종목별/시장별 분리 없음)는 공매도의
전조 지표일 뿐 실제 공매도 거래량/잔고와는 다른 데이터다. 조사 에이전트
소견: 새 유료 데이터가 아니라 이미 쓰는 소스(네이버) 또는 KRX 무료
오픈데이터로 채울 수 있는 손쉬운 공백 — 다만 이건 추정이라 이 프로젝트
관례대로 **먼저 실제 소스를 실호출로 확인**한 뒤 구현한다.

**참고(교차 검증 완료, 재조사 불필요)**: 벤치마킹 에이전트가 "종목별
프로그램매매 차익/비차익 분리는 재확인해볼 만하다"고 했지만, 이건 이미
§5.29에서 ka90013을 실제 파라미터 여러 조합으로 실호출해 분리 필드
자체가 없음을 확정했다 — 이 항목은 이번 스코프에 포함하지 않는다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.32-1 ✅ | 공매도 소스 조사 | 네이버(종목 상세 PC 페이지 "공매도현황" 탭 또는 그 내부 API — `naver_index.py`/`naver_value_rank.py`가 이미 쓰는 것과 같은 방식으로 페이지 뒤 API 탐색)와 KRX 정보데이터시스템(data.krx.co.kr, 로그인 불필요한 통계 다운로드 포털 — Open API(승인 필요, 이미 403 확인된 것)와는 다른 서비스인지 확인) 양쪽 실호출로 시장 전체(코스피/코스닥)와 종목별 공매도 거래량/거래대금/비중·잔고 데이터 확보 가능 여부 확인 | 실호출로 URL/파라미터/응답 스키마 확정, 못 찾으면 §5.30과 동일한 원칙으로 정직하게 dead-end 문서화(억지 구현 금지) — **완료(2026-07-27)**. 네이버 자체엔 소스가 없고(`finance.naver.com/item/short_trade.naver?code=...`가 KRX 화면을 그대로 iframe으로 삽입할 뿐, 시장 전체 페이지도 없음), 그 iframe이 가리키는 **KRX 정보데이터시스템의 공매도 통계 서브포털(`data.krx.co.kr/comm/srt/srtLoader/...`)이 §7이 이미 기록한 로그인 필수 일반 통계 포털과는 별개의 무인증 서비스**임을 실호출로 확정 — 종목별(MDCSTAT30001_OUT)·시장 전체(MDCSTAT30201_OUT, "업종별" 화면을 시장 자신(idxIndCd=001)으로 재활용)를 모두 찾음. 상세 근거는 `backend/app/clients/krx_short_selling.py` 모듈 docstring 참고 |
| 5.32-2 ✅ | 시장 전체 공매도 수집기 | 5.32-1에서 찾은 소스로 코스피/코스닥 일별 공매도 거래대금·비중 시계열 수집(`macro_series` 재사용 우선 검토, 안 맞으면 신규 테이블) | 실 DB 적재 확인 — **완료(2026-07-27)**. 시장당 6개 필드(공매도 거래량/거래대금, 시장 전체 거래량/거래대금, 두 비중)라 macro_series(단일 값)에 안 맞아 신규 테이블 `short_selling_market` 채택(`collectors/short_selling_market.py`, REGISTRY 등록) — 실 DB에 162행 적재 확인 |
| 5.32-3 ✅ | 종목별 공매도 수집기 | ka10059/ka90013과 동일한 온디맨드+DB캐시 패턴(신규 테이블 또는 기존 확장) — 종목상세 조회 시 캐싱 | 실 DB로 실제 종목 데이터 확인 — **완료(2026-07-27)**. `ProgramTrade`와 동일한 (code, date) PK 모양의 신규 테이블 `short_selling_stock` + `routers/stocks.py`의 `_ensure_short_selling_cached`/`_read_short_selling`(캐시 계약은 `_ensure_program_trade_cached`와 동일, meta.short_selling_error로 부분 실패 흡수) — 005930 실 데이터로 `/api/stocks/005930/series` 응답에 `short_selling` 확인 |
| 5.32-4 ✅ | 프런트 반영 | 대시보드에 공매도 시장 전체 타일/차트, 종목상세 모달에 공매도 섹션 추가 | 코드 리뷰 + `vite build` 클린 확인, curl로 실데이터 확인 — **완료(2026-07-27)**. 대시보드 "시황·자금" 섹션에 "공매도 비중" 타일(대차잔고와 분리된 별개 타일) + `ShortSellingModal`(코스피/코스닥 거래대금 비중 라인차트, `MacroChart` 재사용), 종목상세 모달에 `ShortSellingSection`(`ProgramTradeSection`과 동일한 row-list 패턴) 추가 — `vite build` 클린, 실데이터로 확인 |

**요약**: 네이버는 자체 공매도 데이터가 없고 KRX 정보데이터시스템 화면을 iframe으로 보여줄 뿐이었지만, 그 KRX 서브포털(`/comm/srt/srtLoader/...` + `/comm/bldAttendant/getJsonData.cmd`) 자체가 로그인/OTP 없이 열리는 별개 서비스임을 실호출로 확인해 시장 전체(코스피/코스닥)와 종목별 공매도 거래량/거래대금/비중·순보유잔고를 모두 확보했다 — 대차잔고(KOFIA)는 그대로 두고 별개 지표로 신규 테이블 2개(`short_selling_market`/`short_selling_stock`)를 추가했다.

### Phase 5.33 — 업종 로테이션 감지 (2026-07-28, 뉴스 영상 검토)

사용자가 JTBC 뉴스 클립(2026-07-27, "'7000 넘으면 판다'... '로테이션' 안
나타나는 이유")을 검토해달라고 요청. 요지: 코스피가 7,000선을 넘을 때마다
외국인이 차익실현 매도로 돌아서는 패턴이 반복되고, 개인은 삼성전자·
SK하이닉스만 순매수하고 나머지는 순매도, 기관도 반도체 비중은 줄였지만
그 자금이 다른 업종으로 유의미하게 옮겨가지 않았다는 진단 — 대신 국내
증시에서 빠진 자금이 미국 주식·은행 예금으로 이탈하고 있다는 것. 즉
"로테이션 없음" = 업종 간 자금 순환이 아니라 시장 자체에서 자금이
빠져나가는 상태. 사용자 요청: 이 로테이션이 실제로 있는지 확인하고,
지금은 없는 기능이지만 매번 체크해서 로테이션이 나타나는 순간을 감지하는
기능을 만들자.

**핵심 발견(코드 조사, 재조사 불필요)**: `collectors/market_flow.py`가
이미 매일 호출하는 ka10051(업종별투자자순매수요청) 응답의 `inds_netprps`
배열은 **업종별 전체 행**을 담고 있는데, 지금은 "종합"(시장 전체 합계)
행 1개만 골라 쓰고 나머지 업종별 행은 전부 버리고 있었다(`clients/
kiwoom.py` "ka10051 추가 검증" 절 — 투자자 13분류 전부 업종별로도
이미 오고 있음, 필드: `frgnr_netprps`(외국인)/`orgn_netprps`(기관계) 등).
**새 외부 호출 없이** 이미 받는 응답에서 버려지던 부분을 살리면 업종별
수급 데이터를 얻을 수 있다.

**설계 원칙(§5 그대로)**: "로테이션 있다/없다"를 단정하는 블랙박스
판정을 만들지 않는다 — §5.15/§5.23/§5.26이 이미 겪은 것처럼, 백테스트
없이 "신호"라고 부르면 근거 없는 판단이 된다. 대신 §5.18/§5.19(쏠림
비율)와 같은 **관찰 지표**로 설계한다: 업종별 자금 유입/유출 배율을
투명하게 보여주고, "자금이 업종 간에 순환하는지(유입 업종 총합 ≈ 유출
업종 총합) vs 시장에서 이탈하는지(전체 순매수 총합 자체가 감소)"를
사용자가 직접 판단할 수 있는 근거 자료를 제공한다.

**검증 계획**: 구현 후 실제 최근 데이터로 돌려서 이 뉴스가 진단한
"로테이션 없음"(반도체 비중 축소가 다른 업종 유입으로 이어지지 않음)
상황과 일치하는지 확인 — 일치하면 이 지표가 실제 현상을 제대로 포착함을
실증하는 좋은 근거가 된다(§5.32의 공매도 전면금지 기간 교차검증과 같은
성격의 신뢰성 확인).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.33-1 ✅ | 업종별 투자자 순매수 수집 확장 | `market_flow.py`가 이미 호출하는 ka10051 응답에서 버려지던 업종별(`inds_netprps` 전체) 행을 파싱해 신규 테이블(예: `SectorFlow`: sector_code, sector_name, market, date, 외국인/기관계/개인 net_value)에 upsert — 새 외부 호출 없음 | 실 DB로 여러 업종의 일별 수급 데이터 적재 확인, `group_snapshot.py`가 쓰는 기존 업종 분류(79개)와 코드 체계가 다르면 매핑 관계 문서화 — **완료(2026-07-28)**. 실호출로 `inds_netprps` 실제 shape 확정: KOSPI 28행("001_AL"=종합 + "002_AL"~"004_AL" 대형/중형/소형주 + "005_AL"~"030_AL" 24개 산업 업종), KOSDAQ 32행("101_AL"=종합 + "103_AL"~"129_AL"/"141_AL" 22개 산업 업종 + "138_AL"~"151_AL" 9개 지수구성 분류 KOSDAQ 100/MID 300/SMALL 등) — 종합 행과 완전히 동일한 13개 투자자 필드가 업종별 행에도 그대로 존재함을 확인. 신규 테이블 `SectorFlow`(PK `market`+`sector_code`+`date`, 컬럼 `frgnr_net_value`/`orgn_net_value`/`ind_net_value` 3종만 — 13종 전부는 이번 범위 밖) 추가, 마이그레이션 `ca96115c3353`. `collectors/market_flow.py`의 `collect()`가 raw `inds_netprps`를 1회만 받아 종합 행(`_summary_flows_from_rows`, 기존 로직 그대로 분리)과 업종별 행(`_parse_sector_rows`, 신규) 양쪽에 공유 — 새 REGISTRY 항목 없이 같은 세션·같은 잡에 편승(§5.33 문서 참고). **코드 체계 매핑 결론**: `group_snapshot.py`(네이버, 업종 79개/테마 266개, GICS 계열 세분류)와는 완전히 다른 taxonomy라 매핑 테이블을 만들지 않고 독립 체계로 취급 — 실측 근거로 KOSPI "전기/전자"(013_AL) 하나가 네이버의 "반도체와반도체장비"/"전자장비와기기"/"전자제품"/"디스플레이패널" 등 여러 세부 업종으로 쪼개져 있음을 확인(`app/models.py` SectorFlow docstring, `app/quant/sector_rotation.py` 모듈 docstring에 상세 문서화) |
| 5.33-2 ✅ | 로테이션 관찰 지표 설계 | 업종별 최근 활동량을 자기 자신의 평소(20일) 대비 배율로 정규화(§5.19/§5.26 패턴 재사용) — 유입 상위/유출 상위 업종 랭킹 + 전체 순매수 총합 추이를 나란히 제공(순환 vs 이탈 판별 근거) | 단위테스트로 배율 계산 정확성 확인, 실 DB로 현재 반도체 업종 유출·다른 업종 무유입 여부가 뉴스 진단과 일치하는지 검증 — **완료(2026-07-28)**. `app/quant/sector_rotation.py::compute_sector_rotation` 구현 — 외국인+기관계 **signed**(부호 있는) net_value 합을 "업종 자금 흐름"으로 쓰고(방향이 핵심이라 §5.18/§5.19의 절댓값 활동량과 다름), `multiple = 오늘_signed / 평소_activity`(분모는 절댓값 평균, `volume_surge.py`의 recent/baseline 비중첩 패턴 재사용)로 정의 — signed÷signed 배율은 baseline이 0 근처거나 부호가 같이 뒤집히면 무의미해지는 수학적 결함이 있어 분모만 unsigned로 뒀다(모듈 docstring에 근거 상세). 시가총액 규모별/지수구성 분류(`NON_INDUSTRY_SECTOR_CODES`)는 랭킹에서 제외. "로테이션 있다/없다" 판정 없이 유입/유출 랭킹 + 보조 통계(`gaining_sum`/`losing_sum`/`aggregate_delta`)만 반환(단위테스트 8개, 가짜 market 문자열로 격리 — 실데이터와 같은 sector_code를 실제 market명으로 테스트하면 실 이력이 베이스라인에 섞여 들어가는 문제를 실측으로 발견해 우회). 실 DB(43거래일 백필) 검증: 2026-07-28 기준 KOSPI 집계 signed 합 -406.34억(평소 대비 -182.61억 추가 하락), 유입합 18.07억 vs 유출합 -424.41억(오프셋비 ~4%) — 유출을 상쇄할 유입이 거의 없어 뉴스의 "로테이션 없음" 진단과 정성적으로 일치. "전기/전자"(013_AL, 반도체 프록시)는 today=-167.55억, baseline_signed_avg=-134.705억으로 **평소에도 이미 순매도 기조**였고 오늘은 그 평소보다 오히려 작은 배율(-0.56배)이라 "오늘 하루의 극단적 이벤트"라기보다 "지속적 순매도 추세"에 가까움 — 12일치 비중복 관측 전부가 극단적으로 한쪽으로 쏠려(오프셋비가 항상 0에 가깝거나 매우 큼, 1.0 근처인 날이 하루도 없음) 개별 업종 간 균형 잡힌 로테이션보다는 시장 전체가 동시에 위험선호/회피로 움직이는 패턴에 가까워 보임 — 다만 3주 표본(12개 유효일)은 매우 작아 단정할 수 없음, 앞으로 이 엔드포인트를 계속 체크하며 축적하는 것이 이 기능의 원래 목적 |
| 5.33-3 ✅ | API + 프런트 반영 | 업종 유입/유출 랭킹 엔드포인트 + 대시보드 카드(업종·테마 강약 트리맵 인근에 배치, 관찰 서술만·매매 판단 문구 없음) | curl로 실데이터 확인, 코드 리뷰 + `vite build` 클린 확인 — **완료(2026-07-28)**. `GET /api/markets/{market}/sector-rotation`(`routers/markets.py`, kospi/kosdaq만 허용) 추가, `compute_sector_rotation`을 그대로 노출. 프런트 `SectorRotationCard`(`DashboardPage.jsx`)를 업종·테마 트리맵 바로 아래 배치 — 코스피/코스닥 토글 + 유입 상위/유출 상위 2열 + "평소 대비 N배" 텍스트 + 유입합/유출합/전체 합계 보조 통계 한 줄, "매수"/"매도"/"로테이션 있음" 등 판정 문구 없음. `vite build` 클린, curl로 실데이터 확인 완료 |

**요약**: `market_flow.py`가 매일 호출하던 ka10051 응답에서 버려지던 업종별 행(KOSPI 27개/KOSDAQ 31개, 종합 행 제외)을 새 외부 호출 없이 살려 `sector_flow` 테이블에 적재하고, 외국인+기관계 signed net_value를 업종 자기 자신의 20일 평소 대비 배율로 정규화한 관찰 지표(`quant/sector_rotation.py`)를 만들었다. 43거래일 백필 실데이터로 확인한 결과 KOSPI는 유출을 상쇄할 유입이 거의 없고(오프셋비 ~4%), "전기/전자"(반도체 프록시)는 평소부터 이미 순매도 기조라는 점에서 뉴스의 "로테이션 없음" 진단과 정성적으로 일치했다 — 다만 관측일이 12일뿐이라 확정적 결론은 아니고, 이 지표를 계속 체크하며 데이터를 쌓아가는 것이 원래 목적이다. 판정(로테이션 있다/없다)은 어디에도 반환·표시하지 않는다(§5.15/§5.23/§5.26 house rule 유지).

### Phase 5.34 — 지지선/저항선(거래량 프로파일) 감지 (2026-07-28 사용자 요청)

사용자: "특정 지점에서 매수, 매도가 많은 것도 알아내야 해.. 지지선 혹은
저항선 말이야." — 특정 가격대에 과거 거래량이 몰려 있으면 그 가격대가
다시 오면 매수/매도 압력이 몰려 지지·저항으로 작용한다는 고전적
기술적분석 개념(거래량 프로파일/Volume Profile, POC)을 우리 데이터로
감지하는 기능.

**데이터 현실 점검(설계 전 확인)**: 진짜 "가격대별 체결 거래량"(틱 단위
volume-at-price)은 우리에게 없다 — 갖고 있는 건 일봉(open/high/low/
close/volume)과 온디맨드 분봉(1분 단위 OHLCV)뿐이다. 그래서 이 지표는
**근사치**다 — 하루(또는 1분봉 한 개)의 거래량을 그날의 저가~고가
구간에 분배해 가격 구간별로 누적하는 방식(일봉/분봉 기반 거래량
프로파일 근사, 실전 HTS들도 틱 데이터가 없을 때 흔히 쓰는 방식). 이걸
숨기지 않고 "근사치"임을 명시한다 — §5 "정직한 표시" 원칙, 백테스트
없이 "이 가격대가 진짜 지지선이다"라고 단정하지 않는다(§5.15/§5.23/
§5.33과 동일한 house rule — 관찰 지표로만 제공, 판정 없음).

**설계**:
1. 순수 계산부(`quant/volume_profile.py`) — OHLCV 리스트(일봉 또는
   분봉, 이미 있는 `_read_candles`/`get_market_series_from_db`/온디맨드
   분봉 응답 재사용, 새 데이터 수집 없음)를 받아 가격 구간(예: N=50
   bin)으로 나누고, 각 봉의 거래량을 그 봉의 저가~고가 구간에 걸쳐
   분배(균등분배가 가장 단순 — 정교한 삼각분포 등은 과설계, 근사치라는
   전제하에 단순함 우선)해 구간별 누적 거래량(프로파일)을 만든다.
   그 프로파일에서 국소 최댓값(피크)들을 지지/저항 후보로 추출하고,
   전체 최댓값(POC, Point of Control)을 별도로 표시한다.
2. 종목/지수 아무 대상이나 적용 가능한 범용 함수로 만든다(이미 있는
   `_read_candles`(종목)/`get_market_series_from_db`(지수) 응답 형태를
   그대로 입력으로 받음).
3. API: 종목상세/지수 시리즈 조회에 옵션으로 얹거나 별도 엔드포인트로
   제공(구현 시 더 간단한 쪽으로 판단). 프런트: `CandleChart.jsx`에
   수평 참조선(지지/저항 가격대) 오버레이 추가 — lightweight-charts의
   `createPriceLine` 활용, 기존 `overlay` prop(시계열 라인, VWAP용)과는
   다른 새 prop 필요.
4. "매매 신호"가 아니라 "과거 이 가격대에서 거래가 많이 몰렸다"는 관찰
   서술만 — 색상도 매매 신호로 안 보이게 중립 톤 유지.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.34-1 | 거래량 프로파일 계산 함수 | `quant/volume_profile.py` 신규 — OHLCV 리스트를 받아 가격 구간별 누적 거래량 프로파일 + 국소 피크(지지/저항 후보) + POC 추출 | 단위테스트로 합성 OHLCV 데이터에 대한 프로파일/피크 계산 정확성 확인 |
| 5.34-2 | API 반영 | 종목상세 또는 지수 시리즈 조회에 거래량 프로파일 결과 추가(신규 엔드포인트 또는 기존 확장, 구현 중 판단) | curl로 실제 종목/지수 데이터에 대한 지지/저항 후보 가격대 확인 |
| 5.34-3 | 프런트 반영 | `CandleChart.jsx`에 지지/저항 수평선 오버레이(중립 톤, "근사치" 명시), 종목상세/지수 캔들차트에 적용 | 코드 리뷰 + `vite build` 클린 확인 |

### Phase 5.35 — 거래량 프로파일 일별 스냅샷 적재(추이 분석 기반) (2026-07-28 사용자 요청)

사용자: "단발성으로 확인 하지 말고.. 누적 정보로 추이 분석을 해야 하는데
그렇게 저장하고 있니?" — §5.34의 거래량 프로파일이 요청마다 최근 N일
캔들을 다시 읽어 그 자리에서 계산하는 완전 온디맨드 방식이라(DB에
결과를 남기지 않음) "POC가 어느 방향으로 이동 중인지" 같은 추이를 볼
방법이 없었다. 매일 배치로 스냅샷을 쌓아 추이 조회가 가능한 구조로
바꾼다.

**스코프 조사 결과(설계 전 확인)**:
- 지수(코스피/코스닥/선물)는 `index_ohlcv`에 이미 매일 배치로 전량
  쌓이고 있어(`collectors/ohlcv.py::collect_ohlcv`) 바로 스냅샷 가능.
- 개별 종목은 `stock_ohlcv`가 사용자가 열어본 종목만 온디맨드로
  캐시되는 구조라(`routers/stocks.py::_ensure_candles_cached`) 전
  종목(4305개) 스냅샷은 불가능 — 사용자 지적대로 "지수에 영향을 많이
  주는 종목" 후보군으로 스코프를 좁힌다. 다만 이 프로젝트엔 시가총액/
  지수 편입비중 데이터가 없어 진짜 "지수 가중치" 기준은 못 만든다 —
  대신 이미 매일 배치로 쌓이는 "오늘 활동성 상위" 3개 테이블(수급 상위
  `value_rank`, 거래대금 상위 `flow_rank`, ETF 경유 상위 `flow_path`)의
  코드 합집합을 근사 기준으로 쓴다(대형주가 반복적으로 상위에 뜨는 경향
  때문에 실용적으로는 나쁘지 않은 근사 — 사용자 확인 완료).
- 이 세 테이블의 코드를 누적 등록할 대상으로 **`watchlist` 테이블**을
  재사용한다 — Phase 2-3 설계 당시("일별 수집 대상 종목") 만들어졌지만
  실제로는 어디에도 연결되지 않은 채 0행으로 방치돼 있던 걸 발견했다
  (`models.py:184`, PLAN.md 옛 §2-3 참고). 정확히 지금 필요한 개념이라
  되살려 쓴다 — 한 번 오르면 계속 유지(삭제 없음), 시간이 지날수록
  "자주 활동하는 종목군"으로 자연 수렴.

**설계(3단 파이프라인, 반드시 이 순서로 실행돼야 함)**:
1. `collectors/watchlist_sync.py` — `value_rank`/`flow_rank`/`flow_path`의
   `target_date`(또는 그 날짜에 아직 데이터가 없으면 가장 최근 날짜로
   자동 대체 — 기존 self-healing 관례) 코드 합집합을 `watchlist`에
   `ON CONFLICT (code) DO NOTHING`으로 upsert(신규 등록만, 삭제 없음).
2. `collectors/stock_ohlcv_watchlist.py` — `watchlist`의 전 코드에 대해
   일봉을 배치로 갱신. `routers/stocks.py`의 기존 온디맨드 캔들
   fetch/upsert 로직(`_ensure_candles_cached`/`_upsert_ohlcv_rows`)을
   공용 모듈로 추출해 재사용(중복 구현 금지) — 다만 종목별 실패가 배치
   전체를 막지 않도록 코드별 try/except로 격리(`short_selling_market.py`
   시장별 격리와 동일 패턴)하고, 네이버 소스에 부담을 주지 않도록 코드
   사이에 짧은 지연을 둔다.
3. `collectors/volume_profile_snapshot.py`(job명 `volume_profile_daily`) —
   지수 3종(`kospi`/`kosdaq`/`futures`, `routers/markets.py`의 MARKETS와
   동일 — `services.py::get_market_series_from_db` 재사용) + `watchlist`
   전 종목을 대상으로 `quant/volume_profile.py`의
   `compute_volume_profile`/`detect_levels`를 돌려 신규 테이블
   `volume_profile_daily`에 upsert.

**순서 보장**: `collectors/__init__.py::register_all()`의 임포트 순서가
곧 `_run_all_jobs`의 실행 순서(REGISTRY는 dict라 삽입 순서 유지,
`scheduler.py::_run_all_jobs` 확인 — 순차 for 루프, 병렬 아님)이므로 이
세 모듈은 반드시 `value_rank`/`flow_rank`/`flow_path`/`ohlcv`보다
뒤, 그리고 이 셋끼리도 watchlist_sync → stock_ohlcv_watchlist →
volume_profile_snapshot 순으로 임포트한다 — 기존 알파벳순 관례를
의도적으로 깨는 것이므로 `__init__.py`에 왜 순서를 지켰는지 주석을
남긴다. 이와 별개로 방어적으로 각 잡이 "그날 데이터가 아직 없으면
최신 가용 데이터로 대체"하는 self-healing도 유지한다(수동 개별 실행,
향후 재정렬 등에 대비).

**테이블 설계**: `volume_profile_daily` — PK
`(entity_type, entity_code, date)`, `entity_type`은 `"index"|"stock"`
(지수 코드는 `stocks.code`에 없으므로 FK 없이 문자열로 — `market_flow`/
`sector_flow`가 이미 쓰는 방식과 동일), `poc_price`/`levels`(JSONB,
`detect_levels()` 결과 그대로)/`bar_count`/`total_volume`/
`lookback_days` 컬럼.

**API**: 프런트 변경 없이(하루치만 쌓인 시점엔 추이 그래프를 그려도
의미가 없음 — 데이터가 쌓인 뒤 별도 단계로 미룬다) 최소한의 조회
엔드포인트만 추가— `GET /api/markets/{market}/volume-profile-history`,
`GET /api/stocks/{code}/volume-profile-history` — 저장된 스냅샷을
그대로 반환(재계산 아님), curl로 누적 확인용.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.35-1 ✅ | watchlist 재활용 | `collectors/watchlist_sync.py` 신규 — value_rank/flow_rank/flow_path 코드 합집합 upsert | 배치 실행 후 watchlist 행 수 증가 확인(DB) — 실행 결과 63행 신규 삽입(합계 430행) 확인 |
| 5.35-2 ✅ | 종목 일봉 배치 | `collectors/stock_ohlcv_watchlist.py` 신규, 기존 캔들 fetch/upsert 로직 공용화(`services.py`로 이전) | 배치 실행 후 watchlist 종목들의 stock_ohlcv 갱신 확인(DB) — 실행 결과 430종목 중 79,531행 upsert, 실패 0건, distinct 코드 20→436 확인 |
| 5.35-3 ✅ | 프로파일 스냅샷 적재 | `collectors/volume_profile_snapshot.py` 신규 + `volume_profile_daily` 테이블/마이그레이션(`770ef1e191e5`) | 배치 실행 후 지수 3종 + watchlist 종목 행 생성(433행), POC가 §5.34 온디맨드 계산과 일치 확인(005930: 저장된 poc_price=264775.0 == 온디맨드 재계산 poc_price, total_volume은 NXT 장중 재조회로 소폭(약 0.02%) 차이 — 당일 거래량이 그 사이 갱신된 정상적인 차이) |
| 5.35-4 ✅ | 조회 API | market/stock 라우터에 `volume-profile-history` 엔드포인트 추가 | curl로 누적 스냅샷 조회 확인 — `/api/markets/kospi/volume-profile-history`, `/api/stocks/005930/volume-profile-history` 둘 다 실데이터 반환 확인 |
| 5.35-5 ✅ | 순서/자가치유 검증 | `collectors/__init__.py` 임포트 순서 + 각 잡의 "최신 가용 데이터 대체" 로직 | 단위테스트(18개 신규, 전체 590 passed) + admin 수동 트리거로 3단 순차 실행 확인(watchlist_sync→stock_ohlcv_watchlist→volume_profile_daily, collect_log 순서로 확정) |

### Phase 5.36 — 시장 위험 경보 상단 배너(서킷브레이커/사이드카/거래량 급증) (2026-07-28 사용자 요청)

사용자: 오늘 코스피 서킷브레이커 발동 수준(-8%) 급락을 실측으로 확인해 준
직후, "하락폭 혹은 볼륨이 크면 뭔가 이슈를 알려줘야 하지 않을까? 위험하다고
경고 발동을 해줘야 할 것 같아.. 상단 배너로 말야.."

**설계 전 조사 결과**:
- 서킷브레이커(코스피/코스닥 각각 전일 종가 대비 8%/15%/20% 하락, 통상 1분
  지속 시 발동)와 사이드카(코스피 — K200 선물가격이 기준가 대비 ±5% 변동,
  통상 1분 지속 시 프로그램매매 호가효력 5분 정지)는 KRX의 실제 공식
  제도다 — 임의 임계값이 아니라 이미 정해진 규정 수치를 그대로 쓴다. 다만
  이 기능은 우리가 가진 1분봉 종가로 "그 임계값에 도달했는지"를 근사
  판정할 뿐, KRX의 실제 발동 선언(정확한 1분 지속 판정, 정확한 발동
  시각)을 직접 수신하는 공식 채널이 아니다 — "발동되었다"고 단정하지 않고
  "발동 기준에 해당하는 변동폭"이라고 근사·관찰로만 표현한다(§5 house
  rule과 동일한 정직한 표시 원칙).
- 코스닥 사이드카는 코스닥150 선물 기준인데 이 프로젝트엔 그 데이터가
  아예 없다(조사 완료) — 지원 불가로 명시하고 조용히 생략하지 않는다.
- 거래량 급증은 이미 §5.24(`quant/volume_surge.py::compute_volume_surge`)가
  계산해 `GET /api/markets/index-tiles/live`의 kospi/kosdaq
  `volume_surge.multiple` 필드로 이미 노출되고 있다 — 이건 KRX 공식 제도가
  아니라 우리가 정하는 자체 휴리스틱 임계값이므로, 서킷브레이커/사이드카와
  섞어 "공식 제도"처럼 보이지 않게 구분해서 표시한다.
- `_index_tile_prev_close`(전일 확정 종가, 오늘 제외)와 `_index_tile_from_
  intraday`/`_index_tile_futures_live`(실시간 현재가)가 이미
  `index-tiles/live`에 다 있다 — 이 배너는 새 외부 호출·새 엔드포인트 없이
  그 응답에 판정 필드만 얹는다.
- 프런트에 이미 `.banner` 클래스가 있지만(NXT/장마감 안내용) 의도적으로
  "경고색을 넣지 않는다"는 기존 관례를 따른다(`DashboardPage.jsx` 주석).
  이번 배너는 관찰용 오버레이가 아니라 실제 규정 임계값 도달이라는 사실을
  알리는 것이라 그 관례의 대상이 아니다 — 이 배너만 예외적으로 경고 톤
  (심각도별 색상)을 쓴다.

**설계**:
1. `quant/risk_alert.py`(순수 계산, DB/세션 무관) —
   `classify_market_risk(kospi, kosdaq, futures)`: `index-tiles/live`가 이미
   반환하는 시장별 dict(`close`/`change_rate`/`volume_surge` 등)를 그대로
   입력받아 서킷브레이커 단계(0~3)/사이드카 여부(코스피만, 코스닥은
   `supported: false`)/거래량 급증 여부를 판정해 반환. 임계값은 이름 붙은
   상수로(8/15/20/±5/거래량 배수 자체 기준) 문서화.
2. `routers/markets.py::index-tiles/live` 응답에 `"risk"` 필드로 얹는다(새
   외부 호출 없음, 기존 60초 캐시 재사용). 장 마감(`market_closed: true`)
   이면 위험 배너는 "지금 당장의 위험"이 아니므로 판정을 생략하거나 프런트가
   숨긴다.
3. 프런트: 새 배너 컴포넌트 — 심각도(서킷브레이커 3>2>1 > 사이드카 > 거래량
   급증) 중 가장 높은 걸 헤드라인으로, 나머지 활성 조건은 보조 텍스트로.
   "발동되었습니다" 단정 대신 "발동 기준(-8%)에 해당하는 변동폭이 감지됨"
   같은 관찰형 문구. 세션 내 닫기 가능하되, 더 심각한 단계로 악화되면 다시
   노출.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.36-1 ✅ | 위험 판정 함수 | `quant/risk_alert.py` 신규 — CB/사이드카/거래량 급증 판정 | 단위테스트(23개)로 각 단계 경계값 확인 |
| 5.36-2 ✅ | API 반영 | `index-tiles/live` 응답에 `risk` 필드 추가 | curl로 오늘 실데이터 기준 코스피 CB 도달(-9.3%) 확인 |
| 5.36-3 ✅ | 프런트 배너 | 심각도별 경고 톤 상단 배너, 관찰형 문구, 세션 닫기+악화 시 재노출 | 코드 리뷰 + vite build 클린 + 브라우저 확인(오늘 실데이터로 실제 렌더 확인) |

**추가 요청(2026-07-28, 같은 대화 중)**: 사용자 — "평소보다 외인 혹은 기관의
기울기가 낮으면 위험 경고를 보내주는것도 추가해봐.. 투자자별 수급 요약을
활용하면 되지 않을까해.." → "기울기"는 이미 §5.17(`quant/flow_acceleration.py`)이
계산해 둔 `recent_velocity`/`prior_velocity`(각 30분 구간 순매수 변화량, intraday_
sample 재사용, 새 수집 불필요)와 정확히 같은 개념이다 — 이미 `/api/markets/regime`
엔드포인트가 코스피/코스닥 × 외국인/기관계 4개 조합 전부에 대해 이 값을 계산해
두고 있다(`routers/markets.py::_compute_regime_combo`).

**주의(§5.17 기존 원칙과의 관계)**: `flow_acceleration.py` 모듈 docstring은
"가속도는 아직 정규화/검증 안 된 신호라 `_judge_regime`(코스닥우세/코스피우세
같은 방향성 종합판정)에는 절대 섞지 않는다"고 명시했다 — 이 원칙은 그대로
유지한다. 이번에 추가하는 것은 그 종합판정이 아니라 §5.36의 위험 배너(순수
관찰 알림, "매매 신호" 판정이 아님)이므로 이미 배너에 들어가 있는 거래량
급증(§5.24, 이 역시 백테스트로 검증된 적 없는 자체 휴리스틱)과 같은 급으로
취급한다 — "공식 제도 아님, 검증 안 됨, 참고용" 문구를 그대로 계승.

**설계 추가**:
- `recent_velocity < 0`이고 `prior_velocity < 0`(둘 다 매도 중)이며
  `abs(recent_velocity) >= FLOW_SLOPE_ALERT_MULTIPLE * abs(prior_velocity)`
  (직전 30분 대비 매도 속도가 그 배수 이상 빨라짐)면 경보. 방향 전환(매수→매도)
  케이스는 배수 비교가 무의미해지므로 이번 스코프에서 제외(단순함 우선, 필요하면
  나중에 별도 추가).
- `index-tiles/live`의 `_warm_index_tiles_live`가 이미 session을 들고 있으니
  `flow_acceleration.compute_flow_acceleration`을 4개 series_key
  (`flow_kospi_외국인`/`flow_kospi_기관계`/`flow_kosdaq_외국인`/
  `flow_kosdaq_기관계`)에 대해 직접 호출해(새 엔드포인트·새 프런트 fetch 없음)
  `risk` 안에 통합한다 — `/api/markets/regime`과 별개로 한 번 더 계산되는
  중복이 생기지만, 각각 가벼운 인덱스 조회 3회뿐이고 두 엔드포인트가 서로의
  캐시에 의존하지 않는 편이 더 단순하다(이 코드베이스의 기존 라이브 엔드포인트들도
  서로 캐시를 공유하지 않고 각자 계산하는 방식을 이미 쓰고 있음).
- 심각도는 사이드카/서킷브레이커(공식 제도)보다 낮고, 거래량 급증과 같은
  "자체 관찰" 급으로 — 정확한 상대 순서는 구현 시 판단.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.36-4 ✅ | 수급 가속도(기울기) 경보 추가 | `risk_alert.py`에 판정 함수 추가, `index-tiles/live`에서 4개 series_key 가속도 계산해 통합, 프런트 배너에 새 alert kind 반영 | curl로 실데이터 확인(오늘은 조건 미충족 확인, 강제 모킹으로 프런트 렌더 검증) + 단위테스트(10개 추가, 총 625 passed) + vite build 클린 |

## 5.37 — 경쟁 서비스 벤치마킹 조사 (2026-07-30, 조사 에이전트 위임)

사용자: "타 서비스와 비교해서 우리에서 부족한 부분을 찾아봐.. 1. 없는거.. 2.
있지만 로직부분에서 부족한거.." — 국내 HTS/MTS(키움 영웅문, 삼성증권 mPOP,
토스증권, 네이버페이 증권, 카카오페이증권, 미래에셋 m.Stock), 국내 퀀트/
스크리닝 툴(뉴지스탁 GenPort, 퀀터스), 해외 참고(TradingView, Finviz,
Stock Rover)까지 웹 조사(뉴스/공시는 기존 결정대로 계속 스코프 밖).

### A. 없는 기능 (조사 결과, 우선순위 순)

1. **알림/notification 시스템 자체가 없음** — 조사한 모든 서비스가 최소
   가격 알림은 기본 제공(키움/삼성/토스는 커스텀 조건 알림까지). 테이블
   스테이크스급 공백.
2. **다중 조건 검색식(AND/OR, 저장·상시감시)** — 키움[0150]/삼성 mPOP
   [1503]만 보유, 네이버는 고정 프리셋 5개뿐.
3. **사용자 정의 백테스트/전략 빌더** — 뉴지스탁 GenPort/퀀터스급 프로슈머
   영역(연 20만~120만원대 구독) — 지금 스코프엔 과함, 참고만.
4. **종목별 VI 근접 스크리닝** — 미래에셋 KAIROS에만 있음. 우리 서킷
   브레이커/사이드카는 지수·선물 레벨만.
5. **상장주식수 대비 수급 비중(%) 정규화** — 씽크풀이 이렇게 함(원화
   절대값 대신 %). 우리가 이미 시장 전체 쏠림비율에 적용한 "시총 편향
   보정" 원칙을 종목 단위 수급에도 적용하는 자연스러운 확장.
6. 커뮤니티 공유 스크린/전략 마켓플레이스, 사용자 조정 가능한 스코어
   가중치 노출(Stock Rover), 생존편향 보정 백테스트 유니버스(Finviz
   Elite) — 참고 수준, 우선순위 낮음.
7. (뉴스/공시 기반 AI 시그널 — 토스/미래에셋이 최근 추가 중이라는데 스코프
   밖 유지)

### B. 있지만 로직이 약한 것

1. **수급이 절대값/자기 과거 대비 위주, 유니버스 내 상대순위(percentile)가
   없음** — 뉴지랭크는 시총 그룹 내 상대 순위를 매김. 우리는 "이 종목이
   비슷한 규모 종목들 대비 얼마나 특이한지"를 못 봄.
2. **스마트머니 vs 노이즈 필터링(헤지/차익 매매 vs 순수 방향성 매매 분리)**
   — 하나증권 리서치 수준의 정교한 분해인데 어디에도 퍼블릭 제품으로
   없음(만들면 선도지만 데이터 난이도·불확실성 높음 — 이번 스코프에서는
   보류, 나중에 별도로 재검토).
3. **서킷브레이커/사이드카 외 KRX 공식 경보 등급 누락** — 투자주의/경고/
   위험 종목 지정, 단기과열 단일가매매 지정도 KRX 공식 제도인데 우리
   위험 배너(§5.36)가 안 잡고 있음. 기존 "공식 임계값 + 관찰형 문구"
   원칙에 그대로 확장 가능.
4. **스켈핑 스크리너 자체의 적중률 검증 없음** — 퀀터스/GenPort는 스크리닝
   결과의 과거 승률을 보여줌. 우리도 이미 `scalp_pick`/`scalp_tracker`
   (§5.7 — 진입 시점·이후 5/15/30/60분·EOD change_rate 기록)로 재료는
   쌓고 있으니, 이 데이터를 실제로 집계해 노출하는 게 자연스러운 다음
   단계.

**우리가 이미 앞서는 것(참고, 작업 대상 아님)**: 연속매수매도 스트릭 +
익일수익률 백테스트 조합(경쟁사는 순위만 보여주고 백테스트 검증 없음),
수급 가속도(기울기) 지표, 자기 과거 분포 대비 백분위 수급 랭킹 — 조사한
어디에도 없었음.

**다음 단계**: 사용자가 "2번(있지만 로직 부족한 것)부터 보완하자"고 확정
— B-1(수급 유니버스 상대순위)/B-3(KRX 경보 등급 확장)/B-4(스크리너
적중률 검증) 3개를 우선 스코프로 하고, B-2(스마트머니 분해)는 데이터
난이도가 높아 이번엔 보류. 아래 Phase 5.38/5.39/5.40에서 각각 상세 설계.

### Phase 5.38 — 수급 유니버스 상대순위(percentile) (2026-07-30, §5.37 B-1)

**설계 전 확인**: `value_rank`(거래대금 상위, 시장당 top100) 수집기가 이미
소스(naver_value_rank) 응답의 `marketValueRaw`(시가총액/AUM)를 받아 turnover
계산에만 쓰고 버리고 있었다(`collectors/value_rank.py`) — Phase 5.35의
"이미 받아오고 있었는데 저장 안 했다" 패턴과 동일. 저장만 하면 새 외부
호출 없이 시총 데이터가 생긴다. 그리고 그 동일 종목군(코스피+코스닥
거래대금 상위 최대 200개)에 대해 `stock_flow`(외국인+기관 순매수)도
이미 10분마다 수집 중이다(`collectors/live_refresh.py::_run_stock_flow_scan`).
즉 시총·수급 둘 다 이미 있는 데이터라 조인만 하면 된다.

**설계**: 그날의 value_rank 종목군을 시장별(코스피/코스닥 분리 — 안 그러면
쏠림 비율과 같은 시총 편향 재발)로 시가총액 4분위(또는 구현 시 적절한
tier 수)로 나누고, 각 tier 안에서 그날 순매수(`stock_flow`)의 percentile을
계산한다. "이 종목이 비슷한 규모 종목들 대비 수급이 얼마나 몰렸는지"를
보여주는 관찰 지표 — 매매 신호 아님, 이 지표 자체의 예측력도 검증된 적
없음을 명시.

**스코프 한계(정직하게 명시)**: 전체 시장(~4천 종목)이 아니라 value_rank
top100×2(코스피/코스닥)만 대상 — "그날 거래대금 상위권 안에서의 상대
순위"이지 전 시장 대비가 아니다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.38-1 | 시가총액 저장 | `ValueRank`에 `market_value_million` 컬럼 추가(마이그레이션) + `collectors/value_rank.py`가 이미 파싱하는 값을 upsert에 포함 | 실 DB에 값 적재 확인 |
| 5.38-2 | percentile 계산 함수 | 신규 `quant/flow_percentile.py` — value_rank+stock_flow 조인, 시장별 시총 tier 내 순매수 percentile 산출(순수 함수) | 단위테스트(합성 데이터로 tier 분리·percentile 정확성 확인) |
| 5.38-3 | API 반영 | 종목상세(`stock_series`) 또는 신규 엔드포인트에 반영(구현 시 판단) | curl로 실데이터 확인 |
| 5.38-4 | 프런트 반영 | 종목상세에 "동일 시총 그룹 내 수급 상위 N%" 표시, 관찰형 문구 | vite build 클린 + 코드리뷰 |

**완료(2026-07-30)**. `models.py::ValueRank.market_value_million`(BigInteger,
nullable — 과거 행은 backfill 불가) 추가 + 마이그레이션
`bb39bbfc5f0c_value_rank_market_value_million.py`, `collectors/value_rank.py`가
이미 계산해 두던 `market_value` 지역변수를 upsert values/on_conflict set_에
그대로 얹었다(신규 호출 없음). `quant/flow_percentile.py::
compute_flow_percentiles(rows, tier_count=4)` — **tier는 시총 "값" 사분위가
아니라 "순위" 기준 4등분**(초대형주 1~2개가 값 분포를 왜곡해 tier별 표본
수가 극단적으로 불균등해지는 것을 방지, §5.19와 같은 클래스의 판단),
percentile은 동점 평균 처리하는 표준 percentile-rank 공식
`(미만 개수 + 0.5×동점 개수) / tier_size × 100`. 표본 부족 기준은
`tier_count × 2`(tier당 최소 2개) — 미달이면 `reason`을 채워 정직하게 실패
(quant/sector_rotation.py 관례). flow_net_value 조합은 기존 관례(외국인+
기관계 합, `routers/scalp.py::_stock_flow_lookup`/`quant/screener.py`와 동일)를
그대로 재사용, 새 조합 발명 안 함. 단위테스트 8개(합성 데이터: tier 분리,
percentile 손계산 검증, 시장별 완전 분리 — KOSDAQ 종목이 KOSPI 종목과 섞여
tier 분류되지 않음을 확인, 결측치 무시, 표본 부족 경계값). **API는
`stock_series`에 `include_flow_percentile`(옵트인, `include_volume_profile`과
동일한 패턴) 확장으로 결정** — 종목 하나 조회에도 그 시장 전체 peer(최대
100개)를 다시 조인해야 해서 turnover 단일행 조회보다는 무겁지만, 인덱스된
PK 조회 2번(value_rank 100행 + stock_flow IN절)뿐이라 캐싱 없이 매 요청
계산해도 충분히 가볍다고 판단(별도 60초 캐시 안 씀 — `_warm_regime`류의
무거운 시계열 집계와는 체급이 다름). `_read_flow_percentile`이 종목의 최신
value_rank 스냅샷(날짜+시장)을 찾고, 그 peer 전체(ETF 제외 — 애초에
`_run_stock_flow_scan`도 ETF는 스윕 대상에서 뺀다)에 대해 stock_flow를 조회해
`compute_flow_percentiles`로 넘긴다 — 새 외부 호출 없음. 종목이 value_rank
밖(top100 밖)이면 `null`, 있어도 그날 수급 데이터가 아직 없으면
`reason`이 채워진 dict를 반환(프런트가 `reason` 있으면 렌더 생략).
실 DB 검증(2026-07-30): 관리자 트리거로 오늘치 수집 후 SK하이닉스(000660,
코스피)로 curl 확인 — `{"tier": 1, "tier_count": 4, "tier_size": 14,
"sample_size": 56, "percentile": 96.4, "flow_net_value": 57591}` (동일 시총
tier 14종목 중 오늘 수급이 최상위권). 코스닥 종목(036930 주성엔지니어링)도
`percentile: 85.4` 정상 산출, 유니버스 밖 종목(466930)은 `null` 확인. 프런트는
`StockDetailModal.jsx`에 `FlowPercentileNote` 추가 — "동일 시총 tier(1/4,
14종목) 내 오늘 수급 순위 96.4%ile · 100에 가까울수록 비슷한 시총 종목들
대비 순매수 쏠림(참고용, 매매 신호 아님)"처럼 표시, `reason` 있거나 데이터
자체가 없으면 아무것도 렌더하지 않음(turnover 배지와 동일한 "조용히 생략"
관례, 새 "표본 부족" 문구 UI 패턴을 억지로 추가하지 않음). 사이드이펙트:
검증용으로 관리자 API를 수동 트리거해 오늘치 value_rank를 미리 적재했더니
`test_stocks_router.py`의 기존 테스트 하나가 실제 프로덕션 데이터와 PK
(date, market, rank=1)가 충돌해 실패 — 수집기가 실제로 쓰는 범위(rank
1~100) 밖인 rank=101로 테스트 픽스처를 바꿔 근본 수정(공유 dev DB에 실
데이터가 계속 쌓이는 환경에서 이 클래스의 테스트가 원래 취약했다는 점을
실측으로 발견). pytest 639 passed(§5.39 등 병행 작업 포함, 이 작업만의
증분은 8개 신규), `npx vite build` 클린.

### Phase 5.39 — KRX 공식 경보 등급 확장 (2026-07-30, §5.37 B-3)

투자주의/투자경고/투자위험 종목 지정, 단기과열 완화장치(단일가매매 전환)
— 서킷브레이커/사이드카와 마찬가지로 KRX가 실제로 운영하는 공식 제도다.
지금 위험 배너(§5.36)는 이 등급들을 전혀 안 본다. **다만 이 프로젝트엔
아직 이 데이터의 실제 소스(키움 TR 또는 data.krx.co.kr)를 확인한 적이
없다** — §5.32(공매도)·§5.30(미결제약정)과 동일한 원칙대로, 구현 전에
반드시 실호출로 소스를 먼저 확정한다. 못 찾으면 §5.30처럼 정직하게
dead-end로 문서화하고 억지 구현하지 않는다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.39-1 ✅ | 소스 조사 | 키움 API(관리종목/투자유의·경고·위험 종목, 단기과열 지정 관련 TR 탐색) + data.krx.co.kr 무인증 서브포털(§5.32와 같은 방식) 실호출로 확인 | 실호출로 URL/파라미터/응답 스키마 확정 또는 정직한 dead-end 문서화 — **완료(2026-07-30)**. 키움: GitHub `younghwan91/kiwoom-rest-api` 전체 재클론(§5.30/§5.32와 동일 방법)해 `domestic/` 16개 파일 전부를 "관리종목/투자유의/경고/위험/단기과열/정리매매"로 grep — 매칭 0건, 가장 근접한 `ka10054`(변동성완화장치, VI)도 완전히 다른 제도. 이미 호출 중인 `ka10001` 실호출 응답(46필드 전수 확인)에도 상태 플래그 없음 — **키움 쪽 소스 없음 확정**. data.krx.co.kr: 메뉴 트리에 "단기과열종목 현황"(MDC02021001)이 있지만 실호출하면 바로 로그인 페이지로 리다이렉트(§7 기존 로그인 장벽과 동일) — §5.32 같은 무인증 서브포털은 이 메뉴엔 없음. 대신 **KRX 공시채널 KIND(kind.krx.co.kr)에서 투자주의/경고/위험 3단계 전용 무인증 화면을 새로 발견**: `POST kind.krx.co.kr/investwarn/investattentwarnrisky.do`(로그인/쿠키 불필요 콜드 POST, jQuery `ajaxSubmit`이 같은 URL에 요청하는 것을 실측). tier별 응답 스키마가 다름(경고/위험=번호·종목명·공시일·지정일·해제일, 해제일 "-"=현재 지정 중; 주의=번호·종목명·유형·공시일·지정일로 해제일 컬럼 자체가 없음 — "그날 하루"짜리 통보라 해제 개념이 없기 때문). 2026-07-30 실측: 투자경고 활성 17종목(비비안·모나미·원풍물산 등), 투자위험 활성 0종목. 단기과열은 KIND에 전용 조회 화면이 없어 일반 공시 전문검색(`POST kind.krx.co.kr/disclosure/details.do`, `reportNm=단기과열` 텍스트 검색)으로만 real 데이터를 찾음(계양전기우·SK증권우 등 우선주 위주 "지정연장" 공시가 실제로 나옴) — 상세 근거는 `backend/app/clients/kind_investor_warning.py` 모듈 docstring 참고 |
| 5.39-2 ✅ | 수집/조회 구현 (투자주의/경고/위험만 — 단기과열은 보류, 아래 설명) | 등급 조회 로직 + 종목 단위 배지(시장 배너가 아닌 별도 위치, 아래 설명) | **완료(2026-07-30)**. `models.InvestorWarningEvent`(PK: tier/raw_name/designated_date) + 마이그레이션 `cfce0c8583f9`, `clients/kind_investor_warning.py`(tier별 정규식 파싱, HTML 엔티티 unescape 포함), `collectors/investor_warning.py`(경고·위험 90일/주의 10일 lookback, `stocks.name` 정확 일치로 code 매핑, REGISTRY 등록), `quant/investor_warning_status.py`(순수 판정 함수 — risk>warning>caution 우선순위, caution은 "전역 최신 caution 데이터 날짜와 지정일이 같을 때만 활성"이라는 별도 규칙, 단위테스트 8개). `routers/stocks.py::stock_series`에 `investor_warning` 필드 추가(하루 1회 배치라 온디맨드 캐시 불필요, DB 조회만). 실데이터 확인: `GET /api/stocks/002070/series`(비비안) → `{"active_tier":"warning","label":"투자경고종목","designated_date":"20260720"}`, 정상 종목(005930)은 `active_tier: null`. **설계 판단(문서화)**: `risk_alert.py`의 `classify_market_risk`는 지수 3개(코스피/코스닥/선물) 단위 시장 전체 배너라 종목 단위 지정을 끼워 넣을 자리가 없어 확장하지 않았다 — 대신 별도 순수 모듈(`quant/investor_warning_status.py`)로 분리하고 소비처도 종목 상세로 잡았다(근거는 그 모듈 docstring 상단 절 참고). **단기과열은 이번 스코프에서 구현 보류** — 5.39-1에서 찾은 소스가 KIND의 구조화된 지정현황 표(투자주의/경고/위험처럼 종목명/지정일/해제일 고정 컬럼)가 아니라 공시 제목 전문검색(`reportNm=단기과열`)이라, "지정/지정연장/지정해제"를 자유 텍스트 제목에서 정규식으로 추론하고 괄호 안 우선주 종목명("계양전기우")까지 파싱해야 하는 등 다른 모든 소스보다 스키마 안정성이 훨씬 낮다(제목 문구가 KRX 재량으로 바뀌면 조용히 깨질 위험) — §5 "억지 구현 금지" 원칙에 따라 이번엔 투자주의/경고/위험만 구현하고 단기과열은 소스만 문서화해 둔다(클라이언트 모듈 docstring 참고, 향후 필요해지면 재검토) |
| 5.39-3 | (보류 — 단기과열 소스가 위 이유로 구현되지 않음) | 위험 배너에 새 등급 alert kind 추가 | 원래 지시는 "위험 배너에 alert kind 추가"였으나, 5.39-2에서 투자주의/경고/위험 3단계는 시장 배너가 아니라 **종목 상세 배지**(`StockDetailModal.jsx`, `Badge kind="investor-caution/warning/risk"`, §5.36 위험 배너와 동일한 info/warn/danger 색 언어 재사용)로 반영했다 — 서킷브레이커/사이드카/거래량급증/수급기울기는 전부 "시장 전체" 조건이라 상단 배너가 맞지만, 이건 "이 종목이 지금 지정 상태인가"라는 종목 단위 사실이라 배너에 넣으면 "지금 보고 있는 시장과 무관한 개별 종목 목록"이 배너에 섞이는 부자연스러운 결과가 된다는 판단(5.39-2 항목의 "설계 판단" 참고). vite build 클린 확인 완료, 실데이터(비비안 종목상세에서 "투자경고종목" 배지 노출) 확인 완료 |

### Phase 5.40 — 스켈핑 스크리너 적중률 검증 (2026-07-30, §5.37 B-4)

`scalp_pick`(§5.7)이 이미 진입 시점 스코어/순위와 이후 5/15/30/60분·EOD
change_rate를 기록 중이다(2026-07-30 기준 실 DB 328건, EOD까지 채워진 건
221건, 2026-07-21부터 누적). 이 데이터를 집계해 "이 스크리너가 실제로
맞았는지"를 승률/평균수익률로 노출한다 — 새 예측이 아니라 기존 스코어링의
**사후 검증 투명성**을 높이는 작업.

**정직하게 명시할 것**: 표본이 아직 9거래일뿐이고 이 기간이 극심한 하락장
(§5.36 서킷브레이커 발동 수준의 이례적 기간)이라 평상시를 대표한다고 볼
수 없다 — 표본 수와 기간을 항상 함께 노출하고, "검증됨"이 아니라 "지금까지
관찰된 결과"로만 표현한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.40-1 | 집계 함수 | 신규 `quant/scalp_hitrate.py` — scalp_pick에서 호라이즌별 승률(양수 비율)·평균 change_rate·표본수 집계(순수 함수 또는 session 기반, 구현 시 판단) | 단위테스트 + 실 DB 값으로 검증 |
| 5.40-2 | API 반영 | 신규 엔드포인트(예: `GET /api/markets/scalp-candidates/hitrate`) | curl로 실데이터 확인 |
| 5.40-3 | 프런트 반영 | 스켈핑 후보 카드 근처에 표본수·기간 명시한 통계 노출 | vite build 클린 + 코드리뷰 |

### Phase 5.41 — 선물(K200) 외국인/기관 순매매 가격대별 프로파일 (2026-07-30 사용자 요청)

사용자: "외인 양손 · 현선물 > 다음만기는 그냥 날짜만 보여주는데.. 외인, 기관의
포지션을 알려줄 수 있어? 즉 제일 많이 거래된 부분 말야.. 상방 하방 포지션
모두 알려줘야 할 것 같은데?" — 이어서 "혹시 이런거 매매기법이 있다면 그것도
적용해 보는건 어때?"

**설계 전 확인**:
- 미결제약정(open interest) 데이터는 §5.30에서 이미 키움·네이버 양쪽 dead-end
  확정 — 지금도 유효, 재조사 불필요.
- "가격대별 투자자 유형 태깅 매매"라는 공개 데이터 자체가 전 세계 어디에도
  없다(주문 단계 투자자 분류는 거래소/증권사 내부 정보) — 웹 검색으로도
  이걸 정확히 하는 "매매기법"은 확인 안 됨(TradingView의 "Institutional
  Volume Flow"류도 실제 투자자 태깅이 아니라 거래량 패턴으로 추정하는
  방식). **사용자가 말한 "매매기법"은 존재하지 않는다 — 자체 구성한
  근사치임을 명시하고 간다.**
- 대신 이미 가진 두 데이터로 근사 가능: K200 선물 일봉(고가/저가,
  `index_ohlcv` market='k200_futures') + 하루 단위 외국인/기관계 선물
  순매매 금액(`market_flow` market='k200_futures' source='naver',
  `collectors/futures_flow.py`가 이미 수집 중, 새 외부 호출 불필요).

**설계**: §5.34(`quant/volume_profile.py`)와 완전히 같은 binning 기법을
재사용하되, 각 봉의 "거래량"(항상 양수) 대신 그날의 **부호 있는** 외국인
(또는 기관계) 순매매 금액을 그 봉의 저가~고가 구간에 분배해 누적한다.
양수 쪽 최댓값 구간("상방"=순매수 집중대)과 음수 쪽 최댓값 구간("하방"=
순매도 집중대)을 각각 추출 — 방향이 있는 지표라 §5.34의 중립색 원칙과
달리 이번엔 한국 등락 관행(상승=빨강/매수 계열, 하락=파랑/매도 계열,
memory `chart-color-korean-convention` 참고)을 그대로 적용하되, 문구는
철저히 관찰형("이 구간에서 과거 순매수가 몰렸었다")으로 — "사라/팔아라"로
읽히면 안 된다.

**정직하게 명시할 것**: 이건 하루 단위로 뭉뚱그린 근사치다 — 그날 실제로
어느 가격에서 체결됐는지(틱 단위)는 모른다. 미결제약정 기반 "포지션"이
아니라 "순매매 흐름이 가격대별로 어디 몰렸는지"의 근사이므로 이 차이를
UI 문구에 명시한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.41-1 ✅ | 부호 있는 프로파일 계산 함수 | 신규 `quant/futures_flow_profile.py` — `quant/volume_profile.py`의 binning 로직을 부호 있는 값에 맞게 재사용/변형, 양/음 각각 극값(레벨) 추출 | 단위테스트 13개(합성 데이터로 상방/하방 구간 분리 검증) — **완료(2026-07-30)** |
| 5.41-2 ✅ | API 반영 | `GET /api/markets/futures/series`에 `include_flow_profile` 옵트인 필드로 외국인/기관계 각각의 프로파일 추가(코스피/코스닥은 스코프 밖이라 무시) — 새 외부 호출 없음(이미 있는 index_ohlcv+market_flow 조인) | curl로 실데이터 확인 — **완료(2026-07-30)**. 외국인 buy_levels 889.0/790.8, sell_levels 758.1/823.6/1134.3/954.4, 기관계는 반대 방향(823.6 매수 vs 외국인 매도 등) — 실측 가격범위(538.2~1535.0) 안에 전부 위치 확인. kospi/kosdaq은 `include_flow_profile=true`여도 필드 자체 미노출 확인 |
| 5.41-3 ✅ | 프런트 반영 | `CandleChart.jsx`에 방향성 있는 레벨 오버레이 추가(§5.34 `levels` prop과는 별개 색상 로직 — 매수구간 빨강계열/매도구간 파랑계열), 관찰형 문구+근사치 명시, 선물 캔들 모달에 적용 | 코드리뷰 + vite build 클린 확인 — **완료(2026-07-30)**. 외국인/기관계 토글(동시 렌더 시 선 최대 16개라 하나씩), 선물 캔들은 §5.34 중립 levels 대신 §5.41 방향성 flowLevels만 사용. pytest 661→674(13개 신규) |

**요약**: 미결제약정은 여전히 소스가 없어(§5.30) 진짜 "포지션"은 못 만든다 — 대신 이미 수집 중인 K200 선물 일봉 + 일별 외국인/기관 순매매 금액을 §5.34와 같은 binning으로 부호 있게 결합해 "순매수/순매도가 가격대별로 어디 몰렸는지"의 근사치를 만들었다. 실데이터에서 외국인과 기관계가 서로 반대 방향의 가격대에서 집중된 패턴이 나타나 최소한의 현실성은 확인했지만, 이 프로파일 자체의 예측력은 검증된 적 없다 — 관찰 참고선일 뿐이다.

### Phase 5.42 — 만기 수렴 패턴 분석 (2026-07-30 사용자 요청)

사용자: "외인 양손 · 현선물 > 다음만기 이부분에 뭔가 디테일 정보로 따로
분석해서 그래프를 그려주는건 어때?" — 지금 "다음 만기" 타일은 날짜+D-day+
네 마녀의 날 배지가 전부다(`derivatives.py`, `DashboardPage.jsx` 3370행
근처).

**설계 전 확인**: `index_ohlcv`에 K200 선물(`k200_futures`)·현물지수
(`kospi200`) 둘 다 **2023-07부터 3년치**(각 735~737행) 이미 쌓여 있다 —
약 36회의 과거 만기 사이클을 커버할 만큼 충분하다. 새 데이터 수집 없이
이걸로 "만기가 다가올수록 베이시스가 역사적으로 어떻게 움직였는지"를
분석할 수 있다.

**설계**: `routers/basis.py`가 이미 계산하는 베이시스(선물종가-현물종가)를
과거 각 만기일 기준 "만기까지 남은 거래일수"(D-day, 달력일이 아니라
거래일 기준 — 공휴일/주말 때문에 사이클마다 어긋나지 않게)로 정렬해,
동일 D-day끼리 모아 평균/중앙값을 계산한다. 예: "D-10부터 D-0까지 각
시점의 베이시스 평균이 과거 N회 사이클에서 어땠는지"를 한 그래프로.

**정직하게 명시할 것**: 이건 과거 관찰 통계이지 "이번에도 이렇게 수렴할
것"이라는 예측이 아니다 — §5.40(스켈핑 적중률)과 동일한 원칙, 표본
수(사이클 개수)를 항상 그래프에 함께 노출한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.42-1 ✅ | 과거 만기일 나열 함수 | `derivatives.py`에 `expiries_between(start, end)` 추가 | 단위테스트 4개 — **완료(2026-07-30)** |
| 5.42-2 ✅ | D-day 정렬 집계 함수 | 신규 `quant/expiry_pattern.py` — 순수 함수(`aggregate_expiry_pattern`) + 얇은 세션 래퍼(`compute_expiry_pattern`, scalp_hitrate.py와 동일한 분리 이유) | 단위테스트 7개 + 실 DB 값 검증 — **완료(2026-07-30)**. cycle_count=35(2023-08-10~2026-07-09), D-0 평균 베이시스 0.35/중앙값 0.09로 D-14~D-1 구간(대체로 1.0~1.7 평균) 대비 뚜렷하게 작음 — 만기 수렴 현상과 방향은 일치하나 중간 구간은 단조롭지 않고 노이즈가 있음(있는 그대로 보고, 과장 안 함) |
| 5.42-3 ✅ | API 반영 | `GET /api/markets/basis/expiry-pattern` 추가, 캐시 없음(값싼 인덱스 DB 읽기 + 클릭 시에만 호출) | curl로 실데이터 확인 — **완료(2026-07-30)** |
| 5.42-4 ✅ | 프런트 반영 | "다음 만기" 타일 클릭 시 `ExpiryPatternModal`로 D-day별 베이시스 평균/중앙값 그래프(`ExpiryPatternChart.jsx`, MacroChart 컨벤션 재사용) 표시, 표본수·기간 항상 노출 | vite build 클린 확인 — **완료(2026-07-30)**. pytest 674→685(11개 신규). STATIC_DATA 정적 배포에서는 타일 클릭 시 기존 foreignPosition 모달로 폴백 — 브라우저 자동화 도구가 이번 세션엔 없어 실제 클릭 스크린샷 검증은 못 함(코드리뷰+curl+빌드로 대체, 정직하게 명시) |
| 5.42-5 ✅ | 베이시스 %(지수 대비 비율) 추가 | 사용자 지적(2026-07-30): "포인트를 지수로 환산하면 어떻게 되지?" — 3년 구간 동안 지수 수준 자체가 크게 바뀌어 절대 pt만으로는 사이클 간 비교가 왜곡될 수 있음. `quant/expiry_pattern.py`에 `basis_pct = (선물종가-현물종가)/현물종가*100`을 각 사이클 D-day별로 함께 계산해 `mean_basis_pct`/`median_basis_pct`로 point에 추가(기존 pt 필드는 유지, 추가 필드) | 단위테스트 + 실 DB 값 검증 — **완료(2026-07-30)**. pytest 685→686(1개 신규, 손으로 검산 가능한 spot=200 고정 케이스로 나눗셈 로직 자체를 검증). D-day 워크 루프는 (basis, basis_pct) 튜플로 한 번만 돌게 리팩터(병렬 dict 대신 — 두 값이 항상 같은 (사이클,k) 쌍에서 나고 죽으므로 튜플이 그 불변식을 구조적으로 보장). 반올림은 기존 `routers/basis.py`의 `basis_pct` 필드 관례를 따라 `round(x, 4)`. 실 API 확인: D-0 mean_basis=0.35pt/mean_basis_pct=0.0662%, D-14 mean_basis=1.22pt/mean_basis_pct=0.2071% — 최근 K200 지수가 700대까지 오른 반면 수집 초기(2023)엔 300대였던 걸 감안하면 pt 대비 % 쪽이 훨씬 작아 보이는 게 정상(사이클 간 지수 수준 차이가 pt에 그대로 실리던 문제가 %로 정규화됨). 프런트 `ExpiryPatternChart.jsx`에 pt/% 토글 추가(§5.41 외국인/기관계 토글과 동일 toggle-row/toggle-chip 패턴, `ExpiryPatternModal` 기본값은 '%' — 이 기능 자체가 나온 이유가 pt 비교 왜곡 문제라 처음 여는 화면이 그걸 이미 해결한 뷰를 보여주는 게 자연스러움). vite build 클린. 브라우저 자동화 도구가 이번 세션에도 없어(§5.42-4와 동일 상황) 실제 토글 클릭 스크린샷 검증은 못 함 — 코드리뷰+curl+빌드로 대체 |

### Phase 5.43 — 매수세/매도세 게이지 flow 요소 라이브화 + 선물 요소 추가 (2026-07-30 사용자 지적)

사용자: "여기를 보니 단순히 코스피, 코스닥을 개인외인 이렇게 이야기 하는데
선물, 현물이 없어.. 반쪽 정보였어" — 앞서 지적한 "수급이 전일 날짜로
나온다"는 문제(§4.6/§5.5-4가 breadth만 라이브화하고 flow/etf는 미룸)를
조사하는 과정에서 함께 드러남: 지금 flow 요소(`app/sentiment.py::
flow_score`, `routers/flow_rank.py::_load_flow_component`)는 코스피/코스닥
현물의 "거래대금 상위 랭킹"(`FlowRank`, 하루 1회 배치) 종목들 매수/매도
합만 볼 뿐 선물은 전혀 반영 안 됨.

**설계 전 확인**: breadth가 이미 §5.5-4에서 "라이브 우선, 실패시 EOD
폴백" 패턴으로 업그레이드됐고, 그 패턴에 그대로 재사용 가능한 라이브
소스가 flow/선물 둘 다 이미 존재한다 — `routers/markets.py::
_warm_flow_live`(코스피/코스닥 전체 외국인/기관계 순매수, 장중 키움
실시간+장마감 DB 폴백, §5.36 flow_slope 등에서 이미 검증돼 재사용 중)와
`_warm_futures_flow_live`(K200 선물 동일 구조, 네이버 소스, §4.7). ETF는
라이브 소스가 확인되지 않음(순유입/AUM은 펀드 보고 특성상 일단위로
추정) — 이번 스코프에서는 EOD 유지, 4개 중 1개만 그렇다는 걸 명시.

**설계**: `flow_score`/신규 `futures_score` 둘 다 breadth_score와 같은
"순방향/전체활동" 비율 산식을 쓴다 — 각 시장의 `_warm_flow_live`/
`_warm_futures_flow_live` 응답의 investors(개인/외국인/기관계 net_value)로
`(외국인+기관계) / (|개인|+|외국인|+|기관계|) * 100`을 계산(자연스럽게
[-100,100] 근방에 들어옴, breadth_score와 동일한 구조라 일관성 있음).
flow는 코스피+코스닥 두 시장의 investors를 합산한 뒤 계산. 기존
"거래대금 상위 랭킹 근사치"(FlowRank 기반)보다 시장 전체를 보는 이 방식이
더 정확해지는 방향이라 §4.6이 이미 밝힌 한계("상위 랭킹 기반 근사치")도
해소됨.

**가중치**: breadth/flow(현물)/futures(선물)/etf 4개로 재분배 필요 —
기존 0.4/0.35/0.25(3개)와 마찬가지로 **검증된 값이 아니라 첫 배정**임을
명시하고 구현 시 합리적으로 재배분(screener.py WEIGHTS 주석과 동일한
정직성 원칙).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.43-1 ✅ | flow/futures 라이브 점수 함수 | `app/sentiment.py`에 `flow_live_score(individual, foreign, institution)` 추가 — breadth_score와 동일한 "순방향/전체활동" 비율, flow(현물)·futures 공용 | 단위테스트 5개(경계값·부호혼합·zero-denominator) — **완료(2026-07-30)** |
| 5.43-2 ✅ | API 반영 | `routers/flow_rank.py::market_sentiment`에 `_load_flow_component_live`/`_load_futures_component_live` 추가(각각 `_warm_flow_live`/`_warm_futures_flow_live` 재사용), breadth와 동일한 라이브 우선 게이트 + futures 전용 EOD 폴백(`market_flow` k200_futures 확정치, 야간/주말에도 4요소 유지) 신규 추가, 4요소 가중치 재정규화(breadth 0.35/flow 0.20/futures 0.20/etf 0.25, 첫 배정 명시) | curl로 장중 실데이터 확인 — **완료(2026-07-30)**. 13:26 KST 실측: breadth/flow/futures 전부 `source:"live"`+오늘 날짜, etf만 `source:"eod"`+7/28. 산식 손검산 일치(futures: (-188900+185400)/403200*100=-0.87≈-0.9, flow: (9331+9330)/37448*100=49.84≈49.8). pytest 686→692(6개 신규) |
| 5.43-3 ✅ | 프런트 반영 | `SentimentGauge.jsx`에 4번째 요소(선물) 표시, "장중"(라이브)/"EOD"(폴백 중)/"EOD 전용"(etf, 라이브 자체 없음) 3단계 배지로 구분 | 코드리뷰 + vite build 클린 확인 — **완료(2026-07-30)**. 브라우저 자동화 도구가 이번 세션에도 없어 실제 렌더 스크린샷은 못 함(§5.42-4/-5와 동일 상황) — 코드리뷰+curl+빌드로 대체 |

### Phase 5.44 — flow 요소 코스피/코스닥 분리 + 과거 대비 높낮이 (2026-07-30 사용자 요청)

사용자: "현물, 즉 코스피 기준으로 지금 더 높은지 낮은지는 알 수 있을가?" —
확인 질문으로 범위 확정: (1) 코스피만 따로 분리해서 보여줄 것, (2) 과거
대비 높낮이(기준선) 컨텍스트도 추가할 것. 둘 다 필요.

**스코프**: 종합 게이지 -100~100 산식(4요소 가중평균) 자체는 건드리지
않는다 — `flow` 요소는 여전히 코스피+코스�닥 합산으로 종합 점수에 들어가되,
**응답에 코스피/코스닥 개별 점수 + 각자의 과거 대비 컨텍스트를 추가 노출**한다
(프런트 상세 표시용, 종합 산식 변경 아님).

**설계**:
1. `_load_flow_component_live`가 이미 코스피/코스닥 investors를 각각 갖고
   있으니(현재는 합산만 함) 시장별로도 `flow_live_score`를 따로 계산해
   `by_market: {"kospi": {...}, "kosdaq": {...}}`로 추가.
2. "과거 대비 높낮이"는 그 시장의 최근 N거래일(§5.19/§5.33과 동일한
   "자기 자신의 과거 baseline, 오늘 제외" 패턴) `market_flow` 확정치로
   매일의 flow_live_score를 다시 계산해 분포를 만들고, 오늘 라이브 점수가
   그 분포에서 몇 번째(percentile)인지 계산. 표본 부족(예: N일 미만 데이터)이면
   정직하게 실패(reason).
3. 관찰 지표일 뿐 매매 신호 아님 — "높다/낮다"는 사실 서술, "오를 것"이라는
   예측 아님(§5 house rule 그대로).

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.44-1 ✅ | 시장별 분리 | `routers/flow_rank.py::_load_flow_component_live`에 `_flow_market_detail` 헬퍼 추가 — 코스피/코스닥 investors 각각으로 `flow_live_score` 개별 계산(합산 계산은 그대로 유지, 종합 게이지 산식 불변) | 단위테스트 + curl 실데이터 — **완료(2026-07-30)** |
| 5.44-2 ✅ | 과거 대비 baseline 함수 | `app/quant/flow_baseline.py` 신규 — 순수 함수 `aggregate_flow_baseline`(percentile 산식, quant/flow_percentile.py와 동일한 동점 평균 공식) + 세션 래퍼 `compute_flow_market_baseline`(`market_flow` 확정치, "오늘(as_of) 미만" 제외, 최근 20거래일, `MIN_BASELINE_DAYS=10` 미만이면 reason) | 단위테스트 11개(순수 4 + aggregate 4 + 세션 3, 실 dev Postgres) + 실 DB 값 수기 검산 일치 — **완료(2026-07-30)** |
| 5.44-3 ✅ | API+프런트 반영 | `/api/markets/sentiment` 응답에 `components.flow.by_market.{kospi,kosdaq}.{score,individual,foreign,institution,baseline}` 추가(라이브일 때만, EOD 폴백이면 키 자체 없음). `SentimentGauge.jsx`에 `FlowByMarket`/`FlowMarketRow` 추가 — 코스피/코스닥 개별 점수 + "최근 N거래일 대비 X%ile" 표시(관찰 지표, 매매 신호 아님 문구 고정) | curl 확인 + vite build 클린 — **완료(2026-07-30)**. 13:51 KST 실측: 코스피 +49.7(최근 20거래일 대비 80.0%ile, 평균 -3.1), 코스닥 +20.2(60.0%ile, 평균 -9.6) — psql로 코스피 20일 원자료 직접 재계산해 mean/percentile 정확히 일치 확인. 브라우저 자동화 도구 이번 세션도 없음(§5.42-4/5.43-3과 동일) — 코드리뷰+curl+빌드로 대체. pytest 692→703(11개 신규) |

### Phase 5.45 — "투자자별 수급 요약"에 선물 추가 + 현물/선물 명확화 (2026-07-30 사용자 지적)

사용자: "투자자별 수급 요약 > 3개 항목을 누르면 차트가 보이는데... 개인,
외인, 기관이 코스닥, 코스피만 보는데.. 현물인지 선물인지 모르자나.." →
"현물 선물 모두 나와야 해". 대시보드 "투자자별 수급 요약" 섹션(개인/외인/
기관계 3개 KPI 타일, 클릭 시 `FlowSummaryModal`)이 지금 코스피+코스닥
(현물)만 보여주고 어디에도 "현물"이라는 명시가 없어 혼동을 줌.

**설계 전 확인(중요 발견)**: `FlowSummaryModal`의 기존 안내 문구가
"코스피+코스닥 합계 (선물 제외 — 투자자별 수급 미수집)"인데, **이 문구가
이제 틀렸다** — §4.5-2/§4.7에서 K200 선물 투자자별(개인/외국인/기관계)
순매수를 이미 수집하기 시작했고(`collectors/futures_flow.py` →
`market_flow` market='k200_futures'), `routers/markets.py::FLOW_MARKETS`에
이미 `"futures"`가 포함돼 있어 `GET /api/markets/futures/series`의
`flows`가 이미 선물 투자자별 EOD 데이터를 반환한다 — **3M(EOD) 탭은 새
수집 없이 바로 가능**. 다만 1D(장중 누적) 쪽은 `intraday_sample`에
`futures_외국인` 하나만 있고(§5.13/§4.7) `futures_개인`/`futures_기관계`는
수집한 적이 없다 — 이 부분은 정직하게 스코프 한계로 남긴다(억지로 만들지
않음, 필요해지면 별도 조사·구현).

**설계**:
1. `FlowSummaryModal`의 `marketFilter`(코스피/코스닥/합계)에 "선물" 옵션
   추가 — 3M 탭은 `fetchMarketSeries('futures', days).flows` 그대로 사용.
   1D 탭은 선물 선택 시 외국인만 지원됨을 명시(개인/기관계는 표시 안 함,
   또는 안내 문구로 한계 명시).
2. 오래된 "선물 제외 — 투자자별 수급 미수집" 문구를 사실에 맞게 수정.
3. 대시보드 컴팩트 타일("투자자별 수급 요약") 섹션 제목/타일에 "(현물)"
   명시해 이 3개 타일이 현물(코스피+코스닥) 기준임을 클릭 전에도 알 수
   있게 함 — 선물 값은 모달 안에서 필터로 확인.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.45-1 ✅ | 모달 필터 확장 | `FlowSummaryModal`에 "선물" marketFilter 옵션 추가(3M은 `fetchMarketSeries('futures', days)` 그대로 재사용해 전체 3투자자 지원, 1D는 `foreign-position/intraday-accumulated`의 futures 필드를 재사용해 외국인만) | 코드리뷰 + vite build 클린 + 실데이터 확인 — **완료(2026-07-30)**. curl로 K200 선물 개인/외국인/기관계 최근 9거래일 실데이터 확인(2026-07-29: 외국인 +17,126억, 기관계 -15,297억, 개인 -1,390억) |
| 5.45-2 ✅ | 문구 정정 | "선물 제외 — 투자자별 수급 미수집"(더는 사실이 아니었음) 제거, 1D+선물 선택 시에만 "1D는 외국인만 제공" 조건부 문구로 교체 | 코드리뷰 — **완료(2026-07-30)** |
| 5.45-3 ✅ | 컴팩트 타일 명확화 | "투자자별 수급 요약" → "투자자별 수급 요약 (현물)"로 섹션 제목 수정 | vite build 클린 — **완료(2026-07-30)**. 백엔드 변경 없음(FLOW_MARKETS에 이미 futures 포함돼 있던 걸 프런트가 안 쓰고 있었을 뿐). 브라우저 자동화 도구 이번 세션도 없어 코드리뷰+curl+빌드로 대체 |

### Phase 5.46 — 변동성 스트레스 점검에서 발견된 실버그 2건 수정 (2026-07-31)

사용자: "요즘 변동성이 장난 아니다.. 우리의 로직들이 제대로 작동하는지도
점검하기 좋은 자료가 될 수도 있어.. 지금 정보들 보면서 검토 해봐" — 서브에이전트
2개로 위험/경보 계열·스크리닝/랭킹 계열을 실데이터로 점검한 결과, 실제로
고칠 가치가 있는 버그 2건을 발견했다(나머지는 정상 작동 확인 또는 버그가
아닌 실제 시장 관찰로 판정).

**버그 1 — 키움 토큰 8005(무효) 자동 재발급 없음**: 실시간 라이브 기능
다수(`stock-flow-scan`, `attention`, `scalp-tracker`, `scalp-candidates`)가
`[3] 인증에 실패했습니다[8005:Token이 유효하지 않습니다]`로 계속 실패
중인데, `clients/kiwoom.py::call_tr`의 재시도 로직이 `return_code==5`
(rate limit)만 재시도하고 `return_code==3`(인증 실패)는 재시도 없이 바로
예외를 던진다 — 게다가 클라이언트는 로컬에서 계산한 `expires_at`만 믿고
서버가 실제로 그 토큰을 무효화했는지는 확인할 방법이 없어, 한 번 무효화되면
로컬 만료 시각(최대 24시간 뒤)까지 죽은 토큰을 계속 재사용한다. `backend`
(코드 수정마다 재시작)와 `worker`(상시 구동)가 각각 독립적으로 토큰을
발급/캐시할 수 있는 구조라 한쪽이 새로 발급하면 다른 쪽의 캐시가 (로컬
계산상으론 멀쩡해 보여도) 서버 쪽에서 무효화됐을 가능성이 유력하다.

**버그 2 — 정정(최초 진단보다 정확한 원인 파악됨)**: 처음엔 "flow_rank
수집기가 실패를 성공으로 거짓 기록한다"고 봤으나, 코드를 다시 읽어보니
**수집기 자체는 이미 정직하게 동작 중**이다(`collectors/flow_rank.py::
collect_flow_rank`) — 소스(네이버, 날짜 쿼리 불가·"최근 2거래일 고정"
응답만 줌)가 반환한 날짜가 target_date와 다르면 `message`에
"실제 적재된 날짜: ... (요청한 target_date=...는 무시됨)"라고 이미 정확히
남기고 있다(`collect_log` 직접 확인: 07-30 실행분 message에 실제 적재
날짜가 07-28/07-29로 찍혀 있음 — 07-30 저녁 18시 배치 시점엔 네이버가
아직 그날 최종 랭킹을 안 올렸을 가능성). **진짜 문제는 두 가지**: (a) 이
정보가 `message` 텍스트에만 있고 `status`는 그대로 `'ok'`라 아무도(이번
점검 포함) 걸러내지 못했다, (b) 더 근본적으로 **이 소스 특성상 18:00
정기 배치 시점엔 그날 데이터가 아직 없을 수 있다는 걸 알면서도 재시도
메커니즘이 없다** — §5.22(미국장 조기 수집)가 이미 "정기 배치 시점에
소스가 아직 준비 안 됐을 수 있다"는 똑같은 클래스의 문제를 "같은 잡을
다른 시각에 한 번 더 실행"으로 풀었던 선례가 있다 — flow_rank도 그 패턴을
그대로 적용한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.46-1 | 키움 토큰 8005 자동 재발급 | `clients/kiwoom.py::call_tr`에 `return_code==3`(인증 실패) 감지 시 로컬 캐시(메모리+파일) 모두 무시하고 강제 재발급 후 1회 재시도하는 로직 추가(무한루프 방지 — 기존 `max_retries` 상한 그대로 적용) | ✅ 단위테스트(모킹으로 8005 응답 → 재발급 → 성공 시나리오, `return_code==3`이 무관한 오류에도 재사용되는 범용 코드임을 확인해 메시지 키워드(8005/인증+실패)로 오탐 방지) — 실운영 로그에서도 8005 반복 발생 후 강제 재발급으로 정상화 확인 |
| 5.46-2 | flow_rank 저녁 재수집 크론 | §5.22와 동일한 패턴으로 `collectors/scheduler.py`에 18:00 정기 배치와 별개로 flow_rank만 다시 도는 저녁 늦은 시각(19:30 KST) 크론 추가 — 소스가 idempotent(재실행 안전)이므로 새 로직 없이 같은 collect_fn 재사용 | ✅ 수동 트리거 후 collect_log의 flow_rank message가 날짜 불일치 없이 최신 거래일을 반영함을 확인 |

### Phase 5.47 — 만기 수렴 패턴 그래프 해석 가이드 추가 (2026-07-31 사용자 지적)

사용자: "지수가 8000~7500 사이 뭐 이런식으로 예측을 못하나?"라는 질문에, §5.41
매수/매도 밀집 구간(절대 가격, 캔들차트 축)과 §5.42 베이시스 D-day 패턴(만기까지
남은 거래일 축)은 축 자체가 달라 겹쳐 그릴 수 없고, 둘을 합쳐 지수 도달 범위를
예측하는 건 검증 없는 예측 주장이라 house rule에 어긋난다고 설명하고 만들지
않기로 합의. 이어서 사용자가 "만기 수렴 패턴 그래프가 뭘 의미하는지, 간격
차이가 뭘 말하는지, 추세가 좋은지 나쁜지 모르겠다 — 있어도 도움이 안 된다"고
지적 — 그래프 자체를 새로 만들지 않고, 기존 §5.42 그래프에 해석 가이드 패널을
추가했다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.47-1 | 만기 수렴 패턴 해석 가이드 패널 | `DashboardPage.jsx::ExpiryPatternModal`에 기본 펼침 `<details>` 패널 추가 — 베이시스 부호(콘탱고/백워데이션) 의미, D-0 수렴이 예측이 아니라 만기 정산 규칙상 당연한 구조적 결과라는 점, 평균-중앙값 간격의 의미, 추세 자체엔 좋고 나쁨이 없다는 점, pt/% 차이, 표본수(n) 신뢰도를 설명 | ✅ `npx vite build` 통과, 실 컨테이너 확인 |

### Phase 5.48 — 키움 주문 TR(kt10000~kt10003) + 계좌 조회 클라이언트 메서드 추가 (2026-07-31)

이 프로젝트 최초의 실거래(매수/매도) 기능. `KiwoomClient`에 매수(`kt10000`)/매도(`kt10001`)/정정
(`kt10002`)/취소(`kt10003`) 주문과 예수금상세(`kt00001`, 읽기전용)/미체결(`ka10075`, 읽기전용)
조회 메서드를 추가했다. 사용자가 합의한 이 기능 전체의 총 예산 5만원을 `MAX_ORDER_NOTIONAL_KRW`
하드 캡으로 `place_buy_order`/`place_sell_order` 내부에 박아 넣어, HTTP 호출 전에
notional(수량×단가)이 초과하면 무조건 `ValueError`로 막는다(우회 불가 — 테스트로 HTTP 호출
자체가 0건임을 확인). TR 스펙(요청 body 필드/URL)은 웹서치·GitHub 조사로만 확보했고 아직
실호출로 검증하지 않았다. 대시보드는 로그인이 없는 설계라 주문 관련 라우터는 의도적으로
추가하지 않았다 — 터미널에서만 호출 가능.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.48-1 | 주문/계좌 TR 클라이언트 메서드 | `clients/kiwoom.py`에 `place_buy_order`/`place_sell_order`/`cancel_order`/`get_deposit_detail`/`get_unfilled_orders` 추가, notional 하드캡을 HTTP 호출 전에 검사 | ✅ 단위테스트(하드캡 초과 시 HTTP 호출 0건 확인 포함) — kt10000~kt10003 전부 실호출 미검증 상태로 남음 |

### Phase 5.49 — 키움 주식호가(ka10004) 클라이언트 메서드 추가 (2026-08-02)

사용자: "호가 창을 알아야 가격을 매도, 매수 할 것 같은데.. 아무 생각 없이 현재가로 할 수 없잖아..
호가창에 지금 가격에 매물대를 확인해 봐야 할 것 같아." — 주문 직전 터미널에서 매도/매수 10단계
호가와 잔량(매물대)을 확인할 수 있는 `KiwoomClient.stock_quote()`를 추가했다(`ka10004`,
`/api/dostk/mrkcond` — 기존 `ka10063`/`ka10066`/`ka90013`과 같은 카테고리). 읽기 전용 조회라
`place_buy_order`류의 notional 캡은 불필요. TR 스펙 출처는 GitHub `Kiwoom-Securities/
Kiwoom-REST-API`(homepage가 openapi.kiwoom.com과 일치해 공식으로 보이는 조직) `kiwoom_docs/
시세.md` — kt10000류와 동일하게 실호출 미검증 상태.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.49-1 | 호가 조회 클라이언트 메서드 | `stock_quote(code)` 추가, `TR_RESOURCE_URL`에 `ka10004` 등록, 매도/매수 각 10단계 호가·잔량·총잔량·시간외잔량 필드 구조를 모듈 docstring에 기록 | ✅ 단위테스트(요청 shape 검증) — 실호출 미검증 |

### Phase 5.50 — 삼성전자/SK하이닉스 포지셔닝 통합 뷰 설계: 호가·ETF 괴리율·개별주식선물·SOX/나스닥선물 (2026-08-03 사용자 요청)

사용자: "매수매도를 해보려고 하는데, 실제 금액을 넣고 하기 이전에 충분히 모의 테스트를 우리
스스로 할 수 있게 만들어 보는 건 어때? 일단 매수 매도가 되는지 확인하는 건 차후로 검증하면
되고. 호가를 보고 매수 매도를 보고 어느 시점에 진입하는 게 좋을지, 하이닉스 혹은 삼성전자,
ETF 레버리지 2X, 인버스 2X를 가지고 해보는 거야. 본주 ETF 모두 봐야 할 것 같고, 필라델피아
반도체지수, 나스닥 선물 이런 걸로 지금 롱, 숏 어떤 걸 살지 고민도 하고." 이어서: "ETF 괴리율,
선물까지 다 봐야 할 거야.. 수급을 제일 영향받는 종목이 삼성전자, 하이닉스 이 두 개이니.. 이걸로
포지셔닝해보자."

**확인된 설계 원칙(사용자 확정, 2026-08-03 질의응답)**:
1. **관찰 데이터만 — 매매 신호/추천 절대 금지**: 이 도구는 §5 전체 원칙(house rule)을 그대로
   따른다. 호가·괴리율·선물가·SOX 값은 숫자 그대로 보여줄 뿐 "지금 진입"·"롱/숏 유리" 같은
   판단 문구를 생성하지 않는다 — 이 프로젝트의 다른 모든 관찰 지표(§5.15 백워데이션, §5.33
   업종 로테이션, §5.42 만기 수렴 등)와 동일한 태도. 판단은 전적으로 사용자가 한다.
2. **이번 Phase 범위 = 통합 뷰까지만**: 진입가/수량/청산가를 기록해 손익을 추적하는 "가상
   매매 장부"는 이번 설계에서 제외하고 별도 후속 Phase로 미룬다. 이번엔 "호가 + ETF 괴리율 +
   개별주식선물 + SOX/나스닥선물을 한 화면에서 보는" 통합 뷰까지만 만든다.
3. **실제 주문 API는 이 Phase에서 호출하지 않는다**: kt10000/kt10001(§5.48)은 여전히 미검증
   상태로 그대로 둔다 — 이번 작업은 순수 조회(읽기 전용) TR/데이터소스만 다룬다.
4. **모의투자 서버(mockapi.kiwoom.com)도 이번 범위 아님**: 사용자가 "우리 스스로 만들자"고
   명시했으므로 키움 공식 모의투자 신청 없이, 실전 키로 호출 가능한 시세 조회 TR만으로 통합
   뷰를 구성한다.

**대상 종목/상품(2026-08-03 조사)**: 2026-05-27 삼성전자/SK하이닉스 단일종목 레버리지·인버스
ETF/ETN 18종(ETF 16 + ETN 2, KODEX/TIGER/ACE/RISE/PLUS/KIWOOM/1Q/SOL 8개 운용사)이 이미
상장돼 있음을 확인했다. 그중 KIWOOM/1Q의 레버리지 상품과 PLUS/SOL의 인버스 상품은 현물이
아니라 **개별주식선물(주식선물)로 복제**한다 — 이 프로젝트가 지금까지 다룬 K200 지수선물과
별개로 삼성전자/SK하이닉스 개별 종목 대상 KRX 파생상품이 실제로 존재함을 이번 조사로
확인했다(실제 시세 조회 방법은 미확인, 5.50-1 조사 대상).

- 본주: 삼성전자(005930), SK하이닉스(000660)
- 레버리지 2X ETF(후보 — 유동성 큰 KODEX 브랜드 채택, 확정 전 재검토 가능): KODEX
  삼성전자레버리지(0193W0), KODEX SK하이닉스레버리지(0193T0)
- 인버스 2X(두 종목 다 인버스는 이 한 상품씩만 존재 — 나머지 16종 중 14종은 전부 레버리지):
  PLUS 삼성전자선물인버스2X(0193L0), SOL SK하이닉스선물인버스2X(0197X0)
- 참고 지수: 필라델피아반도체지수(SOX, 기존 `us_sox` 시리즈 — 현재 전일 종가 EOD만 수집,
  장중 참고용으로는 부족), 나스닥(선물 참고, 신규)

**5.50-1 데이터소스 조사 결과(2026-08-03 완료)**:
- **ETF NAV 실시간 괴리율 — 확정, 신규 TR 불필요**: 이미 쓰고 있는
  `clients/naver_etf.py::fetch_etf_list()`(무키, EOD 배치 `etf_stats`의 기존
  소스)가 종목마다 `nav`(NAV)와 `now_value`(현재가)를 **이미 같이** 준다 —
  즉 괴리율 = `(now_value - nav) / nav * 100`을 새 TR 조사 없이 바로 계산할
  수 있다. 실호출로 4개 타깃 티커 전부 확인(2026-08-03,
  단위: 원): KODEX 삼성전자레버리지(0193W0) nav 10900/now 10840, KODEX
  SK하이닉스레버리지(0193T0) nav 9616/now 9570, PLUS 삼성전자선물인버스2X
  (0193L0) nav 12246/now 12255, SOL SK하이닉스선물인버스2X(0197X0) nav
  9351/now 9305 — 4종 모두 정상 응답. 이 함수는 EOD 배치용으로만 쓰였지만
  라이브 호출 자체는 막혀 있지 않으므로, `attention`/`flow/live`와 동일한
  온디맨드+60초 캐시 패턴으로 재사용하면 된다(전체 1,155종목 중 4종만
  필터링해서 쓴다).
- **나스닥 선물(NQ=F) 준실시간 — 확정**: `yfinance.Ticker("NQ=F").history
  (period="1d", interval="5m")`로 5분봉이 정상 수신됨을 확인(2026-08-03,
  마지막 봉 21:10 EDT ≈ 같은 시각 KST 오전 — CME Globex가 KST 주간에도 계속
  열려 있어 "지금" 값에 가깝다). 기존 `clients/us_indices.py`(EOD 전용)와는
  별도로 인트라데이 조회 함수를 하나 추가하면 된다.
- **필라델피아반도체지수(SOX) — 추가 작업 불필요**: SOX는 미국 현물 지수라
  KST 주간(미국 장 마감 후)에는 애초에 "실시간"이 존재하지 않는다 — "어젯밤
  미국 반도체 지수가 어떻게 마감했는지"를 보는 지표이므로 기존 `us_sox`
  EOD 시리즈(§5.8)가 이미 정확히 맞는 데이터다. 업그레이드 대상에서 제외.
- **개별주식선물(주식선물) 시세 — 미해결, 보류**: 상품 자체(KIWOOM/1Q
  레버리지, PLUS/SOL 인버스가 이걸로 복제됨)의 존재는 확인했지만, 무료로
  시세를 조회하는 구체적 방법을 이번 조사에서 찾지 못했다. 이 항목은
  후순위로 미루고(아래 5.50-4는 보류), 나머지 확정된 소스로 먼저 진행한다.

### 탑다운(top-down) 프레임: 하이닉스를 베이지표로 쓰는 "오늘의 포지셔닝 재료" (2026-08-03 사용자 확장)

사용자가 이어서 지적: "전략이 단순하게 하나만 있으면 안 될 것 같아.. ①코스피/코스닥 수급이
어디로 쏠려있는가 ②미장 선행지표가 어떤가 ③오전에 외인·기관이 선물·현물을 매수/매도하는가
④개별 종목이 어떻게 반응하는가 ⑤기타.. 이런 걸 보면서 오늘은 어떤 걸 매수해야겠구나 라고
보는 거지.. 수급에 영향을 제일 많이 받는 하이닉스를 기준으로 이걸 하는 거야." 이 구조는
트레이딩에서 이미 이름이 있는 기법(**Top-Down Analysis** — 큰 맥락→중간 맥락→좁은 맥락 순으로
좁혀가며, 특정 종목을 시장 전체의 read-through/bellwether로 쓰는 것도 실무에서 흔한 기법)과
정확히 일치해, 이 표준 틀을 그대로 채택한다. 5개 항목 대부분이 이미 이 프로젝트에 흩어져
있어 **신규 개발보다 기존 엔드포인트 재조합이 핵심**임을 확인했다:

| 항목 | Top-down 단계 | 소스 |
|---|---|---|
| ① 코스피/코스닥 수급 쏠림 | 큰 맥락 | `GET /api/markets/regime`(§5.15, 기존) + `GET /api/markets/flow-concentration/intraday-accumulated`(§5.18/19, 기존) — 재사용, 신규 작업 없음 |
| ② 미장 선행지표 | 중간 맥락(오버나잇) | SOX EOD(기존, 그대로) + 나스닥선물 인트라데이(신규, 5.50-1에서 확정) |
| ③ 오전 외인·기관 선물/현물 매매 | 중간 맥락(장초반) | `GET /api/markets/foreign-position/intraday-accumulated`(기존 — 이미 현물+선물 둘 다 있음) — 재사용, "오전 구간" 라벨링만 프런트에서 추가 |
| ④ 개별 종목(하이닉스) 반응 | 좁은 맥락 | 신규: 하이닉스 등락률 − 코스피 등락률(상대강도, 관찰치일 뿐 판정 아님) + 기존 attention/flow_rank에 000660 노출 여부 |
| ⑤ 기타 | 보조 맥락 | 변동성/리스크 경보(§5.36, 기존) — 재사용 |

이 브리핑도 house rule을 그대로 따른다: ①~⑤ 숫자를 한 화면에 모아 보여줄 뿐 "그러니
오늘은 이거 사라" 같은 결론은 도구가 내지 않는다 — 그 종합 판단은 전적으로 사용자의 몫이다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.50-1 | 데이터소스 조사 | ETF 괴리율/나스닥선물/SOX/개별주식선물 4가지 확정 — **완료**(위 절 참고) | ✅ 완료(2026-08-03) — 개별주식선물만 미해결로 보류 |
| 5.50-6 ✅ | "오늘의 포지셔닝 재료" 브리핑 패널(하이닉스 중심) | 새 프런트 섹션 — ①regime+쏠림 비율, ③외인/기관 현물·선물 오전 누적(`foreign-position/intraday-accumulated`), ⑤리스크 경보를 기존 엔드포인트 그대로 재사용해 하이닉스 중심 한 화면에 재배치. 신규 백엔드 없음(순수 프런트 조합) | ✅ 완료(2026-08-03) — `HynixPositioningModal`(DashboardPage.jsx), pytest 722개 통과, vite build 클린, 실 컨테이너 curl로 실데이터 확인, 판단어(강함/약함 등) 없음 자가점검 완료 |
| 5.50-7 ✅ | 하이닉스 상대강도(신규) | 000660 등락률 − 코스피 등락률(z-score 아님, 단순 초과수익률 관찰치) 계산 — 백엔드 소스는 이미 있는 stocks 등락률 + market series 재사용, 새 TR 없음 | ✅ 완료(2026-08-03) — `GET /api/markets/hynix-relative-strength`(기존 `_warm_index_tiles_live`/`_warm_stock_intraday`/`get_stock_series_from_db` 3개 재조합, 신규 캐시 없음), 단위테스트 3건(정상 계산/장마감 시 null/하이닉스 조회 실패해도 502 전파 안 함), 실데이터 확인(하이닉스 -7.42%, 코스피 -4.27%, 상대강도 -3.15%p) |
| 5.50-2 ✅ | 종목 페어 통합 뷰 | 본주+레버리지2X+인버스2X 3열, 현재가·등락률·호가 매물대(ka10004 재사용). 삼성전자/SK하이닉스 세트 토글 | ✅ 완료(2026-08-03) — `GET /api/markets/positioning/pair-view?set=samsung\|hynix` + `PairViewModal`(`QuoteLadder` 사다리). **이 작업 중 ka10004(주식호가요청)를 처음 실호출로 확정**(005930/000660/0193W0/0193T0/0193L0/0197X0 6개 코드 전부 정상 응답, 가격 필드에 `-` 부호 접두 실측 확인 — `clients/kiwoom.py` 모듈 docstring "주식호가요청(ka10004) 조사·실측 확정" 절 갱신). pytest 733개 통과, vite build 클린 |
| 5.50-3 ✅ | ETF 괴리율 표시 | 5.50-1에서 확정한 `naver_etf.fetch_etf_list()` 재사용, 레버리지/인버스 ETF 열에 NAV 대비 괴리율(%) 추가 | ✅ 완료(2026-08-03) — 5.50-2와 같은 커밋. 실데이터 확인(예: SK하이닉스 인버스2X 괴리율 -0.69%, 삼성전자 레버리지 -0.32%) |
| 5.50-5 ✅ | 나스닥선물 참고 타일 | 5.50-1에서 확정한 yfinance `NQ=F` 인트라데이로 최신값 + 갱신 시각 표시(판단 문구 없이 숫자만). SOX는 기존 EOD 타일 그대로 재사용 | ✅ 완료(2026-08-03) — `GET /api/markets/nasdaq-futures/live`(5분 캐시), `HynixPositioningModal` ②구획의 자리표시자 문구를 실데이터로 교체. 실데이터 확인(5분봉 44개, latest_change_pct -0.03%) |
| 5.50-4 | 개별주식선물 표시 | **보류** — 5.50-1에서 무료 시세 소스를 못 찾음. 소스가 확정되기 전까지 이 작업은 시작하지 않는다 | (보류) |

### Phase 5.51 — 가상 매매 기록(paper trade 장부) 설계 (2026-08-03)

§5.50 통합 뷰(호가·괴리율·선물·SOX)가 자리잡았으니, 사용자가 그 재료를 보고 스스로
내린 진입/청산 판단을 **기록**하는 장부를 추가한다. **이 장부는 매매 실행이 아니다** —
`place_buy_order`/`place_sell_order`(§5.48, kt10000/kt10001, 여전히 실호출 미검증)를
전혀 호출하지 않는다. 사용자가 이미 내린 결정을 진입가/수량/청산가로 기록해 손익만
계산해 주는 순수 로컬 장부이며, 여기서도 "판단/추천"은 만들지 않는다(house rule) —
이미 벌어진 사실(기록된 가격)만 다룬다.

**대상 종목**: §5.50 `PAIR_SETS`의 6개 코드(005930/000660/0193W0/0193T0/0193L0/0197X0)로
한정한다 — 이 프로젝트에 라이브 가격을 안정적으로 가져올 수 있는 종목이 지금은 이
6개뿐이라, 범용 "아무 종목이나 기록" 장부로 확장하지 않는다(필요해지면 후속 확장).

**설계**:
- 신규 테이블 `paper_trade`(id, code, name, side("buy"=롱/"sell"=숏), entry_price,
  entry_qty, entry_at, exit_price, exit_at, status("open"/"closed"), note, created_at).
- `POST /api/paper-trades` — 진입 기록(entry_at=서버 now). `POST /api/paper-trades/{id}/close`
  — 청산가 기록(exit_at=서버 now, status→closed). `DELETE /api/paper-trades/{id}` — 오기록
  삭제(사람이 손으로 입력하는 장부라 오타 정정 수단 필요). `GET /api/paper-trades?status=`
  — 목록, open 포지션은 `_get_live_price(code)`(§5.50-2의 `_warm_stock_intraday`/
  `_warm_etf_nav` 재사용, 신규 TR 없음)로 현재가·미실현 손익까지 계산해 붙인다.
- pnl 공식: side="buy"(롱) → `(기준가-entry_price)*qty`, side="sell"(숏) →
  `(entry_price-기준가)*qty` (기준가=청산가 또는 현재가). `%`는 `pnl/(entry_price*qty)*100`.
- 프런트: "가상 매매 기록" 진입 타일 → 진입 폼(종목 선택/방향/가격/수량/메모) + 포지션
  목록(열린 포지션엔 현재가·미실현손익, 닫힌 포지션엔 실현손익) 모달. 고정 안내 문구
  "이 기록은 참고용 장부이며 매매 신호가 아닙니다."

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.51-1 ✅ | `paper_trade` 테이블 + 마이그레이션 | `models.py`에 모델 추가, alembic revision 작성·적용 | ✅ 완료(2026-08-03) — `alembic upgrade head` 성공, 컨테이너 DB에 테이블 생성 확인 |
| 5.51-2 ✅ | CRUD 라우터 | `routers/paper_trades.py` 신규 — POST(생성)/POST .../close(청산)/DELETE/GET(목록+손익 계산) | ✅ 완료(2026-08-03) — 단위테스트 15개(롱/숏 pnl 부호, 404/409/400 케이스, ETF NAV 경로), `place_buy_order`/`place_sell_order` 미참조 확인, pytest 748개 통과 |
| 5.51-3 ✅ | 프런트 진입 폼 + 목록 모달 | 진입 타일 + 폼 + 열린/닫힌 포지션 목록, 손익 색상(rateClass 재사용) | ✅ 완료(2026-08-03) — `PaperTradeModal`. 실 컨테이너 curl로 생성→목록(현재가 포함)→청산(실현손익 부호 확인)→중복청산 409→삭제 204→삭제후청산 404 전체 흐름 확인, vite build 클린 |

### Phase 5.52 — 포지셔닝 프레임 사후 검증 (2026-08-03 사용자 요청)

사용자: "이 로직이 유용하다는 걸 어떻게 증명할 수 있을까? 네가 감지해서 한번
매수 매도 했다고 가정해서 모니터링 해봐." — 여기에 대해 (a) 이 시스템이 AI가
스스로 판단해 매매를 "감지"하는 게 아니라 관찰 데이터만 제공하고 판단은
사용자 몫이라는 이 프로젝트 house rule(§5)을 그대로 지켜야 한다는 점,
(b) 가상매매 1건으로는 애초에 "유용성"을 증명할 수 없다는 점(§5.15/§5.19/
§5.34가 이미 여러 번 명시한 원칙 — 표본 하나는 신호가 아니라 노이즈)을
설명하고, 대신 이 프로젝트가 다른 지표에 이미 적용해 온 것과 동일한 사후
검증(§5.7 ScalpPick, §5.40 스켈핑 적중률 집계, §5.15 regime_backtest의
"버킷별 다음날 수익률" 방법론)을 §5.50 포지셔닝 프레임에도 적용하기로
사용자와 합의했다.

**설계**:
- **하루 1회 스냅샷 기록**: `collectors/scalp_tracker.py`와 동일한 패턴 —
  `live_refresh.py`의 60초 잡에 합류, 오늘 아직 기록이 없으면 §5.50이 이미
  만든 warm 함수들(`_warm_regime`, flow-concentration 계산, foreign-position
  누적, `hynix_relative_strength` 로직, `_warm_nasdaq_futures_live`,
  `_warm_index_tiles_live`의 risk)을 그대로 재호출해 한 행을 INSERT한다.
  **새 외부 API 호출 없음** — 전부 이미 있는 함수 재사용.
- **결과는 나중에 채운다(2단계, non-circular)**:
  - `same_day_remaining_change_rate` — "스냅샷 시점 가격" 대비 "그날 마감가"
    등락률(스냅샷에 이미 포함된 relative_strength_pct와 순환참조 안 되게,
    "스냅샷 이후 남은 하루 동안 실제로 어떻게 움직였는지"만 격리해서 잰다).
    NXT 마감 후 첫 폴링에 채운다(ScalpPick의 EOD 채우기와 동일한 트리거).
  - `next_day_change_rate` — 다음 거래일 종가의 등락률(전일 대비, 표준적인
    "다음날 수익률"). 다음 거래일 확정 종가가 DB에 들어온 뒤(매일 EOD 배치
    이후) 채운다.
- **사후 검증 엔드포인트** `GET /api/markets/positioning-hitrate` — 채워진
  행들을 regime/상대강도 부호/외인 현물·선물 부호/나스닥선물 부호별로
  그룹핑해 표본수(n)·평균 다음날 수익률·상승확률을 계산한다
  (`quant/regime_backtest.py::compute_streak_buckets`의 버킷 통계와 동일한
  형태). **표본이 `MIN_SAMPLES`(예: 20거래일) 미만인 그룹은 통계를 아예
  보여주지 않고 "표본 부족"만 반환** — 이 값이 조금이라도 안정되려면 최소
  한 달 가량의 매일 수집이 필요하다는 걸 숨기지 않는다.
- **판단 문구 없음**: 이 엔드포인트도 "이 조합이 유리하다" 같은 결론을 절대
  내리지 않는다 — 그룹별 평균/표본수만 보여주고 해석은 사용자 몫이다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.52-1 ✅ | `positioning_snapshot` 테이블 + 마이그레이션 | 15개 컬럼(date PK, snapshot_at, regime, concentration_pct, foreign_spot_cum, foreign_futures_cum, sox_change_rate, nasdaq_futures_change_pct, hynix_price_at_snapshot, hynix_change_rate_at_snapshot, kospi_change_rate_at_snapshot, relative_strength_pct, risk_alert_count, same_day_remaining_change_rate, next_day_change_rate) | ✅ 완료(2026-08-03) — `alembic upgrade head` 성공, 컨테이너 DB에 테이블 생성 확인 |
| 5.52-2 ✅ | 스냅샷 수집기 | `collectors/positioning_snapshot.py` 신규 — 1일 1회 기록 + same_day/next_day 2단계 채우기, `live_refresh.py`에 `scalp_tracker` 호출 바로 옆에 합류 | ✅ 완료(2026-08-03) — 실 컨테이너가 스케줄러로 오늘(2026-08-03) 행을 이미 자동 기록함을 확인(regime=코스닥우세, concentration_pct=60.30, relative_strength_pct=-2.97, risk_alert_count=1). 새 외부 호출 없음(코드 리뷰로 확인) |
| 5.52-3 ✅ | 사후 검증 엔드포인트 | `GET /api/markets/positioning-hitrate` — 그룹별 n/평균 다음날 수익률/상승확률, MIN_SAMPLES 미만은 "표본 부족" | ✅ 완료(2026-08-03) — 단위테스트 9개(quant 순수함수 7 + 라우터 2), pytest 771개 통과(2회 연속 재실행으로 안정성 확인). 실데이터: `total_days_collected: 1`, 모든 그룹 `{}`(정상 — next_day_change_rate 채워진 행이 아직 0개) |
| 5.52-4 ✅ | 프런트 표시 | `HynixPositioningModal`에 "사후 검증 — 수집 N일째(최소 20일 필요)" 섹션 추가, 표본 쌓이면 그룹별 표 표시 | ✅ 완료(2026-08-03) — `PositioningHitrateTable`(n<20 그룹은 표에서 제외, total_days_collected는 항상 표시). vite build 클린 |

### Phase 5.53 — 지수 타일 "장 마감 직후 며칠 전 데이터로 보이는" 버그 수정 (2026-08-03 사용자 지적)

사용자: "오늘 정보로 나와야 하는데 31일 정보로 나오는건 뭐지? 장 마감 이후 말야."
— 실측(월요일 16:08 KST, 정규장은 15:30에 마감)으로 `GET /api/markets/
index-tiles/live`가 `date: "20260731"`(지난 금요일, 주말 낀 3거래일 전)을
반환하는 걸 재현했다.

**원인**: `_warm_index_tiles_live`가 정규장 마감(`_market_closed_kst`) 여부만으로
라이브 호출을 완전히 건너뛰고 곧장 `index_ohlcv` DB 확정치로 폴백했는데, 그
확정치는 평일 18:00 배치(§ `collectors/scheduler.py`)가 돌아야 그날 날짜로
갱신된다 — 즉 **정규장 마감(15:30)과 배치 실행(18:00) 사이 2.5시간 동안은
항상 "그 이전 거래일" 데이터가 나온다**(주말이 끼면 최대 3거래일 전으로 보임,
이번에 실제로 관찰된 사례). 라이브 소스(`ka20005` 분봉/`naver_index` 일봉)는
정규장이 끝난 뒤에도 그날 마지막 봉을 그대로 갖고 있음을 실측 확인했다(16:08
KST에 재호출해도 15:30 종가 봉이 마지막 — NXT 연장 데이터가 섞이지 않아 "정규장
종가" 의미도 그대로 유지됨).

**수정**: 장 마감이어도 DB 확정치 날짜가 오늘이 아니면(배치 미실행) 라이브를
한 번 더 시도하도록 `_warm_index_tiles_live`(`routers/markets.py`)를 고쳤다 —
확정치가 이미 오늘 날짜면(배치가 이미 돎) 라이브를 다시 부르지 않고, 라이브도
실패하면(정말 휴장일 등) 기존처럼 옛 확정치로 최종 폴백한다. 이 분기는
scheduler의 NXT 게이트(밤/주말엔 이 함수 자체가 안 불림) 안에서만 실행돼
새벽 낭비 호출 걱정은 없다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.53-1 ✅ | 라이브 재시도 분기 | `_warm_index_tiles_live`에 "장마감+확정치가 오늘 아님" 케이스에서 라이브 1회 재시도 추가 | ✅ 완료(2026-08-03) — 회귀 테스트 2건 추가(재시도로 오늘 데이터 채워짐 / 재시도도 실패하면 옛 확정치로 폴백), 기존 2건은 확정치를 오늘 날짜로 바꿔 "이미 신선하면 라이브 안 부름" 의도를 유지하도록 수정. pytest 773개 통과. 실 컨테이너 curl로 `date: "20260803"`(이전엔 "20260731") 확인 |

### Phase 5.54 — 자동매매 엔진: 트레일링 스탑(SOL AI반도체TOP2플러스, 0167A0) + 전용 탭 (2026-08-04)

사용자가 실제 계좌에 2만5천원을 입금하고 완전자동매매를 요청했다. 이 프로젝트가 지금까지
지켜온 "관찰 데이터만 제공, 판단은 사용자 몫" 원칙(§5)의 **명시적 예외**다 — 사용자가
스스로 이 예외를 요청했고, 전략 규칙 자체(진입/청산/손절 조건)도 사용자가 직접 확정했다.
이 Phase는 그 규칙을 실제로 실행하는 엔진을 만드는 것이지, 새로운 판단 로직을 AI가
발명하는 게 아니다.

**대상 — 2026-08-04 실호출 검증 중 변경됨**: 처음엔 SK하이닉스 본주(1주 159만원대, 예산으로
살 수 없음)/삼성전자(24만원대) 대신 **KODEX SK하이닉스레버리지(0193T0, §5.50 인프라
재사용)** 단독으로 정했으나(2X 롱만, 인버스 0197X0은 범위 밖), 실제로 0193T0에 테스트
주문을 넣어보니 `[2000] 파생상품 ETF 거래신청 등록 후 주문이 가능합니다`로 거부됐다 —
레버리지/인버스 계열은 "파생상품 ETF"로 분류돼 계좌에 별도 적합성 심사(파생상품 이해도
테스트/거래신청)가 돼 있어야 한다(코드 문제 아님, §5.48 절 "2026-08-04 실전 계좌 실호출
검증 결과" 참고). 이 등록이 §5.50 4개 타깃 ETF(0193W0/0193T0/0193L0/0197X0) 전부에
적용될 가능성이 높다. **그래서 대상을 일반(1배수, 비합성) ETF로 변경했다**: 반도체 테마
ETF 중 가격(2만5천원 예산 안)과 유동성(하루 거래대금)을 함께 만족하는 **SOL AI반도체
TOP2플러스(0167A0, 2026-08-04 기준 현재가 16,060원, 하루 거래대금 273억원)**로 확정 —
같은 날 실제로 이 종목에 테스트 주문을 넣어 파생상품 등록 없이 정상 접수됨을 확인했다.

**전략 규칙(사용자 확정, 2026-08-04)**:
- **진입**: `GET /api/stocks/{code}/signals`(§5.3, 이미 있음)의 `ma_cross.state == "golden"`
  **AND** `volume_spike.is_spike == true` — 새 지표 발명 없이 기존 함수 재사용.
- **청산(트레일링 스탑)**: 진입가 대비 +1% 도달 시 "트레일 모드"로 전환(그 전까지는 손절
  조건만 감시하며 보유). 트레일 모드 진입 후에는 추세가 살아있는 동안(신고가 갱신 중)
  계속 보유하고, 추세 반전(`ma_cross.state == "dead"`)이 확인된 뒤 진입가 대비 +0.5%까지
  되돌아오면 매도.
- **손절**: 진입가 대비 -1.5%(제안값, 사용자 이견 없으면 확정) — 트레일 모드 진입 여부와
  무관하게 항상 감시, 도달 즉시 매도.
- **수량**: 1주 고정.

**중대 안전 설계(§5.48에서 이미 예견된 문제를 지금 푼다)**: `clients/kiwoom.py`의
`MAX_ORDER_NOTIONAL_KRW`(5만원) 정의부 주석이 이미 "이 체크는 주문 1건만 보고 누적
노출은 못 막는다 — 자동매매를 만들 때는 별도로 다뤄야 할 후속 작업"이라고 명시해 뒀었다.
지금이 그 시점이다 — 신규 **누적 예산 가드**(`AUTO_TRADE_TOTAL_BUDGET_KRW`, 기본값
25,000원 = 실제 입금액)를 추가해, "이미 보유 중인 포지션 notional + 이번 주문 notional"이
이 값을 넘으면 주문 자체를 내지 않는다. 상태 기계가 한 번에 포지션을 하나만 허용하므로
실질적으로는 "이미 보유 중이면 추가 매수 안 함"과 같지만, 방어적으로 명시적 체크를 둔다.

**선행 조건(반드시 이 순서로)**: kt10000/kt10001(매수/매도)은 **아직 실호출로 단 한 번도
검증되지 않았다**(§5.48). 이 미검증 API 위에 자동화를 얹는 건 위험하므로, 자동매매 엔진을
만들기 전에 먼저 **수동으로** 안전 검증(체결 불가능한 가격으로 1주 매수 주문 → 미체결
조회로 확인 → 취소)을 완료해야 한다. 이 검증은 메인 세션이 사용자와 함께 장중에 직접
수행한다(서브에이전트 위임 없음 — 실제 돈이 걸린 최초 실호출이라 델리게이션하지 않는다).

**전용 탭**: 사용자 지적 — "완전자동매매인데 히스토리 관리해야, 탭 하나 따로 만들어야,
대시보드에서 관리하면 안 된다." 새 최상위 페이지(`AutoTradePage.jsx`, 기존
`DashboardPage.jsx`와 분리)에 킬스위치(즉시 정지 토글), 현재 상태(idle/holding/trailing +
진입가/평가손익), 전체 실행 히스토리(감사 로그)를 표시한다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.54-0 ✅ | 주문 TR 실호출 검증(선행) | 1주, 체결 불가 가격으로 매수 → 미체결 조회 → 취소. 실제 응답 필드 확인해 kt10000/kt10003/ka10075 docstring "미확정" 표기 갱신 | ✅ 완료(2026-08-04) — 0193T0로 먼저 시도해 파생상품 ETF 등록 필요 사실을 발견(위 "대상" 절), 0167A0로 전환해 실호출 3단계 전부 성공(주문 접수 ord_no=0014198 → 미체결 조회로 `ord_stt`="접수"/`cntr_qty`="0" 확인 → 취소 성공 → 재조회로 `oso: []` 확인). 실제 체결 0건, 돈 이동 없음. 과정에서 버그 3건 발견·수정: `ord_qty`/`ord_uv`는 정수가 아니라 문자열이어야 함(kt10000/kt10001), `ka10075`는 빈 body 대신 `{"all_stk_tp":"0","trde_tp":"0","stk_cd":"","stex_tp":"0"}` 필요, `kt10003`은 수량 필드명이 `ord_qty`가 아니라 `cncl_qty`. pytest 773개 통과(회귀 테스트 갱신 포함) |
| 5.54-1 ✅ | 자동매매 DB 스키마 | `auto_trade_state`(단일 행 상태: enabled, status, code, entry_price, entry_at, peak_price, qty), `auto_trade_log`(append-only 감사로그: ts, event_type, price, reason, signal_snapshot, order_response) | ✅ 완료(2026-08-04) — `alembic upgrade head` 성공, 마이그레이션이 `enabled=false` 시드 행을 직접 INSERT(배포 직후부터 안전한 기본 상태) |
| 5.54-2 ✅ | 누적 예산 가드 | `AUTO_TRADE_TOTAL_BUDGET_KRW`(25,000원) 상수 + 매수 전 체크 함수, 기존 `MAX_ORDER_NOTIONAL_KRW`와 별개로 둘 다 적용 | ✅ 완료(2026-08-04) — `quant/auto_trade_rules.check_entry_budget`, 단위테스트로 예산 초과 시 `KiwoomClient` 인스턴스화 자체가 없음을 확인 |
| 5.54-3 ✅ | 상태 기계 실행 엔진 | `collectors/auto_trader.py` — 진입/트레일전환/청산/손절 조건 감시, `place_buy_order`/`place_sell_order` 실호출. 킬스위치 꺼져 있으면 아무 것도 안 함. 스케줄러(장중 폴링)에 배선 | ✅ 완료(2026-08-04) — 단위테스트 14건(킬스위치 꺼짐 시 외부 호출 0건이 가장 중요한 케이스, 손절이 트레일 로직보다 항상 우선, 신고가 갱신/조건 미충족은 로그 안 남김, 주문 실패 시 상태 오염 없음 등). live_refresh 60초 잡에서 실제로 몇 차례 폴링됐으나(장중, 조건 미충족) 실주문 0건 — 로그·실계좌 미체결조회로 교차 확인 |
| 5.54-4 ✅ | 전용 탭 | `AutoTradePage.jsx` — 킬스위치, 현재 상태, 히스토리 테이블 | ✅ 완료(2026-08-04) — 킬스위치 ON일 때 눈에 띄는 경고(빨간 테두리+"실제 주문이 자동으로 나갑니다"), 15초 자동 새로고침. **STATIC_DATA(GitHub Pages 공개 배포) 빌드에서는 탭 자체를 숨김**(실전 계좌 연결 기능을 공개 데모에 노출하지 않음, `App.jsx`). vite build 클린 |

**검증 중 발견한 프로세스 이슈**: 구현 위임 에이전트가 완료 기준 (c)(실제 킬스위치를 켜서 라이브 폴링 확인) 수행 후 (d)(반드시 다시 끄기)를 마치지 못한 채로 종료됐다 — 메인 세션이 결과 보고를 받자마자 DB를 직접 확인해 `enabled=true`로 남아 있는 걸 발견하고 즉시 껐다(실제 계좌 미체결조회·`auto_trade_log` 0건으로 교차 확인해 그 사이 실주문은 전혀 없었음을 확인). **교훈**: 실제 자금이 걸린 스위치를 만지는 검증 단계는, 위임하더라도 반드시 사람이 직접 최종 상태를 재확인해야 한다 — 이번엔 문제 없었지만 다음에도 이 원칙을 지킨다.

**검증 중 발견한 무관한 기존 이슈**: `tests/test_markets_positioning_hitrate_router.py`가 전체 스위트 실행 시 가끔 setup 단계에서 `RuntimeError: Event loop is closed`로 죽는다(pytest-asyncio 이벤트루프 재사용 + SQLAlchemy 커넥션 풀 간 기존 충돌로 추정) — 새 auto_trade 테스트 파일들을 빼고 실행해도 동일하게 재현돼 **이번 작업과 무관한 기존 결함**임을 확인했다. 단독 실행 시엔 항상 통과(로직 자체는 정상). 후속 조사 과제로 남겨 둔다.

**중요 — 알려진 설계 한계(사용자에게 보고, 다음 논의 필요)**: 이 엔진은 매수/매도 주문이 성공(예외 없이 반환)하면 그 즉시 상태를 전이한다 — `get_unfilled_orders`로 실제 체결 여부를 재확인하는 루프는 없다(즉시 체결 가능한 반대편 최우선호가로 지정가를 걸어 사실상 즉시 체결된다고 가정). 정상적인 유동성 상황에서는 문제없지만, 부분체결/미체결 잔류가 실제로 발생하면 이 엔진은 알아채지 못한다 — 이번 범위 밖의 후속 작업.

**킬스위치는 검증 완료 후에도 꺼진 상태로 남겨 뒀다** — 사용자가 전용 탭에서 직접 켜기 전까지는 계속 꺼짐.

**후속(이번 범위 밖)**: 인버스(0197X0) 활용, 진입/청산 파라미터를 UI에서 직접 조정하는
기능은 이번 범위에서 제외 — 지금은 상수로 고정.

### Phase 5.54-5 — 진입 신호가 폴링 타이밍에 밀려 누락되는 버그 수정 (2026-08-05 사용자 지적)

사용자: "자동매매를 시도한 적이 없네?" → "너무 조건이 까다로와서 매수가 안 되는거
아니야?" — 킬스위치는 정상적으로 켜져 있었고(24시간 658회 폴링 확인, 백엔드
재시작 없음) 실행 자체는 문제없었지만, "조건이 너무 까다로운가"를 실제 데이터로
검증했다.

**실측**: 2026-08-05 오늘자 0167A0 1분봉을 그대로 재생해 매 시점 골든크로스/
거래량 스파이크를 다시 계산해 보니, 골든크로스 5회·스파이크 9회 중 **실제로
둘이 동시에 충족된 순간이 1번(10:33 KST) 있었다** — "조건이 너무 까다로워서"가
아니라, 그 순간이 실제로 있었는데 못 잡았다는 뜻이었다. 원인 확정: `moving_
average_cross`는 "교차가 일어난 바로 그 1분봉"에서만 "golden"이고 다음 봉부터는
이미 "none"으로 돌아가는 **순간 이벤트**다. 60초 폴링(10:33:11, 10:34:11 …)과
1분봉 경계가 정확히 안 맞아떨어지면, 폴링이 도는 시점에 이미 "최신 봉"이 그
교차 봉을 지나가 버려 신호를 통째로 놓친다 — 실제 로그로 폴링 자체는 정상
실행됐음(10:33:11/10:34:11)을 확인해 이 가설을 확정했다.

**수정**: 조건 자체(골든크로스 AND 거래량 스파이크)는 그대로 두고, "지금 이
순간"만 보던 걸 **"최근 `ENTRY_SIGNAL_LOOKBACK_BARS`(3봉, 약 3분) 이내에 있었는지"**
로 감지 시점만 넓혔다(`collectors/auto_trader.py::_golden_cross_in_lookback`/
`_volume_spike_in_lookback` 신규, `quant/auto_trade_rules.py`의 판정 로직 자체는
불변). 청산(dead cross) 판정은 이번 범위 밖(최신 봉 기준 그대로) — 이번에
실제로 관측된 진입 쪽 문제만 고쳤다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.54-5 ✅ | 진입 신호 룩백 감지 | 최근 3봉 이내 골든크로스/거래량 스파이크를 재확인하는 헬퍼 2개 추가, `_handle_idle`이 이 값을 쓰도록 변경 | ✅ 완료(2026-08-05) — 2026-08-05 실제 0167A0 1분봉(10:33 골든+스파이크 동시 발생 실사례)을 그대로 테스트 픽스처로 박아 회귀 테스트 7건 작성(정확한 순간/1봉 지연/2봉 지연은 잡힘, 3봉 지연은 룩백 창 밖이라 안 잡힘, naive 방식은 1봉만 늦어도 놓친다는 대조군 포함). 기존 auto_trade 테스트 56건 전부 유지. 실 컨테이너에 핫리로드로 배포 후 라이브 데이터로 재확인, 이 작업 내내 킬스위치는 계속 켜진 상태를 유지했고(테스트 스위트가 같은 dev DB의 실제 싱글턴 행을 건드리지만 snapshot/restore로 안전하게 원복됨을 확인) 실주문은 발생하지 않음 |

**검증 중 발견한 무관한 기존 이슈(추가)**: `tests/test_markets_positioning_hitrate_router.py`의 "빈 결과" 전제 테스트가, §5.52 수집기가 실제로 2일 넘게 돌면서 쌓인 진짜 운영 데이터(dev DB 공유) 때문에 더 이상 "행 0개"를 보장 못 해 실패하기 시작했다 — 테스트가 실제 운영 데이터와 격리돼 있지 않은 기존 설계 결함이며 이번 작업과 무관. 후속 조사 과제로 남겨 둔다.

### Phase 5.54-6 — 보유 중 손절 감시를 실시간 호가 기반 30초 잡으로 분리 (2026-08-05 사용자 요청)

사용자: "매수하고 나서는 polling 간격은 어떻게 되니? 적어도 30초마다 해야 하지
않을까? 1분이니?" — 분석 결과 "폴링만 30초로 당겨도 소용없다"는 걸 먼저
확인했다: 손절 판정에 쓰는 1분봉(`ka10080`) 자체가 60초 캐시로 묶여 있어서,
더 자주 조회해도 어차피 같은 봉을 다시 받을 뿐이다. 반응속도를 실제로
올리려면 데이터 소스 자체를 캐시 없는 실시간 호가(`stock_quote`, ka10004)로
바꿔야 한다는 걸 사용자에게 설명하고 동의를 얻었다.

**설계**: 진입(골든크로스/거래량 스파이크)·트레일 전환·트레일 청산(dead
cross)은 전부 1분봉 기반 기술적 지표라 더 자주 봐도 의미가 없어 그대로 60초
`run_auto_trade`가 전담한다. **손절만** 실시간 호가로 30초 간격 전용 잡
(`collectors/auto_trader.py::watch_stop_loss`, `collectors/live_refresh.py`의
새 `_run_auto_trade_watch`, `IntervalTrigger(seconds=30)`)으로 분리했다 — 진짜
현재가(매수 1호가)로 손절 조건을 확인하고, 충족되면 방금 조회한 그 가격을
그대로 매도 지정가로 써서 재조회 없이 즉시 체결을 시도한다.

**안전장치(신규 잡 추가로 생긴 새 위험 — 중복 매도)**: 60초 `run_auto_trade`와
30초 `watch_stop_loss`가 동시에 같은 포지션을 보고 동시에 매도를 시도할 수
있다 — 모듈 전역 `asyncio.Lock`(`_position_lock`)으로 상태를 "읽는 시점부터"
직렬화해 막는다(두 함수 모두 락 안에서 상태를 읽고 판단하고 쓴다). 회귀
테스트로 `asyncio.gather`로 두 함수를 실제 동시 실행시켜 실제 매도 주문이
**정확히 1건만** 나가는지 확인했다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.54-6 ✅ | 실시간 호가 기반 30초 손절 감시 | `watch_stop_loss` 신규(손절만, 진입/트레일 전환/청산은 건드리지 않음), `_position_lock`으로 60초 잡과 중복 매도 방지, `live_refresh.py`에 30초 전용 스케줄러 잡 추가(NXT 게이트) | ✅ 완료(2026-08-05) — 회귀 테스트 6건(킬스위치 꺼짐/idle 상태/손절 미충족/손절 충족·실시간가로 매도/trailing 상태 손절/매도 실패 시 상태 보존) + 동시 실행 시 중복 매도 방지 테스트 1건(`asyncio.gather`로 두 함수 동시 실행 → 실제 매도 1건만). 실 컨테이너에 배포 후 30초 간격으로 정상 실행 중임을 로그로 확인 |

**이 작업 도중 실제로 첫 자동매매 진입이 발생했다**: 0167A0 1주를 16,935원에
실제 매수(05:02:48 UTC, `signal_snapshot`에 `golden_cross_recent: true`로
찍힘 — §5.54-5 룩백 수정이 실제로 신호를 잡아낸 최초 사례). 이 사실을
테스트 도중 발견했다 — `tests/test_auto_trader_collector.py`의 로그 검증
헬퍼(`_log_rows`)가 테스트 시작 시점 워터마크 없이 테이블 전체를 읽고
있어서, 실제 운영 로그가 섞여 테스트가 무더기로 실패하기 시작한 게 발견의
계기였다(다른 테스트 파일들처럼 워터마크 필터를 추가해 수정, PLAN.md
"검증 중 발견한 무관한 기존 이슈"와는 별개 — 이건 이번 작업으로 실제
운영 로그가 처음 생기면서 드러난 이 파일만의 결함).

### Phase 5.54-7 — 백엔드 CPU 90~120% 점유 버그 발견·수정: 나스닥선물을 하루 1회만 (2026-08-05)

사용자: "피씨가 버벅거려.. ps 검사도 해줘봐" — `docker stats`로 확인해보니
`stock-backend-1` 컨테이너가 CPU 90~120%(코어 하나 이상)를 지속적으로 쓰고
있었다. `docker top`으로 내부 프로세스를 보니 `multiprocessing.spawn_main`
서브프로세스가 몇 시간째 누적 CPU를 먹고 있었고, 직접 재현 테스트로
**yfinance(나스닥선물 조회, §5.50-5)를 호출할 때마다 서브프로세스가 생기고
제대로 정리되지 않는다**는 걸 확인했다. `docker restart stock-backend-1`로
즉시 정상화(CPU 90~120% → 1% 미만)했다 — 킬스위치·보유 포지션은 DB에
저장돼 있어 재시작해도 유실 없음을 확인 후 진행.

재시작만으로는 같은 문제가 다시 쌓일 수 있어 근본 원인(yfinance 호출
빈도)을 줄였다. 사용자 확인: "나스닥 선물은 자주 확인할 필요 없어.. 코스피,
코스닥을 주로 하기 때문이야.. 한국 장 시작 전에 확인용으로 쓰면 될거야..
오전 8시 이전에 한 번만 하면 될 것 같아."

**수정**: `routers/markets.py`의 나스닥선물 캐시 TTL을 300초(5분)→20시간으로
늘리고, `collectors/live_refresh.py`에 평일 07:50 KST 1회 실행되는 새 잡
(`_run_nasdaq_futures_morning_job`, `CronTrigger`)을 추가해 장 시작(09:00)
전에 하루 한 번만 미리 채워 둔다 — 그날 나머지 시간은 대시보드가 이 캐시를
그대로 재사용해 yfinance를 다시 부르지 않는다. **이 잡을 `collectors/
scheduler.py`(18:00/07:30/19:30 cron, `worker` 컨테이너)가 아니라
`live_refresh.py`(`backend` 컨테이너)에 둔 이유**: 이 캐시는 DB가 아니라
`backend` 프로세스의 인메모리 딕셔너리라, 다른 프로세스(`worker`)에서
워밍해봤자 `backend`의 실제 캐시는 안 채워진다 — 배치 잡들과 다른 종류의
제약이다.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.54-7 ✅ | 나스닥선물 호출 빈도 축소 | TTL 300초→20시간, 07:50 KST 1회 아침 워밍 잡 신규(`live_refresh.py`, backend 프로세스 내 — 인메모리 캐시라 worker에 두면 무의미) | ✅ 완료(2026-08-05) — `docker restart`로 즉시 CPU 정상화(90~120% → 0.3~1%) 확인, 코드 수정 배포 후에도 정상 유지 확인. pytest 834개 통과(기존 무관 이슈 1건 제외) |

### Phase 5.55 — 자동매매 전략 대대적 개편: 오버나잇 갭 리스크 실사고 이후 (2026-08-06)

**실제 사고**: 2026-08-05 14:02 KST 골든크로스+거래량 스파이크로 0167A0 1주 진입
(16,935원). 장중 손절(-1.5%)에는 한 번도 안 닿았고(최저 -0.74%) 트레일 발동
(+1%)도 없이 장 마감(15:30)까지 그냥 보유 상태로 넘어갔다 — **이 전략에 "장
마감 전 포지션 정리" 규칙이 아예 없었다.** 밤사이 갭하락이 나서 다음날(08-06)
08:50 KST 장 재개 직후 30초 실시간 손절 감시(§5.54-6)가 즉시 반응했지만, 이미
가격이 손절선을 훌쩍 넘어 있어 **16,110원(-4.87%)에 손절 체결**됐다 — 의도한
-1.5%가 아니라 -4.87%. 예산(25,000원) 대비 실현손실 -825원(약 3.3%). 장이
닫혀 있는 동안은 어떤 감시도 팔 수 없다는, 오버나잇 보유 전략의 근본적 한계가
실제 돈으로 증명된 사례.

사용자: "결국 어제 장 막바지에 추세를 보고 결정해서 오버나잇을 관리 했어야
했어" + "특정 숫자만 보면 안 되고 추세를 보면서 대응전략을 보고 매수, 매도를
해야 함." 사고 직후 **킬스위치를 끄고**(포지션은 이미 손절로 청산된 상태)
안전하게 재설계하기로 합의했다.

**사용자가 지적한 4가지, 구체 규칙으로 변환**:

| 지적 | 구체 규칙 | 재사용 재료 |
|---|---|---|
| ①시가/종가 변동성 큼 | 개장 후 10분(09:00~09:10)·마감 전 10분(15:20~15:30) **신규 진입 금지**(손절/청산은 시간 무관 항상 허용 — 안전장치엔 예외 없음) | 신규 시간 필터 |
| ②종가 베팅은 상승장에서만, 오버나잇 무지성 금지 | **15:20 KST 이후 첫 폴링에서 보유 중이면 조건부 강제 청산** — 리스크 경보 활성 시 무조건 청산. 아니면 (a)현재 평가손익 > 0 (b)`status == "trailing"`(장중 한 번이라도 +1% 넘어 트레일 진입한 이력 — 그냥 "holding"인 채로 마감을 맞으면 그 자체가 "이 진입이 안 먹혔다"는 신호라 오버나잇 자격 없음) (c)코스닥 외국인 `confirmed_streak >= 0`(연속 매도 중 아님) **셋 다** 충족해야 오버나잇 허용, 하나라도 실패하면 무조건 청산 | `/api/markets/regime`(§5.15)의 `kosdaq.외국인.confirmed_streak`, 자체 status/평가손익 |
| ③장중 변동성 급등 대응 | 리스크 경보(서킷브레이커/사이드카/거래량급증/수급가속도, §5.36) 활성 중엔 **신규 진입 금지** + 보유 중이면 손절선을 일시적으로 -1.5%→-0.8%로 타이트하게 조정 | `index-tiles/live`의 `risk` 필드(이미 있음) |
| ④수급 변동 따라 대응 변경 | 보유 중, 진입 시점 대비 외인 현물 누적 순매수 **부호가 반전**(매수→매도)되면 가격 조건과 무관하게 조기 청산 검토(로그에 근거 명시) | `foreign-position/intraday-accumulated`(§5.50-6) |

**설계 원칙**: 이번에도 새 판단을 AI가 지어내지 않는다 — 위 4개 규칙은 전부
사용자가 제시한 방향을 이미 있는 지표(regime/risk_alert/foreign-position)에
그대로 매핑한 것이다. house rule 그대로, 매매일지 reason에는 "무엇을 봤고 왜
그렇게 했는지"만 정직하게 서술한다.

**우선순위**: ②(오버나잇 조건부 청산)가 이번 사고를 직접 막았을 규칙이라
최우선 구현. ①③④는 같은 Phase 안에서 이어서 구현.

| # | 작업 | 내용 | 완료 기준 |
|---|---|---|---|
| 5.55-1 | 진입 시간 필터 | `quant/auto_trade_rules.py`에 개장/마감 근접 판정 추가, `decide_idle_action` 호출 전에 체크 | ✅ 완료. `is_entry_blocked_by_time` + `_handle_idle` 배선 |
| 5.55-2 | 장마감 전 조건부 오버나잇 청산 | 15:20 KST 이후 신규 판정 함수 — 리스크 경보/평가손익/trailing 여부/코스닥 외국인 스트릭 4개 조건 평가, 실패 시 강제 매도(이벤트타입 `exit_eod_forced`) | ✅ 완료. `evaluate_eod_forced_exit` + `_check_forced_exits`. 실제 사고 케이스(holding 상태, 트레일 이력 없이 15:20 진입, 평가손익 +0.5%, 리스크 경보 없음, 코스닥 외국인 정상)를 그대로 재현하는 회귀 테스트 `test_eod_forced_exit_reproduces_actual_incident` 통과 확인 |
| 5.55-3 | 리스크 경보 연동 | 활성 중 신규 진입 차단 + 보유 중 손절선 임시 축소(-0.8%) | ✅ 완료. `STOP_LOSS_PCT_RISK_ALERT`, `_get_risk_alert_active`, `run_auto_trade`/`watch_stop_loss` 양쪽 배선 |
| 5.55-4 | 수급 방향 전환 조기청산 | 진입 시점 외인 현물 부호 기록 → 반전 감지 시 청산 | ✅ 완료. `AutoTradeState.entry_foreign_flow_sign`(신규 마이그레이션 `d9fcb5a87435`) + `evaluate_foreign_flow_reversal_exit` |

**검증 순서**: 코드 변경 후 반드시 pytest 전체 통과 + 실 컨테이너 배포 확인까지
마친 뒤, 킬스위치는 **사용자가 직접 검토 후 켤 때까지 계속 꺼둔 채로 둔다**
(이번 사고 이후 재활성화는 자동으로 하지 않는다).

**검증 결과(2026-08-06)**: 전체 diff 직접 검토 완료(4개 규칙 모두 PLAN.md 표
그대로 구현, 매도 경로는 어디에도 시간/조건 게이트가 없음을 확인) + 전체
pytest 직접 재실행(`874 passed`, 실패 1건은 무관한 기존
`test_markets_positioning_hitrate_router.py` dev DB 오염 문제로 이번 변경과
무관) + `test_eod_forced_exit_reproduces_actual_incident` 회귀 테스트가 실제
사고 시나리오를 정확히 재현함을 코드 레벨에서 확인 + 실 컨테이너
(`stock-backend-1`, `--reload`) 핫리로드 후 로그 무오류, 60초/30초 잡 정상
실행 확인 + `GET /api/auto-trade/state` → `enabled: false` 재확인(킬스위치
계속 꺼진 채로 둠, 자동 재활성화 없음).

### Phase 5.56 — 나스닥선물 캐시: 온디맨드 yfinance 호출 완전 제거 (2026-08-06)

**증상**: PC가 다시 버벅거려 `docker top`으로 확인하니 `stock-backend-1`
컨테이너 안에 yfinance가 남긴 `multiprocessing.spawn_main` 서브프로세스가
8시간 넘게 CPU 25%를 계속 잡아먹고 있었다(§5.54-6에서 처음 발견한 것과
동일한 근본 버그 — yfinance 호출마다 정리 안 되는 서브프로세스가 남는다).

**재발 경로**: §5.54-7에서 나스닥선물 캐시 TTL을 20시간으로 늘리고 07:50
KST 아침 크론으로 하루 1회만 채우게 했지만, **그 프로세스가 `--reload`로
돈다는 걸 놓쳤다** — 이번 Phase 5.55 작업 중 `auto_trader.py`/테스트 파일을
수십 번 고치는 동안 백엔드가 그때마다 재시작됐고, 재시작마다 이 인메모리
캐시가 초기화됐다. 캐시가 콜드인 순간 대시보드가 온디맨드로 요청을 보내면
(20시간 TTL 만료 여부와 무관하게 "캐시 없음"이라 곧바로) yfinance를 다시
불렀고, 그 직후 다음 코드 변경으로 그 워커가 또 재시작되면서 yfinance가
남긴 서브프로세스가 부모 없는 고아로 남아 계속 CPU를 소모했다. TTL을
아무리 늘려도 "재시작 직후 콜드 캐시" 경로 자체는 못 막는다는 게 이번에
드러난 새로운 사실이다.

**사용자 지적**: "나스닥 정보는 매번 볼 필요 없이 8시 정도에 NXT 장 10분
전에 준비되면 되고, 한번 처리되었으면 그 이후는 안 봐도 될 것 같아."

**조치**: 온디맨드 경로(라우트 핸들러 `GET /api/markets/nasdaq-futures/live`,
`positioning_snapshot`)가 **yfinance를 절대 직접 호출하지 않도록** 구조
자체를 바꿨다 — TTL 기반 "오래됐으면 다시 조회"가 아니라 "오직 크론만
조회, 나머지는 캐시 읽기 전용"으로 전환.

- `routers/markets.py`: 기존 `_warm_nasdaq_futures_live`(TTL 체크 후 조회)를
  둘로 분리 — `_fetch_and_cache_nasdaq_futures_live`(실제 yfinance 호출,
  07:50 KST 크론 전용) / `_warm_nasdaq_futures_live`(캐시 읽기 전용, 없으면
  `bars: []`인 빈 payload 반환, 절대 조회하지 않음). TTL 상수(
  `_NASDAQ_FUTURES_CACHE_TTL_SECONDS`) 자체를 제거 — 더 이상 의미가 없다.
- `collectors/live_refresh.py::_run_nasdaq_futures_morning_job`: 이제
  `_fetch_and_cache_nasdaq_futures_live`를 부른다(기존엔 `_warm_...`을
  불러 사실상 온디맨드와 같은 함수를 썼다). 실패해도 온디맨드 폴백 없이
  그날은 그냥 데이터 없이 넘어간다(의도적 — 폴백을 두면 하루 1회 제한이
  깨진다).
- 07:50 KST는 NXT 개장(08:00 KST) 10분 전 — 사용자가 요청한 시점과 이미
  정확히 일치해 크론 스케줄 자체는 변경하지 않았다.

**효과**: `--reload`로 몇 번을 재시작하든, 코드 변경이 몇 시에 일어나든
yfinance는 하루 최대 1회(07:50 KST)만 호출된다 — 이번에 재현된 재발
경로가 구조적으로 막힌다.

`docker restart stock-backend-1`로 당장의 좀비 프로세스는 정리했다(킬스위치
`enabled: false`/포지션 `idle` 상태는 DB 저장이라 재시작 전후 그대로
유지됨을 확인). 코드 변경 후 pytest 전체 통과 확인 예정(아래 검증 결과).

### Phase 5.57 — 개인 매도/외국인·기관 전환 매집 관찰 스크리너 (2026-08-07)

**계기**: 사용자가 유한양행(000100) 실 데이터를 확인해보니 최근 2주 개인은
계속 순매도(-157억 누적)하는데 외국인은 08/03부터 4일 연속 순매수로 전환
(누적 -908 → +3,449백만), 기관도 08/06 순매수 전환 — 그 사이 가격은 급등
없이 조용히 우상향했다. "개인은 모르고 파는데 프로그램/외국인·기관이 미리
걸린 매도 물량을 받아먹는" 패턴을 찾아 1~2% 스윙을 노리고 싶다는 요청.

호가창(ka10004)에는 투자자 유형 귀속 정보가 없어 이 패턴을 직접 못 준다 —
이미 수집 중인 종목별 투자자기관별 순매수(ka10059, `StockFlow`)가 정확한
소스인데, 기존 10분 스윕(`_run_stock_flow_scan`)은 거래대금 상위 200종목만
돌아 유한양행처럼 조용히 눌려있던 종목은 항상 커버된다는 보장이 없었다.
그래서 **전체 시장(코스피+코스닥 ETF 제외 약 4,300종목)을 매일 훑는 새 배치**를
추가했다(사용자 확인: 매일 전체 종목, ~70~90분 소요 감수. 프론트 UI는 이번
단계 제외, 백엔드/DB까지만).

**판정 규칙**(`quant/screener.py::evaluate_accumulation_pattern`, 순수 함수,
3개 전부 충족해야 매칭 — 새 판단 없이 이미 수집된 수치를 명시적 규칙에
매핑할 뿐):
1. 개인 10거래일 누적 순매도 (`individual_net_10d < 0`)
2. 외국인+기관계 최근 5거래일 순매수 AND 직전 5거래일보다 개선(전환/가속)
3. 10거래일 누적 등락률이 완만한 상승 구간(+2%~+15%) AND 그 안에 일별
   등락폭 5% 초과하는 날 없음(급등 제외, "조용한" 상승만)

**구현**:
- `collectors/accumulation_screener.py`(신규) — `stocks`(ETF 제외) 전 종목을
  단일 `KiwoomClient` 인스턴스로 순회, 종목당 ka10059 1콜 → 기존
  `routers.stocks._parse_ka10059_rows`/`_upsert_flow_rows` 재사용으로
  `stock_flow` upsert → 그 직후 5개 값 계산해 판정 → 매칭 시
  `AccumulationPick`에 upsert. 코드 하나 실패해도 스윕 전체를 막지 않음.
- `AccumulationPick` 테이블(`models.py`, 신규 마이그레이션 `04332be31aba`) —
  `(date, code)` PK, `ScalpPick`과 동일한 관찰 기록 패턴.
- 스케줄링: 18:00 KST 본배치(REGISTRY 전체 순회)에 넣으면 70~90분짜리 잡
  때문에 그날 나머지 배치 전부가 밀려서, `_EXCLUDED_FROM_DAILY_BATCH`로
  제외하고 **평일 20:00 KST 전용 크론**(`_run_accumulation_screener_job`)
  하나만 신설 — 18:00 본배치·19:30 flow_rank 캐치업과 안 겹치는 시간대.
- `GET /api/markets/accumulation-screener`(`routers/flow_rank.py`, 이 파일이
  이미 "시장 스크리너 홈") — DB 전용 조회, `scalp.py`와 동일한 "참고용
  스크리닝이지 매매 신호가 아니다" 디스클레이머 포함.

**검증**: `venv/bin/python -m pytest -q` 직접 실행 — 900 passed(무관한 기존
실패 1건 제외). 구현 중 발견해 직접 수정한 것: 서브에이전트가 새 테스트를
추가하며 기존 `test_flow_rank_response_rows_include_market`의 마지막 단언
(`assert matching_dates[0]["rows"][0]["market"] == "kospi"`)을 실수로
삭제했었다 — 복원 후 재검증. `venv/bin/alembic upgrade head` 적용 확인(실제
Postgres에 `accumulation_pick` 테이블 컬럼까지 직접 조회해 모델과 일치
확인). `stock-backend-1`/`stock-worker-1` 재시작 후 로그로 20:00 KST 크론이
정상 등록되고("18 jobs registered: [...], accumulation_screener excluded
from this batch") 핫리로드 무오류 확인. `GET /api/markets/accumulation-screener`
curl로 정상 응답(아직 크론이 한 번도 안 돌아 `rows: []`, 예상된 동작) 확인.
전 종목 첫 실제 풀스윕은 다음 평일 20:00 KST 크론 실행 시 로그로 실측 예정.

### Phase 5.58 — yfinance CPU 폭주 재발 근본 원인 재확정: "호출 빈도"가 아니라 "임포트 시점" (2026-08-07)

**증상**: PC가 또 버벅거려 확인하니 `stock-backend-1`이 CPU 100%+를 잡아먹고
있었다(§5.54-6/§5.56과 같은 `multiprocessing.spawn_main` 좀비 서브프로세스
패턴). 실거래 포지션이 열려 있어 사용자 확인 후 재시작했는데, 재시작 직후
다시 재발 — 이번엔 좀비 프로세스만 직접 `kill`해서 컨테이너 재시작 없이
정리하려 했으나(포지션이 idle이라 안전하다고 판단), **이 kill이 오히려 앱
전체를 무응답 상태로 만들었다**(멀쩡했던 요청 처리까지 전부 멈춤, health
check도 응답 없음) — 죽은 서브프로세스를 기다리던 스레드/이벤트루프가
그대로 멈춰버린 것으로 보인다. `docker restart`로 복구했다(이번에도 실거래
포지션 없음 확인 후 진행).

**근본 원인 재확정**: §5.56에서 "yfinance 호출을 하루 1회로 제한"했지만,
그건 "실제로 조회하는 빈도"만 줄인 것이었다 — **"임포트되는 빈도"는 전혀
줄지 않았다.** `--reload` 개발 서버는 코드 한 줄만 바뀌어도 전체 프로세스를
재시작하는데, 그때마다 Python이 `app.main`부터 모든 라우터/컬렉터를 새로
import한다. 그런데 `commodities.py`/`us_indices.py`/`collectors/ohlcv.py`
세 파일 전부 **모듈 최상단**에 `import yfinance as yf`가 있었고, 이 세
모듈이 다음 두 경로로 backend 기동 경로에 물려 있었다:

1. `routers/markets.py`가 `us_indices`를 모듈 레벨로 직접 import
2. `routers/admin.py`가 모듈 레벨에서 `register_all()`을 즉시 호출 —
   이게 `collectors/__init__.py`를 통해 `collectors/macro.py`를 import하고,
   `macro.py`가 `commodities`/`us_indices`를 모듈 레벨로 import
3. `clients/naver_fx.py`(routers/markets.py가 모듈 레벨로 import)도
   FRED 폴백용으로 `commodities`를 모듈 레벨로 import
4. `collectors/ohlcv.py`도 `register_all()` 경로로 물려 있음

즉 **"실제로 호출하느냐"와 무관하게, `python -c "import app.main"` 한 줄만
실행해도 yfinance가 로드됐다** — `--reload`가 하루에 수십 번 재시작되는
개발 환경에서는 사실상 재시작할 때마다 yfinance 임포트 자체가 좀비
서브프로세스를 새로 하나씩 남긴 셈이다. `sys.modules` 직접 확인으로 이걸
실증했다(`python -c "import app.main; print('yfinance' in sys.modules)"`
→ 수정 전 `True`, 수정 후 `False`).

**조치**: 네 파일(`clients/commodities.py`, `clients/us_indices.py`,
`clients/naver_fx.py`, `collectors/ohlcv.py`) 전부 `import yfinance as yf`
(및 `naver_fx.py`의 `from . import commodities`)를 **실제로 그 값을 쓰는
함수 안으로** 옮겼다 — `commodities._fetch_yfinance`/
`us_indices.fetch_nasdaq_futures_intraday`/`ohlcv._fetch_yfinance` 안으로
지연 import. `routers/markets.py`의 `us_indices` 모듈 레벨 import도
`_fetch_and_cache_nasdaq_futures_live` 함수 안으로 옮겼다(§5.56이 이미
"호출은 크론만" 해뒀으므로, 이제 "임포트도 그 크론이 실제로 돌 때만"이
된다). 관련 테스트(`test_naver_fx_client.py`,
`test_markets_pair_view_and_nasdaq_futures_router.py`)는 `markets.us_indices`/
`naver_fx.commodities` 같은 간접 참조 대신 `app.clients.us_indices`/
`app.clients.commodities` 모듈을 직접 import해 patch하도록 수정(같은
싱글턴 모듈 객체라 patch 효과는 동일).

**검증**: `venv/bin/python -m pytest -q` — 900 passed(무관 실패 1건 제외).
`python -c "import app.main; print('yfinance' in sys.modules)"` → `False`
확인(수정 전 `True`였음, 직접 대조). 실 컨테이너 재시작 후 `docker stats`를
Monitor로 2분간 추적 — CPU가 0.25~0.32%에서 안정적으로 유지됨(중간 60초
주기 작업으로 인한 정상 스파이크 1회 제외, §5.54-6/§5.56 때와 달리 이번엔
재시작 후 CPU가 다시 치솟지 않음). `stock-worker-1`도 재시작해 정상 기동
확인. 킬스위치/포지션 상태(idle) 재시작 전후 그대로 유지 확인.

**교훈**: "호출 빈도를 줄인다"와 "임포트를 지연시킨다"는 서로 다른 문제를
푸는 조치다 — `--reload` 기반 개발 서버에서 무거운/부작용 있는 서드파티
라이브러리(yfinance처럼 임포트 자체에 비용이 있는 경우)는 사용 빈도와
무관하게 **반드시 지연 import**해야 한다는 게 이번에 실측으로 확정됐다.

### Phase 5.59 — 전면 재점검: 유사 이슈 색출 + 장 마감 후 폴링 최소화 (2026-08-07)

**계기**: "같은 이슈가 몇 번 발생했어 — 전면 다시 검토해보고 또 다른 이슈가
있을지 봐봐, 본장 끝나면 polling 최소화해야 해, 자동매매 관리도 그렇고."
§5.54-6/§5.56/§5.58이 전부 "같은 증상(CPU 폭주)의 다른 원인"이었던 걸 감안해,
이번엔 개별 버그를 쫓는 대신 **backend 기동 경로 전체**와 **모든 폴링 잡의
게이트 조건**을 체계적으로 재검토했다.

**방법**: `ast` 모듈로 `app/clients/*.py`·`app/collectors/*.py`의 모든
파일에서 "함수/클래스 밖(모듈 최상단)에서 실제로 부작용 있는 함수 호출을
하는 코드"를 기계적으로 스캔(로거 생성·정규식 컴파일·설정값 읽기 같은
무해한 것들은 제외). 그리고 `collectors/live_refresh.py`의 4개 잡(60초/
420초/600초/30초) 각각이 실제로 무엇을 언제 게이트하는지 표로 정리했다.

**발견 ①(더 심각한 잠재 이슈, 실제 발현 시점 미확인)**: `clients/pykrx_client.py`가
모듈 최상단에서 `from pykrx import stock`을 했는데, 이 한 줄이 **실제로
data.krx.co.kr에 로그인하는 네트워크 HTTP 요청**을 한다(모듈 자체 docstring에
이미 문서화돼 있었음 — "pykrx가 세션을 모듈 최초 import 시점에 한 번만
만든다"). 이 파일은 `collectors/market_flow.py` → `collectors/__init__.py::
register_all()` → `routers/admin.py`(앱 기동 시 즉시 호출) 경로로 backend
기동 경로에 물려 있어, §5.58에서 고친 yfinance와 완전히 동일한 패턴이면서
**더 위험하다** — yfinance는 객체 생성 수준이지만 이건 진짜 블로킹 로그인
요청이라, KRX 서버가 느리거나 응답이 없으면 그 자체로 앱 기동이 멈출 수
있다. `_fetch_sync` 함수 안으로 지연 import했다(로그인에 필요한 `KRX_ID`/
`KRX_PW` 환경변수 세팅 자체는 네트워크 호출이 아니라 모듈 레벨에 그대로 둠).

**발견 ②(실제로 매일 발현 중이던 낭비, 자동매매 킬스위치가 켜진 이후 계속)**:
`collectors/auto_trader.py::run_auto_trade`(60초 잡, `_run_live_refresh` 안)가
`watch_stop_loss`(30초 잡)와 달리 `is_nxt_closed` 게이트가 **없었다**. 원래
주석은 "새 외부 호출 없이 이미 확보된 신호만 재사용해서 게이트 안 해도
된다"였는데, 이건 scalp-tracker/positioning-snapshot에는 맞지만
`run_auto_trade`엔 안 맞았다 — 이 함수는 `_warm_stock_intraday`로 **매번
실제 키움 ka10080을 직접 호출**한다(이번 폴링에서 이미 워밍된 지수 캐시
재사용이 아니라 0167A0 전용 별도 조회). 즉 킬스위치가 켜져 있으면 NXT
마감(20:00 KST)부터 다음날 개장(08:00 KST)까지 **12시간 동안 매분 키움을
계속 두드리고 있었다** — 그 시간엔 주문 자체가 불가능해 완전히 낭비였다.
`is_nxt_closed`로 감싸 `watch_stop_loss`와 동일한 기준으로 맞췄다 — 청산
로직(§5.55의 EOD 강제청산 등)은 이미 NXT 마감 전(15:20~15:30)에 처리되도록
설계돼 있어 안전성 손실은 없다.

**스캔 결과, 그 밖엔 없음**: `ast` 스캔으로 `clients/`·`collectors/` 전체를
훑었을 때 로거 생성·정규식 컴파일·`get_settings()` 외에 모듈 레벨에서 실제
작업을 하는 코드는 pykrx 하나뿐이었다(yfinance 4곳은 §5.58에서 이미 처리).
`requirements.txt`의 다른 의존성(fastapi/uvicorn/requests/sqlalchemy/asyncpg/
alembic/apscheduler/httpx)은 전부 표준 웹 프레임워크 인프라라 이런 임포트
시점 부작용이 알려진 바 없다.

**폴링 게이트 현황 정리**(재검토 결과, 표로 남겨 다음에 또 헷갈리지 않게):

| 잡 | 주기 | 게이트 | 비고 |
|---|---|---|---|
| `_run_live_refresh`(지수/집계 워밍) | 60초 | `is_nxt_closed`(08:00~20:00) | 안쪽에서 지수 전용은 `is_market_closed`(09:00~15:30)로 한 번 더 좁힘 |
| `_run_live_refresh`(scalp-tracker/positioning-snapshot) | 60초 | 게이트 없음(의도) | 새 외부 호출 없음 — NXT 마감 직후 첫 폴링에 당일 채우기를 완료해야 해서 게이트 밖 유지가 맞다 |
| `_run_live_refresh`(auto_trader.run_auto_trade) | 60초 | **`is_nxt_closed`(신규, §5.59)** | 새 외부 호출(ka10080) 있음 — 이번에 고침 |
| `_run_live_refresh_extra`(value-rank) | 7분 | `is_nxt_closed` | 기존부터 정상 |
| `_run_stock_flow_scan` | 10분 | `is_nxt_closed` | 기존부터 정상 |
| `_run_auto_trade_watch`(watch_stop_loss) | 30초 | `is_nxt_closed` | 기존부터 정상(처음부터 맞게 설계돼 있었음) |
| `_run_nasdaq_futures_morning_job` | 1일 1회(07:50 KST) | 크론 자체가 시각 고정 | §5.56/§5.58로 이미 정리됨 |
| `_run_accumulation_screener_job`(worker) | 1일 1회(20:00 KST) | 크론 자체가 시각 고정 | §5.57 |

즉 "본장(09:00~15:30) 끝나면 최소화"보다 실제로는 이미 대부분 "NXT
확장세션(08:00~20:00) 끝나면 최소화"로 맞춰져 있었다 — 0167A0가 NXT에서도
실제로 거래되는 개별 종목이라(market_hours.py 모듈 docstring의 실측 근거)
그 창을 그대로 쓰는 게 맞고, 이번에 유일하게 빠져 있던 `run_auto_trade`만
고치면 전체가 일관돼진다.

**검증**: `venv/bin/python -m pytest -q` — 902 passed(무관 기존 실패 1건
제외, 신규 게이트 테스트 2개 포함:
`test_run_live_refresh_skips_auto_trader_when_nxt_closed`/
`test_run_live_refresh_calls_auto_trader_when_nxt_open`). `python -c
"import app.main; print('pykrx' in sys.modules, 'yfinance' in sys.modules)"`
→ `False False` 확인. 실 컨테이너 재시작 후 Monitor로 2분 CPU 추적 — 정상
60초/7분 주기 스파이크 외엔 0.25~0.3%로 안정(재시작 후 다시 치솟지 않음).
NXT 개장 중(17:45~17:52 KST) 로그로 `run_auto_trade` 정상 계속 실행 확인
(게이트가 실행 중인 매매를 실수로 막지 않았음을 확인). `stock-worker-1`도
재시작해 정상 기동 확인. 킬스위치/포지션(idle) 재시작 전후 유지 확인.

### Phase 5.60 — 전체종목 스크리너 첫 실행 실측: 예상 90분 → 실제 3.5시간, 원인은 N+1 upsert (2026-08-08)

**계기**: "PC 성능 다시 점검해봐" — 이번엔 Docker 자체는 깨끗했다(backend
0.35%, worker 0%). 대신 어젯밤(8/7) 처음 실행된 §5.57 전체종목 스크리너
배치 로그를 보니 20:35→00:10 KST, **3시간 35분**이 걸려 있었다(설계 시
예상 70~90분의 2.5배 이상). 결과 자체는 정상(3,907/3,907종목 스캔, 14건
매칭)이라 그날 밤엔 못 느꼈지만 다음 배치(18:00 본배치)와 안전 마진이
줄어드는 문제라 원인을 팠다.

**원인**: `routers/stocks.py::_upsert_flow_rows`가 ka10059 응답 행 하나마다
`session.execute()`를 개별 호출했다 — 종목 하나당 최대
`FLOW_BACKFILL_DAYS`(90)일 x 투자자 13종 ≈ 최대 780개의 **개별 DB 왕복**.
이 함수는 원래 종목 상세를 온디맨드로 열 때(§5.50-2) 딱 한 종목만 처리하는
용도라 무해했는데, §5.57의 전체종목 스윕이 이 함수를 3,907번 반복 호출하며
비용이 그대로 곱해졌다. 벤치마크로 직접 재현·확인: 동일한 780행을 개별
execute로 upsert하면 1.557초, 다중값 `INSERT .. ON CONFLICT` 하나로 배치하면
0.172초(**약 9배**) — 3,907종목에 곱하면 이 한 함수만으로 최소 90분 이상
차이가 난다. (참고로 `run_job`이 배치 전체를 커밋 없이 한 트랜잭션으로
묶어 두는 것도 있어, 실제로는 트랜잭션이 커질수록 개별 execute 비용이 더
늘었을 가능성이 있다 — 정확한 기여도는 다음 실행 결과로 확인.)

**조치**: `_upsert_flow_rows`를 다중값 `pg_insert(...).values([...])` 배치
upsert 하나로 바꿨다 — `on_conflict_do_update` 결과(최종 DB 상태)는 완전히
동일하고 왕복 횟수만 준다. 이 함수는 `_ensure_flows_cached`(온디맨드 종목
상세)와 `accumulation_screener`(전체종목 스윕) 둘 다 공유하므로 양쪽 다
같이 빨라진다.

**검증**: `venv/bin/python -m pytest -q` — 902 passed(무관 기존 실패 1건
제외, 동작 변경 없음이라 기존 테스트 그대로 통과). 벤치마크 스크립트로
개별/배치 두 구현을 실제 dev Postgres에 대해 직접 측정해 위 수치(1.557s →
0.172s) 확보. 실 컨테이너 재시작 후 `GET /api/stocks/005930/series?days=90`
호출로 실제 삼성전자 62거래일치 13개 투자자 수급이 정상 반환됨을 확인(응답
자체는 키움 API 호출 포함 5.4초 — 이건 네트워크 호출 비용이지 upsert
비용이 아님). 킬스위치/포지션(idle) 유지 확인. `stock-worker-1`도 재시작.
**다음 평일 20:00 KST 정규 실행에서 실제 단축 폭을 로그로 재확인할
예정**(이번 조치 후 첫 풀스윕이라 사전 추정이 아니라 실측으로 검증).

### Phase 5.61 — 종목별 프로그램매매 추세 요약(연속일수 + 누적 순매수) (2026-08-10)

**계기**: 사용자가 알테오젠(196170) 종목상세에서 프로그램매매 순매수 추이를
보다가 "프로그램이 매수로 보이면 외인이 산 걸로 나온다"는 패턴을 지적했다.
실 데이터로 직접 대조해 확인(11거래일 중 8~9일 프로그램=외국인 방향·규모
거의 일치, `총 순매수 프로그램=키움 ka90013` 재사용) — 한국 시장에서
프로그램매매(알고리즘/DMA)가 외국인 창구 비중이 높다는 시장 구조상 자연스러운
결과다. 이 관계를 매일 확인하는 대신 "추세 지표"(누적 순매수 + 연속
순매수/순매도 일수)로 한눈에 보고 싶다고 확인.

**구현**: `routers/stocks.py::_compute_program_trade_summary`(순수 함수) —
연속일수는 `quant/regime_backtest.py::next_streak`(시장 전체 수급 스트릭에
이미 쓰는 것과 동일한 알고리즘)을 그대로 재사용, 새 판단 로직 없음. 최근
5/10거래일 누적 순매수는 단순 합산(None 제외). `GET /api/stocks/{code}/series`
응답에 `program_trade_summary` 필드로 추가, 프론트
`StockDetailModal.jsx`의 `ProgramTradeSection`에 요약 한 줄로 표시(빨강=순매수/
파랑=순매도, house rule대로 판단·추천 문구 없이 관측값만).

**부수 정리**: 같은 파일의 `_upsert_program_trade_rows`/`_upsert_short_selling_rows`도
§5.60에서 고친 `_upsert_flow_rows`와 동일한 N+1 개별 execute 패턴이라 같이
배치화(동작 동일, 왕복만 감소) — 이 둘은 온디맨드 단일 종목 조회에만 쓰여
지금까지는 체감 영향이 작았지만, 향후 다른 배치가 재사용할 경우를 대비해
미리 정리.

**검증**: `venv/bin/python -m pytest -q` — 911 passed(무관 기존 실패 1건
제외, 신규 단위테스트 9개 포함). 프론트 `npm run build` 정상. 실 컨테이너
재시작 후 `GET /api/stocks/196170/series` 직접 호출로 `program_trade_summary`
필드가 실제 값으로 반환됨을 확인.

### Phase 5.62 — 장마감 후 breadth/flow/fx live가 최대 3일 지난 데이터를 보여주던 버그 수정 (2026-08-10)

**계기**: "장마감 했는데 대시보드 지수를 보면 7일(이전) 정보임 — 상세 정보는
오늘꺼고. 다른곳까지 확인 바람." 실 서버(월요일 15:30 정규장 마감 후 16:47
KST)에 직접 curl로 대조한 결과:

| 엔드포인트 | date | 상태 |
|---|---|---|
| `breadth/live` | 2026-08-07(금, 3일 전) | ❌ |
| `flow/live` | 2026-08-07 | ❌ |
| `fx/live` | 2026-08-07 | ❌ |
| `index-tiles/live` | 2026-08-10(오늘) | ✅ |
| `basis/live` | 2026-08-10 | ✅ |
| `futures-flow/live` | 2026-08-10 | ✅ |

**원인**: `_warm_breadth_live`/`_warm_flow_live`/`_warm_fx_live`(모두
`routers/markets.py`)는 "장 마감이면 무조건 DB 확정치로 응답, 라이브는
아예 재시도 안 함"이었다. DB 확정치는 그날 18:00 KST 배치가 돌아야 채워지므로,
정규장 마감(15:30)~배치(18:00) 사이 + 주말이 낀 월요일에는 최대 사흘 지난
값이 계속 나온다. **`_warm_index_tiles_live`는 이미 2026-08-03에 사용자가
똑같은 패턴("장마감 이후인데 며칠 전 정보가 나온다")을 지적해 고쳐진 전례가
있었는데**(라이브 소스는 정규장 마감 뒤에도 그날 마지막 값을 그대로 유지함을
실측 확인, "DB 확정치 date가 아직 오늘이 아니면 라이브를 한 번 더 시도"),
그 수정이 breadth/flow/fx 세 곳에는 전파되지 않았다.

**조치**: 검증된 동일 패턴을 세 함수에 그대로 적용 — 장 마감이어도 DB
확정치의 `date`가 오늘이 아닌 시장(코스피/코스닥 독립 판단)에 한해 라이브
소스를 한 번 더 시도하고, 실패하면 옛 확정치로 최종 폴백(502 아님, 기존
정책 유지). `_warm_flow_live`는 재시도가 필요한 시장이 있을 때만
`KiwoomClient` 인스턴스 하나를 열어 재사용(이 파일 기존 관례). `fx/live`는
자체 docstring에 이미 "KRX 정규장과 무관한 시장이라 저녁 시간대 과도하게
막힘"이라고 적혀 있던 알려진 한계였는데 같은 조치로 해결됨.

**검증**: `venv/pytest -q` — 920 passed(무관 기존 실패 1건 제외, 세 라우터
테스트 파일에 "확정치가 오늘이면 라이브 재시도 안 함"/"확정치가 옛날이면
재시도"/"재시도도 실패하면 폴백, 502 아님"/"장중 회귀 없음" 케이스 추가).
실 컨테이너 재시작 후 세 엔드포인트 직접 curl 재확인 — `flow/live`/`fx/live`
`date: "2026-08-10"`(오늘)로 정상화, `breadth/live`는 라이브 응답 자체가
원래 date 필드가 없는 스키마(기존 장중 라이브 형태와 동일, 이번 수정과
무관)라 실제 값(코스피 상승697/하락183 등)이 갱신됐는지로 확인 — 정상.

### Phase 5.63 — 수동 매수/매도 버튼 + 테스트가 실계좌에 매도 시도를 낸 사고 발견·수정 (2026-08-11)

**계기**: "자동매매가 지금 급반등을 감지 못하고 있다 — 내가 직접 할 수 있는
버튼을 만들어줘." 이어서 "내가 개입하지만, 자동매매가 감지해서 알아서
매수·매도 하는 것도 유지해야 해"로 요구사항 확정 — 자동 감지 엔진
(`run_auto_trade`/`watch_stop_loss`)은 그대로 두고 그 위에 수동 매수/매도
버튼을 얹는다.

**구현**(`routers/auto_trade.py`에 추가, 자동 엔진 자체는 무변경):
- `POST /api/auto-trade/manual-buy` — 자동 진입(`_handle_idle`)과 동일한
  안전장치를 전부 통과해야 함: ①킬스위치 꺼짐→409(**수동이라고 우회하지
  않음** — 꺼진 채로 진입하면 이후 손절 감시도 같이 꺼진 상태라 무방비
  포지션이 되기 때문), ②이미 보유 중→409, ③예산 가드(`check_entry_budget`,
  누적 25,000원+주문 1건 5만원) 실패→400, ④키움 주문 실패→502(상태 불변,
  `event_type=error` 로그만). 통과 시 `_best_fill_price`/state 전이/
  `entry_foreign_flow_sign` 기록까지 `_handle_idle`과 동일하게 수행,
  `AutoTradeLog`에 `event_type=manual_entry`로 기록.
- `POST /api/auto-trade/manual-sell` — **킬스위치 상태를 확인하지 않는다**
  (매도는 항상 최우선 허용 원칙). status가 holding/trailing 아니면 409.
  통과 시 손절/트레일청산/강제청산이 전부 공유하는 `_execute_sell`을
  재구현 없이 그대로 호출, `event_type=exit_manual`.
- 둘 다 자동 엔진과 동일한 `_position_lock`을 잡아 동시 자동 매매와 경합
  방지. 수동 매수 성공 후에는 그 포지션을 자동 손절/트레일링/EOD강제청산이
  그대로 이어서 관리한다(자동 감지 유지 요구사항 충족).
- 프론트(`AutoTradePage.jsx`): 수동 매수/매도 버튼, 각각 조건 미충족 시
  비활성화+이유 표시, 실거래 확인 대화상자, 색상은 한국 증시 관행(매수=빨강/
  매도=파랑).

**독립 검증 중 발견한 심각한 사고**: 서브에이전트 보고에 "테스트 중 실제
키움 API가 호출된 사고를 발견·수정했다"는 내용이 있어 직접 재현 검증하다가,
**그 수정 이후에도 여전히 남아있던 별개의 실사고 경로**를 발견했다.
`tests/test_auto_trade_router.py`만 단독 실행했더니 `test_get_log_returns_
rows_newest_first`가 실패했는데, 로그 내용이 `"매도 주문 시도 실패
(exit_stop_loss): ... 매도가능수량이 부족합니다"` — **실제 키움 서버에
진짜 매도 주문이 나갔다가 거부된 흔적**이었다.

원인: `test_toggle_on_preserves_existing_holding_position`(이번 작업과 무관한
기존 테스트, PLAN.md §5.54 시절부터 있던 것)이 "킬스위치를 켜도 보유
포지션이 보존되는지" 검증하려고 **실제** `POST /toggle {"enabled": true}`를
호출해 실 배포 엔진이 참조하는 바로 그 싱글턴 `AutoTradeState` 행에
`enabled=True` + `status="holding"` + `entry_price=16000`을 실제로 커밋한다.
이 저장소의 테스트는 전부 실 dev Postgres를 그대로 쓰는데(모킹 없음), 이
DB는 **실 배포된 `stock-backend-1` 컨테이너가 60초/30초 간격으로 계속
폴링하는 바로 그 DB**다 — 그 커밋이 살아있는 찰나의 순간에 운영 중인
`watch_stop_loss`(30초 잡)가 이를 진짜 포지션(당시 실시간가 15,385원, 진입가
16,000원 대비 -3.9%, 절체절명 손절 구간)으로 읽고 **실제 매도 주문을
시도했다.** 다행히 그 순간 실계좌가 0167A0을 0주 보유하고 있어서 키움이
"매도가능수량 부족"으로 거부해 실제 체결/손실은 없었다(실계좌
`get_unfilled_orders()`로 직접 재확인, 미체결 없음). **하지만 계좌가 실제로
포지션을 들고 있었다면 이 테스트를 돌리는 것만으로 진짜 손절 주문이
나갔을 것이다.**

**조치**: 근본적인 아키텍처 수정(테스트 전용 DB 분리 등)은 이번 범위 밖이라,
`tests/test_auto_trade_router.py`/`tests/test_auto_trader_collector.py`의
공통 autouse 픽스처(`_snapshot_and_restore_state`)에 **가드**를 추가했다 —
테스트 시작 전 실제 싱글턴 행의 `enabled`이 `True`면(즉 킬스위치가 실제로
켜져 있으면) `pytest.fail()`로 그 자리에서 크게 실패시키고 테스트 진행 자체를
막는다("조용히 안전하게 처리"가 아니라 "사람이 먼저 눈치채고 끄게 만든다"
쪽을 택함 — 조용히 넘어가면 다음에 또 같은 사고가 날 수 있다). 실제로
킬스위치를 켠 채로 단일 테스트를 실행해 가드가 기대대로 즉시(테스트 본문
실행 전, fixture 단계에서) 실패하는 것을 확인했다.

**향후 규칙(반드시 지킬 것)**: `test_auto_trade_router.py`/
`test_auto_trader_collector.py`를 실행하기 전에는 항상 먼저
`GET /api/auto-trade/state`로 실제 킬스위치가 꺼져 있는지 확인할 것 — 위
가드가 있어도 "몰라서 계속 켜둔 채로 시도하다 매번 실패만 반복"하는 것보다
애초에 끄고 시작하는 게 낫다.

**검증**: 킬스위치를 껐다가(`POST /toggle {"enabled": false}`) `venv/bin/
python -m pytest -q` 전체 실행 — 931 passed(무관 기존 실패 1건 제외, 신규
manual-buy/manual-sell 테스트 19개 포함). 같은 명령을 연속 2회 실행해도
동일 결과(재현성 확인). 프론트 `npm run build`/`npx oxlint` 정상. 실 계좌
`get_unfilled_orders()` 재확인 — 미체결 없음. `auto_trade_log`에서 사고
당시 생성된 잔여 행(id=1698) 직접 삭제로 정리. 최종 확인 시점 실제 상태:
`enabled: false, status: idle`(사용자가 다시 켤지는 직접 판단할 사안이라
그대로 꺼둔 채로 둠).

### Phase 5.64 — basis/live에 만기 D-day 과거평균 대조(`expiry.history`) 추가 (2026-08-13)

**계기**: 오늘(2026-08-13)이 실제 K200 옵션+개별주식선물 월간 만기일(D-0,
8월은 분기월 아니라 네 마녀의 날은 아님)이라 사용자가 이 프로젝트가 이미
가진 것을 확인해봤다 — `basis/live`가 이미 오늘을 `expiry.d_day=0`으로 정확히
잡고 있었고, 과거 35회 만기 사이클의 D-day별 베이시스 평균(§5.42 "만기 수렴
패턴")과 대조하면 오늘 베이시스가 과거보다 꽤 벗어나 있다는 걸 발견했다.
"이 비교를 매번 두 엔드포인트를 수동으로 대조하지 않고 자동으로 보여달라"는
요청으로 시작.

**구현**: `routers/basis.py`에 `_expiry_history(session, d_day,
today_basis_pct)` 추가 — 기존 `quant/expiry_pattern.compute_expiry_pattern`
(재구현 없이 그대로 재사용)에서 오늘과 같은 `d_day`의 point를 찾아
`{cycle_count, mean_basis_pct, median_basis_pct, n, deviation_pct}`를 만든다
(`deviation_pct = 오늘 실측 basis_pct - mean_basis_pct`, 관측값만 — "이례적
이다" 같은 판단 문구 없음, 표본 부족/D-day 불일치 시 `history: None`, 억지로
안 채움). `_warm_basis_live`가 이제 선택적 `session`을 받아(기존 `_warm_fx_
live`류와 동일 관례) 60초 캐시 안에서만 계산(`compute_expiry_pattern`이
`index_ohlcv` 전체를 읽는 무거운 쿼리라 캐시 히트 시엔 재계산 안 함).
`_build_expiry` 자체는 건드리지 않고 `_build_expiry_with_history`를 별도
헬퍼로 분리(`/api/markets/basis`가 `_build_expiry`의 3-key 응답을 정확히
검증하는 기존 테스트가 있어 `history: None`이 그쪽에 새어 들어가면 안 됨).
`collectors/live_refresh.py`의 60초 잡에서 이 호출을 세션이 필요 없던
groups/futures-flow 묶음에서 분리해 세션 블록 안으로 이동.

**검증 중 확인한 것**: 서브에이전트가 테스트를 짜다가 §5.63에서 추가한
"실 킬스위치 켜짐 감지 시 pytest.fail" 가드가 실제로 발동하는 걸 목격했다
(그 시점 실 킬스위치가 다시 켜져 있었음, 이 작업과 무관) — 가드가 의도대로
작동해 `test_auto_trader_collector.py`를 통째로 막아준 덕분에 이번엔 실거래
사고 없이 안전하게 진행됐다(그 실패가 인접 파일의 커넥션 풀을 오염시키는
부수 문제만 있었고, 이건 `_dispose_engine_per_test`를 setup에서도 도는 걸로
고침). 나(메인 세션)도 검증을 위해 직접 킬스위치를 껐다가(`POST /toggle
{"enabled": false}`) 전체 테스트를 통과시킨 뒤, 사용자가 실제로 다시 켜둔
상태(`enabled: true`)로 정확히 복원했다 — §5.63에서 확립한 절차("이 두 파일
실행 전엔 항상 킬스위치 확인") 그대로.

**검증**: `venv/bin/python -m pytest -q`(킬스위치 끈 상태) — 936 passed(무관
기존 실패 1건 제외). 실 컨테이너에서 `curl .../basis/live` 직접 확인 —
`expiry.history.deviation_pct`(0.2124)가 `basis_pct`(0.2786) - `mean_basis_pct`
(0.0662)와 정확히 일치. 킬스위치를 사용자의 원래 값(`enabled: true`)으로
복원 확인, `auto_trade_log` 잔여 행 없음, 실계좌 미체결 없음 재확인.

### Phase 5.65 — 관심 테마 · 대장 종목 미니 트리맵 그리드 추가 (2026-08-13)

**계기**: "tree chart 혹은 heat chart 부분에... 2차전지, 엔터, 방산 이런거처럼
테마 별로 상위 종목만 따로 가지고 있는 차트 하나 더 추가하자, 섹터별로 10개
정도." 기존 업종·테마 트리맵(`GroupTreemap`)은 테마 자체(266개)를 박스로
접어서 보여줄 뿐 "테마 안의 개별 종목"은 보여주지 않는다 — 클릭하면 뜨는
"대장 종목 TOP10" 모달이 유일한 개별 종목 뷰였다. AskUserQuestion으로 확인:
테마 8개 고정(2차전지/반도체/엔터/방산/바이오/AI 등, 추천안 채택) + 레이아웃은
테마별 작은 트리맵을 그리드로 배치(추천안 채택, 기존 컴포넌트 재사용이 쉬움).

**8개 고정 테마**(`group_snapshot` 실데이터에서 정확한 문자열 확인 후 채택):
2차전지 / 반도체 대표주(생산) / 엔터테인먼트 / 방위산업/전쟁 및 테러 /
바이오시밀러(복제 바이오의약품) / 지능형로봇/인공지능(AI) / 조선 /
자동차 대표주.

**구현**:
- `routers/groups.py`에 `GET /api/groups/theme-picks?limit=10` 추가 — 이미
  있던 "트리맵 박스 클릭 → 대장 종목 TOP10" 기능(`_warm_group_name_to_no`
  1일 TTL, `_warm_top_stocks` 5분 TTL)을 재구현 없이 그대로 재사용해 8개
  테마를 한 번에 모아 반환. 테마 하나가 실패해도(이름 매핑 없음/네이버 조회
  실패) 그 테마만 `rows: []`로 두고 나머지 7개는 정상 반환(부분 실패 허용,
  전체 502 없음).
- `GroupTreemap.jsx`에 `fold`(기본 `true`) prop 추가 — 기존 업종/테마
  메인 트리맵은 그대로(회귀 없음), 새 미니 트리맵만 `fold={false}`로 "보합권
  캡션 접기·상승/하락 각 TOP10 박스 제한" 로직을 건너뛰어 이미 10개로 추려진
  종목이 캡션으로 밀려나지 않고 전부 박스로 그려지게 함.
- `DashboardPage.jsx`에 "관심 테마 · 대장 종목" 섹션 추가(업종·테마 트리맵
  바로 아래, 2열 그리드) — 기존 7분 폴링 티어에 얹어 새 setInterval 없이
  재사용, 박스 클릭 시 기존 `openStockModal` 헬퍼로 종목 상세 모달 오픈.

**검증**: 실제 계좌에 보유 포지션이 열려 있는 상태(진입 17,795원)라 이번엔
전체 테스트 스위트를 돌리지 않고 이 기능과 무관한 groups 관련 테스트 4개
파일만 직접 실행 — 25 passed(신규 `test_groups_theme_picks_router.py` 6개
포함, 캐시 공유 검증 포함). `npm run build`/`npx oxlint` 클린(기존 무관
warning 5건 제외). 실 컨테이너에서 `curl .../groups/theme-picks` 직접 확인
— 8개 테마 전부 실데이터 반환(일부 테마는 실제 구성 종목이 10개 미만이라
3~7개만 반환 — 정상, 버그 아님). 확인 후 실계좌 포지션 상태(진입가/주문번호
불변) 그대로 유지됨을 재확인 — 이번 검증은 킬스위치를 전혀 건드리지 않았다.

### Phase 5.66 — 업종·테마 트리맵 드릴인 히트맵 + 코스피/코스닥 상위종목 히트맵 (2026-08-14)

**계기**: §5.65에서 만든 "8개 고정 테마 미니 트리맵 그리드"를 본 사용자
피드백 — "업종 · 테마 강약 이쪽으로 들어 갈 수 있게 하고 heatmap 으로
만들어 보는건 어때? 그리고 코스피, 코스닥 상위 종목이 없어." 즉 (1) 고정
8개 대신 기존 "업종·테마 강약" 메인 트리맵(266개 테마 + 79개 업종 전체)의
아무 박스나 클릭해서 그 구성 종목으로 드릴인하는 방식으로 통합, (2) 드릴인
결과 화면은 트리맵(박스 크기=거래대금)이 아니라 히트맵(균일 크기 격자,
색=등락률)으로, (3) 애초 요청에서 빠졌던 시장 전체(코스피/코스닥) 상위
종목 히트맵 추가. AskUserQuestion으로 확인: §5.65의 고정 8개 그리드는
제거하고 드릴인 하나로 통합, 코스피/코스닥 히트맵은 거래대금 기준 각 20종목.

**구현**:
- §5.65에서 추가한 `CURATED_THEME_NAMES`/`GET /api/groups/theme-picks`
  (`routers/groups.py`), `test_groups_theme_picks_router.py`,
  `fetchGroupThemePicks`(`api.js`), `GroupTreemap.jsx`의 `fold` prop,
  `DashboardPage.jsx`의 "관심 테마 · 대장 종목" 섹션을 전부 되돌림 — 고정
  8개 제한을 없애기 위한 정리.
- `frontend/src/components/StockHeatmap.jsx` 신규 — 균일 크기 CSS grid
  히트맵(recharts 불필요, 순수 CSS). 색상은 `GroupTreemap.jsx`가 export하는
  `colorForChangeRate`/`changeRateMixStrength`를 그대로 import해서 재사용
  (재구현 없음 — 트리맵과 히트맵 간 색 스케일이 항상 일치).
- 메인 "업종·테마 강약" 트리맵 박스 클릭 시 뜨는 모달
  (`DashboardPage.jsx`의 `GroupTopStocksModal`, `MarketPage.jsx`의 신규
  `GroupTopStocksHeatmap`)의 데이터 소스는 기존 `GET /api/groups/top-stocks`
  그대로(새 백엔드 없음), 렌더만 종목 리스트에서 `StockHeatmap`으로 교체.
  `MarketPage.jsx`는 이 트리맵에 `onBoxClick`이 아예 없었어서 이번에 처음
  배선(신규 `groupModal` state) — 클릭 시 히트맵에서 종목 클릭하면 그룹
  모달을 닫고 기존 `StockDetailModal`을 연다.
- "코스피 상위 종목"/"코스닥 상위 종목" 신규 섹션(`DashboardPage.jsx`,
  업종·테마 강약 섹션 근처) — 새 백엔드/새 fetch 없이 기존
  `effectiveValueRank`(`GET /api/markets/value-rank/live` 7분 폴링,
  라이브 실패 시 EOD 폴백)를 기존 `filterRowsByMarket` 헬퍼로 시장별로
  나눈 뒤 거래대금순 상위 20개만 `.slice(0, 20)`으로 잘라 `StockHeatmap`
  두 개로 렌더. 클릭 시 기존 `openStockModal` 재사용.

**검증**: 실계좌 킬스위치 `enabled: true, status: idle`(포지션 없음) 확인 후
`test_auto_trader_collector.py`/`test_auto_trade_router.py` 제외하고
`pytest -q` 실행 — 877 passed(§5.65의 `theme-picks` 테스트 6개 삭제로 감소,
회귀 아님), 무관한 기존 실패 1건 그대로. `npm run build`/`npx oxlint`
클린(기존 무관 warning 5건 제외, `StockHeatmap.jsx` 자체 warning 없음).
실 컨테이너 curl 확인: `/api/groups/theme-picks` 404(정상 제거),
`/api/groups/top-stocks?type=theme&name=2차전지` 정상 응답(회귀 없음),
`/api/markets/value-rank/live`에 `market`/`code`/`change_rate`/`value`
필드 정상 존재. `auto_trade_log` 최근 5건이 전부 이번 검증 이전 실거래
이력(마지막 청산 2026-08-13)뿐임을 재확인 — 검증 과정에서 킬스위치/포지션
상태 변경 없음.

**후속 수정(2026-08-14)**: 사용자가 실제 화면에서 "코스피 상위에 ETF가
있는데 개별종목이 나와야 하는거 아닐까" 지적 — 실데이터로 확인해보니
코스피 거래대금 상위 20종목 중 13개가 KODEX/TIGER류 ETF였다. 다른 표
(`ValueRankTable` 등)는 ETF를 배지로 구분해서 같이 보여주는 게 기존
관례지만, 히트맵 셀은 배지를 넣을 자리가 없어 개별 종목과 ETF가 섞이면
"상위 종목"이 실질적으로 ETF로 채워져 보인다. `is_etf` 행을 걸러낸 뒤
상위 20개를 뽑도록 수정(`DashboardPage.jsx`, 새 백엔드 변경 없음).

### Phase 5.67 — DashboardPage.jsx 리팩토링: 모달/헬퍼 컴포넌트 분리 (2026-08-16)

**계기**: 사용자 "리팩토링 진행해줘" — 대상을 물어보니(AskUserQuestion)
`DashboardPage.jsx`(4933줄, 프런트엔드 최대 파일) 지정.

**구조 분석**: 파일이 뚜렷이 세 구간으로 나뉘어 있었다. (1) 줄 1~548 순수
포맷터 함수 30개 + 페이지 상수 + `StaleDate`/`DiffArrow`/`KpiTile`,
(2) 줄 549~3030 모달 컴포넌트 20개(`CandleModal` 등) + `Top5RowTile`/
`SectorRotationCard`/`Top5Card` — 전부 모듈 최상위 `function` 선언이라
JS 스코프 규칙상 `DashboardPage()`의 로컬 state를 클로저로 참조할 수
없고(grep으로 실사용처 전수 대조해 확인), props와 자체 `fetch`만으로
완결되는 독립형 컴포넌트였다, (3) 줄 3031~4933 `export default function
DashboardPage()` 본체(~1900줄, state/effect/렌더가 얽힌 실제 페이지 로직).
(2)는 기계적으로 안전하게 옮길 수 있는 대상, (3)은 억지로 쪼개면
prop-drilling/context 도입이 필요해 동작이 바뀔 위험이 있어 이번
범위에서 제외(리팩토링이지 재설계가 아님).

**구현**: `frontend/src/components/dashboard/` 신설.
- `shared.jsx`(540줄) — 모달과 본체 양쪽에서 쓰는 포맷터 함수 30개,
  `Intl.NumberFormat` 인스턴스, `StaleDate`/`DiffArrow`/`KpiTile`/
  `Top5RowTile`/`SectorRotationCard`/`Top5Card`, 양쪽 공용 상수.
- 모달 20개를 파일 하나씩(`CandleModal.jsx` ~ `GroupTopStocksModal.jsx`)
  으로 분리, 모달 전용 보조 컴포넌트/상수는 같은 파일에 묶음(예:
  `HynixPositioningModal.jsx`에 `PositioningHitrateTable`도 같이,
  `PaperTradeModal.jsx`에 `formatTradeDateTime`/스타일 상수도 같이).
- `DashboardPage.jsx`: 4933줄 → 2068줄. `DashboardPage()` 함수 본체는
  옮긴 게 하나도 없었으므로(모달 호출부는 원래도 props만 넘기던 자리)
  **한 글자도 안 바뀜** — 상단 import 블록만 옮긴 파일들을 가리키도록
  교체하고, 특정 모달 1개에서만 쓰이던 상수/함수는 그 모달 파일로
  같이 이동.
- Sonnet 서브에이전트에게 정확한 줄 경계 맵(각 함수의 시작 줄 번호)과
  "로직/주석 100% 그대로, 파일만 이동" 제약을 명시해 위임, 완료 후
  직접 재검증.

**검증**: `diff`로 `DashboardPage()` 함수 본체(새 파일 166번째 줄부터
끝까지)가 원본 커밋의 3031~4933번째 줄과 **바이트 단위로 완전히 동일함**을
확인. `CandleModal.jsx`/`PaperTradeModal.jsx` 등 개별 모달 파일도 원본
해당 줄 구간과 diff 대조(공백 줄 하나 차이 외 동일). `npm run build`
클린. `npx oxlint` — 신규 warning은 전부 `shared.jsx`의 `only-export-
components`(포맷터+컴포넌트를 한 파일에서 export하면 나오는 근본적으로
피할 수 없는 힌트, `GroupTreemap.jsx`도 같은 이유로 이미 갖고 있던 패턴)
뿐이고 `no-unused-vars`/`no-undef`는 0건. `git status`로 다른 파일(백엔드/
자동매매)은 전혀 안 건드렸음을 확인. 실 컨테이너(`stock-frontend-1`)
HMR 로그에 신규 파일 21개 전부 에러 없이 반영됨, 프런트엔드 페이지
curl 200 확인. 브라우저상 모달 클릭 동작(캔들/수급/업종·테마 드릴인 등)
정상 여부는 직접 확인 못 해 사용자 확인 요청 — 사용자가 "모달 작동해"로
확인 완료.

### Phase 5.68 — 리소스 낭비 정리: stock_flow 저장 축소 + intraday 캐시 메모리 누수 수정 (2026-08-17)

**계기**: 사용자 "리소스 낭비하거나 최적화 할 부분으로 고민해봐 .. 특히
pooling 최적화, 정보 재사용.. , db 에 담을때 디스플레이용 저장용, 압축해서
담아야 할지." Explore agent 2개(DB 레이어, 애플리케이션 캐싱/폴링 레이어)를
병렬로 조사해 두 가지 명확한 낭비를 확인.

**1) `stock_flow`가 DB 용량의 95%를 차지하며 13종 투자자 분류 전부를
저장하는데 실사용은 3종(개인/외국인/기관계)뿐**: 백엔드 읽기 지점 3곳
(`scalp.py`/`stocks.py`의 flow-percentile/`accumulation_screener.py`)과
프런트(`StockDetailModal.jsx`가 `DEFAULT_INVESTORS`만 순회, 8종 토글인
`EXTRA_INVESTORS`는 별개 테이블(`market_flow`) 기반 `FlowChart.jsx`
전용) 전수 확인 — 나머지 10종을 읽는 코드는 어디에도 없었다. `SectorFlow`
모델이 이미 동일한 이유로 3종만 저장하도록 설계돼 있던 것과 통일.

- `routers/stocks.py`: `STOCK_FLOW_STORED_INVESTORS = frozenset({"개인",
  "외국인", "기관계"})` 추가, 유일한 파싱 지점인 `_parse_ka10059_rows`
  (온디맨드 `_ensure_flows_cached`/`live_refresh.py`의 stock_flow_scan/
  `accumulation_screener.py` 3개 쓰기 경로가 전부 이 함수를 재사용하므로
  한 곳만 고치면 됨)에서 나머지 10종을 emit 시점에 걸러냄.
- 신규 Alembic 마이그레이션(`e36f368f3c93`, 스키마 변경 없이 데이터만)으로
  기존 10종 과거 행 삭제(AskUserQuestion으로 확인: 즉시 삭제 선택 — 어차피
  ka10059가 최근 90일 이전은 재조회 불가라 되돌릴 수 없지만, 한 번도 읽힌
  적 없는 데이터라 손실 위험 없음).
- 삭제 후 `VACUUM FULL stock_flow` 실행(장 시작 전 08:25 KST, 실계좌
  포지션 없음(`status: idle`) 확인 후 진행) — **실측: 1065MB → 117MB**
  (91% 감소, 계획 당시 추정치 ~245MB보다 더 절감됨). 행 수: 13종 x
  403,941행(5,251,233행) → 3종 x 403,941행(1,211,823행).

**2) `routers/stocks.py`의 `_intraday_cache`(종목 분봉 메모리 캐시)가
만료 항목을 지우는 로직이 없어 무한정 증가**: 자동매매/스캘핑이 30~60초
주기로 계속 새 종목을 조회하며 프로세스 생애주기 동안 `(code, interval)`
키가 쌓이기만 하던 문제. 새 스케줄러 잡을 추가하지 않고, 이미
`_intraday_cache_lock`을 쥐고 있는 `_warm_stock_intraday` 안에서 캐시를
쓰는 시점마다 만료된 키를 함께 청소하도록 최소 침습으로 수정.

**검증**: 킬스위치 확인(`enabled: true, status: idle`, 포지션 없음) 후
`test_auto_trader_collector.py`/`test_auto_trade_router.py` 제외
`pytest -q` — 877 passed(§5.66/§5.67과 동일한 무관 기존 실패 1건 그대로),
새로 고친 `test_parse_ka10059_rows_filters_to_3_stored_investors` 포함
통과. 마이그레이션 전후 `SELECT investor, count(*) FROM stock_flow GROUP
BY investor`로 직접 대조(위 실측치). `GET /api/stocks/005930/series`
curl로 flows 필드가 3개 투자자 키만 남고 값은 정상(예: 외국인 순매수
1,338,610천원)임을 확인 — 화면에 실제 보이던 데이터는 그대로. 마이그레이션/
VACUUM 전후로 킬스위치 상태(`updated_at` 불변) 재확인 — 이번 작업이
실계좌에 영향 없었음. `docker logs stock-backend-1`에 신규 에러 없음
(로그에 보인 "매수 주문 실패: 장이 열리지않는 날입니다"는 공휴일에 계속
도는 자동매매 30초 watch 루프가 키움 자체에서 거부된 것 — 이번 변경과
무관한 기존 동작).

### Phase 5.69 — 가상매매기록·본주 페어뷰 제거 (프론트+백엔드 전부) (2026-08-18)

**계기**: 대시보드 "본주 · 레버리지 · 인버스 비교"(PairViewModal, §5.50-2/-3)와
"가상 매매 기록"(PaperTradeModal, §5.51) 두 KPI 타일이 "필요 없어 보인다"는
지적 — `AutoTradePage.jsx`(§5.54, 실계좌 완전자동매매 전용 탭: 킬스위치,
수동 매수/매도, 실거래 로그)가 생기면서 "수동으로 페어 비교해서 진입 타이밍
재기"와 "실전 가기 전 연습 장부" 둘 다 용도가 없어졌다는 취지.
AskUserQuestion으로 확인: 프론트+백엔드 전부 제거(추천안) — PairViewModal
백엔드는 저장 데이터 없는 라이브 조회 전용이라 손실 없고, `paper_trade`
테이블은 실측 확인 결과 삭제 시점 **0행**이라 데이터 손실 없음.

**제거**: `DashboardPage.jsx`(import 2줄, KPI 타일 2개, 모달 디스패치 2줄),
`components/dashboard/PairViewModal.jsx`/`PaperTradeModal.jsx`(파일 삭제),
`api.js`(`fetchPairView`/`createPaperTrade`/`closePaperTrade`/
`deletePaperTrade`/`fetchPaperTrades` + 이제 유일한 호출자를 잃은
`deleteJson` 헬퍼도 같이), `routers/paper_trades.py`(파일 삭제),
`main.py`(라우터 등록 + CORS `allow_methods`의 DELETE도 제거 — 이제 DELETE
쓰는 엔드포인트가 하나도 없음), `routers/markets.py`의 "종목 페어 통합 뷰"
구획 203줄(1960-2162행, `PAIR_SETS`/`_etf_nav_cache`/`positioning_pair_view`
등 — 바로 뒤 나스닥선물 구획은 완전히 독립적이라 그대로 둠), `models.py`의
`PaperTrade` 모델(다른 두 모델 docstring에 남아있던 낡은 교차 참조 문구도
같이 정리). 신규 Alembic 마이그레이션으로 `paper_trade` 테이블 drop(downgrade는
스키마 재생성 가능하도록 완전히 작성 — §5.68의 데이터 삭제 마이그레이션과
달리 이번엔 스키마뿐이라 되돌릴 수 있음).

**테스트**: `test_paper_trades_router.py` 삭제. 나스닥선물과 같은 파일에서
테스트하던 `test_markets_pair_view_and_nasdaq_futures_router.py`는 pair_view
테스트 6개 + 전용 fixture/헬퍼만 제거하고 나스닥선물 테스트 4개는 그대로
유지, 이제 나스닥선물만 다루므로 `test_markets_nasdaq_futures_router.py`로
파일명 변경(git mv). `test_auto_trade_router.py` 등 실계좌 공유 DB를 다루는
민감한 테스트 3개는 `test_paper_trades_router.py`를 "동일 패턴 참고"로
언급하는 주석만 있고 실제 의존은 없어 손대지 않음(최소 침습).

**검증**: 킬스위치 확인(`enabled: true, status: idle`) 후 위 2개 파일
제외 `pytest -q` — 856 passed(삭제한 테스트만큼 감소, §5.66부터 반복된
동일한 무관 기존 실패 1건 그대로), 새 `test_markets_nasdaq_futures_router.py`
4개 단독 실행도 통과. `alembic upgrade head` 후 `\d paper_trade`로 테이블
실제 삭제 확인. `npm run build`/`npx oxlint` 클린(신규 warning 없음, 번들
크기 961KB→949KB로 소폭 감소). `git grep`으로 프론트/백엔드 소스 전체에서
pairView/PairView/paperTrade/PaperTrade/pair_view/paper_trade 잔존 확인 —
남은 건 과거 alembic 마이그레이션 파일(수정 금지 대상)과 auto_trade.py의
무관 주석뿐. 실 컨테이너 curl로 `/api/markets/positioning/pair-view`,
`/api/paper-trades` 둘 다 404 확인, `docker logs stock-backend-1`에 신규
에러 없음.

### Phase 5.70 — 매매일지 노이즈 근본 수정 + 페이지네이션/날짜 필터 (2026-08-18)

**계기**: "자동매매 > 매매일지가 이상해.. 너무 방대하게 정보가 나와.. paging
처리를 하던.. 날짜 조회를 하던 data grid 를 쓰던 해야 할 것 같아." 실 데이터
확인 결과 "이상해 보이는" 진짜 원인은 UI가 아니라 백엔드였다 — 최근 200행
전부가 `event_type: "error"`. 추적: 2026-08-17(광복절 대체공휴일)은 평일이라
`market_hours.is_nxt_closed()`(요일+시각만 보고 공휴일은 모름, 기존 문서화된
한계)가 "열림"으로 판정 → `run_auto_trade`(60초)가 하루 종일 진입 신호를
정상 평가 → 조건 충족마다 실제 매수 주문 제출 → 키움이 "장이 열리지않는
날입니다"로 매번 거부 → 그 실패가 매번 `AutoTradeLog`에 남아 **하루 288건**.
정상 이벤트 몇 건을 노이즈가 통째로 덮어써서 "이상하다"는 인상을 준 것.

**근본 수정**(`collectors/auto_trader.py::run_auto_trade`): 새 홀리데이
달력 없이, 이미 매 폴링 가져오는 1분봉(`_warm_stock_intraday`)의 마지막
봉 날짜를 오늘과 대조하는 가드 추가 — `ka10080`은 공휴일에 조회해도
`parse_minute_chart_rows`(`clients/kiwoom.py`)가 "가장 최근 날짜"만 골라
반환하므로 마지막 실제 거래일 데이터가 그대로 온다, 그 날짜가 오늘과 다르면
킬스위치 꺼짐과 동일하게 신호 평가/주문 시도 자체를 하지 않고 로그도
안 남긴다(`action="stale_data"`, 노이즈 방지 원칙 그대로). `now_kst`와
나란히 `today_str`(선택, 기본 None=실제 오늘)을 주입 가능하게 추가(house
rule). `watch_stop_loss`(손절 감시, 실시간 호가 기반, 포지션 있을 때만
동작)는 범위 밖으로 뒀다 — 당시 실계좌에 포지션이 없었고(재확인 완료),
포지션이 걸린 경로는 "일단 시도, 브로커가 검증"이 더 안전한 기본값이라
스킵 로직을 추가하지 않는 게 낫다는 판단.

**페이지네이션/날짜 필터**: `routers/auto_trade.py`의 `GET /log`에
`offset`/`date`(KST 기준 하루) 추가 + 응답에 `total` 추가, 기본 `limit`을
200→30으로 낮춤. `AutoTradePage.jsx`의 `LogPanel`에 날짜 필터
(`<input type="date">`) + 이전/다음 페이지 버튼 + "N–M / 총 T건" 표시
추가(새 데이터그리드 라이브러리 도입 안 함 — 이 코드베이스 전체가 순수
`<table>` 관례). 15초 자동 새로고침은 유지하되 현재 필터/페이지를 그대로
다시 불러오도록 수정(과거 페이지 보는 중에 최신 페이지로 안 튕기게).

**검증**: 킬스위치 확인 후(`enabled: true, status: idle`) 임시로 꺼서
`test_auto_trader_collector.py`/`test_auto_trade_router.py` 포함 전체
실행 — 63 passed(신규 가드 테스트 2개 + `/log` 날짜/페이지네이션 테스트
2개 포함), 직후 `enabled: true`로 정확히 복원 확인(§5.63/§5.64 절차).
기존 `_patch_signals` 테스트 헬퍼가 봉에 `date` 필드가 없어 새 가드가
모든 기존 테스트를 오탐(stale_data)시킬 뻔했던 것을 미리 발견 —
`bars_date` 기본값을 "실제 오늘"(가드의 기본 동작과 동일하게 계산)로
채워 35개 기존 호출부를 하나도 안 건드리고 해결. 나머지 파일 제외
`pytest -q` — 856 passed(§5.69와 동일, 무관 기존 실패 1건 그대로).
`npm run build`/`npx oxlint` 클린(신규 warning은 다른 페이지들에 이미
있던 것과 동일한 종류의 exhaustive-deps 경고 1건뿐). 실 컨테이너 curl로
`/api/auto-trade/log?limit=5&offset=0`, `?date=2026-08-17` 각각 정상
응답(`total` 필드 포함) 확인, `docker logs stock-backend-1`에 신규
에러 없음.

**후속 발견(이번 수정 범위 밖, 사용자에게 별도 보고)**: 검증 중 오늘
(2026-08-18, 정상 거래일) 실시간으로 `event_type: "error"` 행이 계속
쌓이고 있는 걸 확인 — 사유가 이번에 고친 홀리데이 케이스와 다르다
("매수증거금이 부족합니다. 0주 매수가능", 키움 반환코드 855056). 오늘은
실제 거래일이라 새 가드가 막지 않는 게 정상이고, 이건 계좌 잔고/증거금
문제로 보여 코드 범위 밖이다 — PLAN.md에 남기고 사용자에게 보고만 함.

### Phase 5.71 — 자동매매 안전장치: 미체결 주문 확인 + 매매일지 반복 노이즈 억제 (2026-08-19)

**계기(실사고)**: 사용자가 매매일지를 보고 "900건 이상인데 의미 있는
정보가 맞을까?"(§5.70 후속) 지적하는 도중, "지금 내가 직접 매수 했는데
실거래가 안되고 있어"라는 별도 문제 제기가 들어와 조사하다가 훨씬 심각한
사고를 발견했다: 8/14 15:20 KST EOD 강제청산이 매도 지정가 주문을 제출해
접수(`return_code=0`)까지는 됐지만, 그 사이 가격이 움직여 장마감(15:30)
까지 실제로 체결되지 않은 채 자동 취소됐다. 그런데 `_execute_sell`은
**주문 제출 성공 = 체결 성공**으로 간주해 그 즉시 `AutoTradeState`를
idle로 갱신해버렸다 — 실제로는 그대로 보유 중이던 포지션(1주, 매입가
18,015원)에 **5일간(8/14~8/19) 손절/트레일링 감시가 전혀 작동하지
않았다**. 실계좌를 직접 조회(kt00004/kt00018, 이번에 처음 실호출 확정)해
발견, 상태를 수동으로 `holding`으로 정정하자마자 30초 손절 감시가 즉시
작동해 -5.52% 구간에서 실제로 청산해 실피해를 막았다(체결 확인 완료,
계좌 실측 총자산 25,000원→약 23,042원 — 걱정했던 것만큼 크게 잃은 건
아니었고 대부분 "잃은 게 아니라 5일간 안 팔리고 묶여있던 평가액"이었음).

이 모듈의 기존 docstring이 애초에 "이 전제(주문 접수=체결)가 깨지는
경우에 대한 대응은 이번 범위 밖의 후속 작업"이라고 명시해뒀던 것 — 오늘이
바로 그 후속 작업이 필요해진 시점.

**구현 1 — 미체결 주문 확인**: 새 헬퍼 2개(`_order_still_unfilled`,
`_cancel_unfilled_order_silently`, `collectors/auto_trader.py`) —
`get_unfilled_orders`(ka10075)/`cancel_order`(kt10003) 둘 다 이미 실호출
확정된 조회/취소 TR을 재사용(새 TR 없음). 매수/매도 주문 제출 직후마다
호출해 미체결이면 취소를 시도하고 **상태 전이를 하지 않은 채**(idle↔holding
어느 방향으로도) `buy_unconfirmed`/`sell_unconfirmed` 이벤트로만 로그.
적용 지점 4곳(전부 동일 패턴): `_handle_idle`의 매수 블록(자동 진입),
`_execute_sell`(손절/트레일청산/EOD강제청산/수급반전청산/수동매도 공유
함수), `watch_stop_loss`의 인라인 매도 블록(`_execute_sell`을 안 쓰고
자체 구현이라 별도 적용 필요했음 — 30초 고빈도 손절 감시), `routers/
auto_trade.py`의 `manual_buy_auto_trade`(마찬가지로 자체 구현, 502 +
"체결 미확인" 메시지). 조회 자체가 실패하거나 `ord_no`가 없으면 보수적으로
"미체결"로 취급(확인 안 되면 이전 상태 유지가 항상 더 안전).

**구현 2 — 매매일지 반복 노이즈 억제**: `_log()` 앞단에 in-process 모듈
전역 dict(`_last_log_by_code`, `_intraday_cache` 등 기존 캐시와 동일한
패턴) — 같은 code에 대해 직전 기록과 `(event_type, reason)`이 바이트
단위로 동일하고 5분(`_LOG_DEDUP_WINDOW`) 이내면 새 행을 안 만든다. DB
쿼리 기반 dedup 대신 in-process dict를 쓴 이유: 이 프로젝트 테스트가 전부
실 dev Postgres를 공유해서 DB 쿼리로 하면 다른 테스트/실운영 행과 우연히
겹쳐 오탐 억제될 위험이 있음.

**검증(실계좌 안전 절차, §5.63/§5.64보다 엄격히 적용)**: 구현 도중
실제로 새 포지션이 진입돼(수동 매수, 매입가 17,020원) 보유 중인 상태가
됐다 — `test_auto_trader_collector.py`/`test_auto_trade_router.py`는
`status: holding`인 동안 절대 실행 금지(킬스위치를 끄면 실시간 손절
보호가 사라짐)이므로, 그 두 파일을 제외한 나머지 전체(`pytest -q`)만
먼저 실행해 856 passed 확인, 이후 포지션이 자연 청산될 때까지 대기 —
실제로 30초 후 손절 감시(-0.88%, 리스크 경보로 임시 -0.8% 적용)가
발동해 청산됐고, **이번에 새로 추가한 체결 확인 로직이 정상적으로
"체결 확인됨"(exit_stop_loss, sell_unconfirmed 아님)으로 판정**해
idle로 정확히 복귀함을 실계좌 재조회(kt00018, 보유 0건)로 확인 — 새
안전장치가 실거래에서 첫 실전 검증을 통과함. 이후 `status: idle` 확인
후 킬스위치를 임시로 끄고 두 파일 포함 전체 실행(72 passed, 신규
`_UnfilledBuyClient`/`_UnfilledSellClient` 테스트 더블 관련 버그
1개 발견·수정 — `instances`가 베이스 클래스 `_FakeKiwoomClient`의
클래스 속성이라 서브클래스에 재할당하면 실제 append가 일어나는 리스트와
분리되는 문제, 베이스 클래스 참조로 통일해 해결), 직후 킬스위치를
정확히 원상 복구(`enabled: true`) 확인. 나머지 파일 제외 재실행도
856 passed 그대로(무관 기존 실패 1건). `npm run build`/`npx oxlint`
클린. `docker logs stock-backend-1`에 신규 에러 없음, `_run_auto_trade_watch`
30초 잡이 새 코드로 계속 정상 실행됨을 실시간 확인.

### Phase 5.72 — 오늘의 매크로 브리핑 패널 추가 (2026-08-20)

**계기**: "매크로 상황이라는게 있는데.. 그걸 따로 보기 좋게 말하는게
있나? 물론 우리 정보가 어느정도 준비 되어 잇는거로 알아" — 조사 결과
환율/유가/미국 4대지수/수급쏠림/장세국면(regime)/리스크 경보 데이터는
전부 이미 있었지만 "시황·자금" 섹션에 개별 타일로 흩어져 있고
(`MacroModal`도 차트만 나열, 서술형 요약 없음) 한눈에 "오늘 매크로가
어떤지" 읽히지 않았다. 이미 있던 "오늘의 포지셔닝 재료"
(`HynixPositioningModal.jsx`, §5.50-6/-7 — 여러 기존 API를
`Promise.allSettled`로 병렬 호출해 하나의 읽기 좋은 브리핑 패널로 묶는
패턴)를 추천하자 "만들어봐" 승인.

**구현**: 신규 `frontend/src/components/dashboard/MacroBriefingModal.jsx` —
Hynix 모달과 동일한 자기완결 패턴(마운트 시 병렬 fetch, 하나 실패해도
나머지 구획 유지, house rule §5 관찰 서술 배너). 새 백엔드 없음 — 전부
기존 엔드포인트 재사용: `fetchMacroSeries`(환율/WTI/브렌트/미국 4대지수),
`fetchNasdaqFuturesLive`, `fetchRegime`, `fetchFlowConcentrationIntradayAccumulated`,
`fetchIndexTilesLive`(리스크 경보). 4개 구획(①환율·유가 ②미국증시
③코스피/코스닥 수급쏠림·장세국면 ④리스크경보) — 대시보드 본문에 이미
항상 노출되는 "지금 유입 우세" 카드의 콤보 그리드 상세(스트릭/가속도)는
중복 렌더하지 않고 verdict/reason 한 줄 요약 + "자세한 내용은 본문 카드
참고" 안내만 둔다. `DashboardPage.jsx`에 "오늘의 포지셔닝 재료" 타일
바로 뒤, "시황·자금" 섹션 진입점으로 새 KPI 타일 추가(동일한
STATIC_DATA 분기 관례 — 정적 배포에서는 기존 `macro` 차트 모달로 대체).

**검증**: 백엔드 변경 없음(신규 함수 0개, 전부 기존 재사용) — 회귀 확인
목적으로 자동매매 테스트 2개 제외 `pytest -q` 856 passed(기존 무관 실패
1건 그대로). `npm run build`/`npx oxlint` 클린(새 파일 자체 warning 0건).
실 컨테이너 curl로 5개 재사용 엔드포인트(`/api/macro/series`,
`/api/markets/nasdaq-futures/live`, `/api/markets/regime`,
`/api/markets/flow-concentration/intraday-accumulated`,
`/api/markets/index-tiles/live`) 전부 정상 응답 확인. `docker logs
stock-frontend-1` HMR 정상, 신규 에러 없음. 브라우저상 타일 클릭 → 모달
정상 표시는 사용자 확인 요청.

### Phase 5.73 — 매매일지 기본 보기: 실제 체결된 거래만 (2026-08-21)

**계기**: §5.71에서 5분 이내 완전 동일 반복만 접도록 손봤지만, 사용자가
다시 "정보가 장황하기만 하지 유의미한 정보를 제공한다고 생각하지는
않아"라고 지적 — 실측해보니 `entry_blocked_risk`(리스크 경보로 진입
보류)가 45분~1시간 간격으로 계속 재확인되며 매번 "새 사건"으로 기록돼
§5.71 필터를 피해갔다(942건 중 실제 체결된 거래는 19건뿐). AskUserQuestion
으로 세 가지 간소화 방향(①실제 거래만 기본 표시 ②판단근거 텍스트만 축약
③차단/오류를 아예 별도 로그로 분리) 중 "①실제 거래만 기본 표시(추천)"
채택 — 반복 억제 임계값을 더 손보는 대신, 애초에 "체결된 주문이 있었는가"
기준으로 기본 필터를 건다.

**구현**: `collectors/auto_trader.py`에 `TRADE_EVENT_TYPES` 상수(entry/
manual_entry/exit_stop_loss/exit_trail/exit_eod_forced/exit_flow_reversal/
exit_manual — `trail_activate`는 주문이 안 나가므로 제외) 추가.
`GET /api/auto-trade/log`에 `trades_only`(기본 `true`) 쿼리 파라미터
추가 — 켜져 있으면 위 집합만 필터. `AutoTradePage.jsx`의 `LogPanel`에
"차단·오류 포함" 토글 버튼 추가(기본 꺼짐 = `trades_only=true`), 날짜
필터/페이지네이션과 동일한 관례로 `logShowAll` state가 바뀌면
`logOffset`을 0으로 리셋.

**검증**: 킬스위치 확인(`enabled: true, status: idle`) 후 임시로 꺼서
자동매매 테스트 2개 포함 73 passed(신규 `test_get_log_trades_only_
defaults_to_hiding_non_trade_events` 포함 — 기본 호출은 entry만 보이고
`trades_only=false`라야 entry_blocked_risk/error까지 보이는지 확인),
직후 킬스위치 정확히 원상 복구. 나머지 파일 제외 재실행도 856 passed
(무관 기존 실패 1건 그대로). `npm run build`/`npx oxlint` 클린(구현
중 JSX 주석 텍스트에 `exit_*/manual_*`처럼 우연히 `*/`가 섞여 들어가
빌드가 깨진 걸 발견해 문구를 고쳐 해결). 실 컨테이너 curl로
`/api/auto-trade/log`(파라미터 없음) total 19·`trades_only=false` total
942 확인 — 기본 보기가 실제로 942건을 19건으로 줄임을 실측 확인.
`docker logs stock-frontend-1` 최종 상태 에러 없음.

### Phase 5.74 — 자동매매 전략 일봉 근사 백테스트 (2026-08-24)

**계기**: 사용자가 자동매매 승률을 물어봐서 실거래 로그로 직접 계산 —
11전 3승 8패(27%), 평균 손실(-2.13%)이 평균 수익(+0.48%)의 4배 넘는
나쁜 손익비였다. 코드를 다시 읽다 구조적 의심점 발견: 트레일 청산 기준
(`TRAIL_EXIT_FLOOR_PCT`, +0.5%)이 고점(peak) 대비가 아니라 **진입가
기준 고정값**이라, 트레일링 중 크게 올랐다가 데드크로스 확인이 늦어지면
수익을 거의 다 반납하고도 안 팔릴 수 있는 구조다. 사용자가 "너의
추천은?"이라 물어 "실거래로 바로 파라미터를 바꾸기보다 먼저 백테스트를
만들자"고 제안, 승인받음.

**제약(AskUserQuestion으로 확인)**: 실제 자동매매는 1분봉 기준인데
1분봉 이력은 DB에 저장된 적이 없다(§5.1 원칙 — 온디맨드, 미저장).
`stock_ohlcv`(일봉)만 0167A0 기준 108일치 있어 **일봉 근사로 지금 바로
시작**하기로 함(1분봉 이력 신규 수집은 범위 밖).

**구현**: `quant/auto_trade_backtest.py`(신규, 순수 함수) — 진입/손절/
트레일전환 판정은 라이브가 쓰는 함수(`quant/signals.py`,
`quant/auto_trade_rules.py`, `collectors/auto_trader.py`의 lookback
헬퍼)를 인자 하나도 안 바꾸고 그대로 재사용, 5분/20분 대신 5일/20일
이동평균으로 해석만 다르게 적용. §5.55 안전 규칙(진입시간필터/EOD강제
청산/리스크경보 손절선 축소/수급반전조기청산)은 장중·실시간 개념이라
일봉으로 재현 불가해 제외(§5.54 핵심 규칙만 시뮬레이션, 코드/API
docstring에 명시). `trail_mode="ratchet"`(비교 실험용 대안, 실거래
규칙 아님) — 트레일 청산을 고정 플로어 대신 "고점 대비 반납폭"으로
바꿔 위 구조적 의심점을 직접 검증할 수 있게 함(데드크로스 확인 없이
순수 가격 기준 — 데드크로스는 전환 순간에만 참인 1회성 이벤트라 확인을
요구하면 fixed_floor와 똑같이 늦게 반응해 비교 의미가 없어짐, 구현
중 실제로 이 문제에 부딪혀 발견·수정). `routers/auto_trade.py`에
`GET /backtest?code=&days=&trail_mode=` 추가 — 완전 읽기 전용(주문/
상태 변경 없음, `_position_lock`/`AutoTradeState`/`AutoTradeLog` 전혀
안 건드림).

**검증**: 신규 순수 유닛테스트 6개(`test_auto_trade_backtest.py`) —
합성 일봉으로 진입/손절/거래량스파이크 없으면 진입 안 함 확인, 그리고
핵심 테스트 `test_ratchet_exits_earlier_than_fixed_floor_after_large_
giveback`이 구조적 의심점을 실제로 재현(고점 115까지 오른 뒤 반전하는
시나리오에서 `ratchet`이 `fixed_floor`보다 더 높은 가격에 팔아 수익을
덜 반납함을 확인). 라우터 테스트 4개 — 실 dev DB의 진짜 0167A0
`stock_ohlcv`를 그대로 읽기만 하고 새로 쓰지 않음(공유 테이블 오염
방지), 응답 형태·`trail_mode` 검증만 확인. 킬스위치 확인 후 임시로
꺼서 자동매매 테스트 2개 포함 83 passed, 직후 정확히 원상 복구. 나머지
파일 제외 재실행 862 passed(무관 기존 실패 1건 그대로).

**실제 0167A0 108일치 데이터로 실행한 결과**: `fixed_floor`/`ratchet`
둘 다 **거래 0건**. 원인을 직접 진단(골든크로스/거래량스파이크 각각
발생일 수를 세어봄) — 108일 중 골든크로스(5일/20일 이평 교차, lookback
3일 포함)는 3일뿐, 거래량 스파이크는 29일 있었지만 **이 108일 동안
단 한 번도 같은 날 겹치지 않았다**. 즉 도구 자체는 정상 작동하지만
(단위테스트로 로직 정확성 확인됨), 일봉으로 압축하면 "골든크로스 AND
거래량스파이크"라는 진입 조건의 AND 결합이 너무 희소해 이 표본에서는
전혀 발동하지 않는다 — 이는 그 자체로 관찰치다: 라이브에서 관측되는
잦은 진입 빈도가 상당 부분 1분봉의 노이즈에서 나오는 것이지, 일봉
수준에서 꾸준히 재현되는 패턴은 아닐 수 있다는 뜻이다. 트레일링 청산
구조 문제(ratchet vs fixed_floor)는 합성 데이터로 명확히 재현됐지만,
실제 과거 데이터로 실거래 규칙 자체의 승률 개선 여부를 확인하려면
표본이 더 필요하다(1분봉 이력 수집을 시작하거나, 더 긴 일봉 이력을
기다리거나) — 사용자에게 결과 그대로 보고, 실거래 규칙 변경은 이번
범위에서 하지 않음.

### Phase 5.75 — 0167A0 1분봉 이력 수집 시작 (2026-08-24)

**계기**: §5.74 백테스트가 일봉 근사의 한계(108일 표본, 골든크로스 3일과
거래량스파이크 29일이 한 번도 안 겹침)에 부딪혀 실제 결론을 못 냈다.
사용자가 "1분봉 수집부터 해봐"로 확정 — 라이브와 동일한 1분봉 이력이
쌓여야 진짜 백테스트가 가능해진다.

**구현**: `models.py`에 `StockIntradayBar`(`stock_intraday_bar`, PK
`(code, date, time)`, `StockOhlcv`와 동일한 컬럼 타입 관례) 추가 +
마이그레이션. `collectors/stock_intraday_history.py`(신규) — 새 키움
호출 로직 없이 `routers/stocks.py::_warm_stock_intraday`(ka10080, 이미
인증/파싱/캐싱 다 된 온디맨드 함수)를 그대로 재사용해 그 `bars`를
다중값 INSERT ON CONFLICT 하나로 upsert(§5.60 배치화 원칙). 대상은
자동매매 대상 종목(`quant/auto_trade_rules.TARGET_CODE`, "0167A0")
하나만 — 전종목 확장은 저장 규모가 전혀 다른 별개 결정이라 범위 밖
(§5.68에서 "저장만 되고 안 쓰이는 데이터" 낭비를 이미 겪었음). 새 cron
없이 `collectors/__init__.py::register_all()`에 등록만 해 기존 18:00
KST 본배치에 자연히 편입.

**타이밍 확인**: 구현 중 `GET /api/stocks/0167A0/intraday`로 실제 응답을
직접 확인해보니 ka10080은 **정규장(09:00~15:30)만** 반환하고 NXT
연장세션(20:00까지)은 포함하지 않음(실측: 마지막 봉이 정확히 15:30) —
즉 15:30 이후 아무 때나 수집해도 그날 데이터는 이미 완전하다(NXT 마감
20:00까지 기다릴 필요 없음, "장 마감 이후 실행" 전제를 정규장 마감
기준으로 확정).

**검증**: 킬스위치 무관 변경(자동매매 파일 안 건드림) — 나머지 파일
제외 `pytest -q` 862 passed(무관 기존 실패 1건 그대로, 새 회귀 없음).
`alembic upgrade head`로 테이블 생성 확인. 오늘(2026-08-24, 월요일
정규 거래일) 이미 정규장이 끝난 시각이라 `POST /api/admin/collect/
stock_intraday_history`로 즉시 수동 실행 — **381개 1분봉 upsert 성공**
(`GET /api/admin/status`로 `status: ok, rows: 381` 확인, DB 직접
조회로 `0167A0 2026-08-24 count=381 min=0900 max=1530` 확인 — 09:00
~15:30 정규장 전체 커버). `docker logs stock-backend-1`에 신규 에러
없음. 오늘부터 매일 밤 자동으로 쌓이기 시작 — 표본이 §5.74 백테스트에
쓸 만큼 쌓이면 후속 작업으로 실제 1분봉 백테스트 진행 예정.

### Phase 5.76 — 진입 방식별(자동/수동) 성과 요약 (2026-08-25)

**계기**: 사용자가 직접 매수한 뒤 "내가 직접 한 게 수익률이 더 좋다면
자동매매 프로그램의 존폐 유무가 중요하다"고 물어, 그 자리에서
`AutoTradeLog`를 손으로 짠 SQL로 집계해 답했다(완결 거래 13건 중 자동
진입 10건 승률 30%/평균 -1.00%, 수동 진입 3건 승률 0%/평균 -2.45%).
매번 손으로 확인하기보다 매매일지 화면에 상시 보이게 만들자고 합의 —
신규 저장소 없이 `AutoTradeLog` 집계만으로 구현.

**핵심 설계 문제 — id=1920 처리**: §5.71 실사고(2026-08-14 EOD강제청산이
실제로는 체결 안 됐는데 로그엔 `exit_eod_forced`로 남음)를 그대로 시간순
pairing하면 그 거래가 +0.19% 승리로 잘못 집계되고 5일 뒤 진짜 청산
(8/19 `exit_stop_loss`, -5.52%)은 orphan이 된다. `KNOWN_BAD_LOG_IDS =
frozenset({1920})`로 이 하나만 명시적으로 pairing에서 제외 — 그 사이
새 진입이 없었으므로 8/14 진입이 8/19 진짜 청산과 자연스럽게 짝지어져
실제 경제적 결과가 정확히 복원된다. 일반화된 이상탐지 시스템은 만들지
않음(§5.71로 이미 재발 방지됨, 과설계 금지) — 대신 향후 다른 pairing
실패(orphan 청산/연속 진입)는 `anomalies`에 투명하게 남기고 통계에서
제외하는 일반 로직은 둔다.

**구현**: `quant/auto_trade_performance.py`(신규, 순수 함수) —
`summarize_by_entry_source(rows)`가 ts 오름차순 로그를 훑으며 진입
(`entry`|`manual_entry`) 하나를 열고 다음 청산(`exit_*`)에서 닫는
단순 상태 기계로 거래를 복원, `entry_source`(auto/manual)별로
`{n, win_rate_pct, avg_return_pct, cumulative_return_pct}` 집계.
마지막에 청산 안 된 진입은 `open_position`으로만 반환(완결 통계엔 미포함
— 미실현 손익은 이미 `GET /state`가 제공, 중복 계산 안 함). **판단
문구는 어디에도 없음**(house rule §5) — 숫자만 반환. `routers/
auto_trade.py`에 `GET /api/auto-trade/performance` 추가(완전 읽기
전용, entry/exit류 이벤트만 쿼리해 그대로 위임). 프런트
`AutoTradePage.jsx`에 `PerformancePanel`을 `LogPanel` 위에 추가,
기존 `rateClass`/`rateLabel` 재사용. 로그 전체를 훑는 집계라 기존
15초 폴링에는 얹지 않고 마운트 시 1회 + 수동 매수/매도 직후에만
재조회(`api.js::fetchAutoTradePerformance`).

**검증**: 신규 순수함수 유닛테스트(`tests/test_auto_trade_performance.py`,
DB 무관) 8건 — 자동/수동 분리 집계, orphan 청산/연속 진입이 anomalies로
빠지고 통계 오염 안 함, 보유 중 포지션이 `open_position`으로만 가고
완결 통계 제외, id=1920 제외 전/후 8/14 거래가 정확히 -5.52%대로
복원됨(제외 안 하면 +0.19%로 오집계됨을 합성 데이터로 직접 대조) — 전부
통과. 실행 시점 실계좌에 보유 중 포지션(`status: trailing`)이 있어
`test_auto_trader_collector.py`/`test_auto_trade_router.py` 제외하고
나머지 `pytest -q` 실행 — 870 passed(무관 기존 실패 1건 `test_markets_
positioning_hitrate_router.py`는 이 변경과 무관한 실 DB 데이터 상태
차이, 그대로 존재 확인). `curl localhost:8123/api/auto-trade/
performance`로 실 데이터 직접 대조 — `manual: {n:3, win_rate_pct:0.0,
avg_return_pct:-2.4558}`, `auto: {n:10, win_rate_pct:30.0, avg_return_
pct:-1.0021}`, `anomalies: []`, `open_position`이 현재 보유 중인 수동
진입(entry_price 16320)을 정확히 반영 — 이번 대화에서 손으로 계산한
값과 일치. 새 라우터 테스트(`test_get_performance_*` 2건)는 코드에
추가해 뒀으나 포지션이 열려 있는 동안은 위 안전장치에 따라 실행을
보류, 포지션이 자연스럽게 청산된 뒤 실행 예정. `npm run build`/
`npx oxlint` 클린(기존 경고만, 신규 없음).

### Phase 5.77 — 진짜 1분봉 백테스트 + `daily_reset` 트레일 모드 (2026-08-26)

**계기**: 사용자가 오버나잇 보유(§5.55-2 조건부 허용) 결과를 물어본 뒤,
"지금 트레일청산이 진입가 고정 플로어라 여러 날 보유 시 수익을 거의 다
반납하는 거 아니냐"고 지적 — 실계좌 숫자로 확인(당시 진입가 16,320/고점
17,385/청산바닥 16,401.6, 최대 -5.66%p 반납 가능). "당일 수급 분위기가
크게 작용하니 당일 변동성을 우선해야 한다"는 후속 지적에 AskUserQuestion
으로 구체 설계를 물어 "일별 리셋 트레일링"을 선택.

**설계가 한 번 틀렸다 — 직접 잡아냄**: 처음엔 "매일 giveback 기준 고점을
그날 시가로 통째 교체"하는 방식으로 구현했는데, 합성 데이터로 실제 돌려보니
여러 날에 걸친 완만한 하락에서 오히려 `ratchet`(§5.74, 진입 이후 전체 고점
기준)보다 **더 많이** 반납하는 것으로 나왔다(수학적으로도 확인:
진입 이후 전체 고점은 항상 그날 자체 고점보다 크거나 같으므로, 기준을
매일 더 낮게 갈아 치우면 청산까지 더 멀어질 뿐). AskUserQuestion으로
재확인 후 설계를 "OR 결합"으로 수정 — 처음엔 "같은 0.5% 기준으로 OR
결합"을 제안했는데 이것도 수학적으로 `ratchet`과 완전히 동일함을 직접
계산해 확인(전체 고점 >= 당일 고점이므로 전체 고점 기준 임계값이 항상
더 느슨해 먼저 충족됨) — 다시 한번 AskUserQuestion으로 확인 후 최종
설계: `ratchet` 조건(전체 고점 기준, 느슨한 쪽)은 그대로 두고 더 타이트한
"오늘 자체 고점 기준" 조건(`daily_giveback_pct`, 기본 0.3% — 잠정값,
1분봉 이력이 더 쌓이면 재보정 필요)을 OR로 추가 — `ratchet`보다 절대
늦게 청산될 수 없고, 오늘 자체 고점 기준 급락이 유독 심할 때만 더 빨리
반응한다.

**조사 중 발견한 선행 버그**: §5.75 1분봉 수집기(`stock_intraday_history`)가
`collectors/__init__.py::register_all()`엔 등록돼 있었지만, `stock-worker-1`
로그 전수 확인 결과 **§5.75 커밋(8/24) 이후 스케줄 배치에서 단 한 번도
실행된 적이 없었다**(8/25 18:00 KST 정기배치가 "17 jobs"만 실행 — 18개여야
정상). 원인: `stock-worker-1`은 백엔드(uvicorn `--reload`)와 달리 핫리로드가
없는 단순 장기 실행 프로세스라, 컨테이너가 §5.75 커밋보다 훨씬 전(8/8)부터
떠 있어 새 등록을 반영하지 못했다. `docker restart stock-worker-1`로 해결
(재시작 후 "19 jobs registered" 로그로 확인) — 이후 `POST /api/admin/
collect/stock_intraday_history` 수동 트리거로 8/26 당일치도 즉시 확보(58개,
장중이라 부분치). **8/25 하루치는 영구 손실**(온디맨드 조회라 과거 날짜
재수집 불가, `_warm_stock_intraday`에 날짜 파라미터 없음) — 8/24(381개,
§5.75 검증 때 수동 수집) + 8/26(58개, 부분) + 이후 매일 밤 자동 적재로
계속 쌓인다.

**구현**: `quant/auto_trade_intraday_backtest.py`(신규, 순수 함수) —
`run_intraday_backtest(bars, trail_mode="fixed_floor"|"ratchet"|
"daily_reset", ratchet_giveback_pct=0.5, daily_giveback_pct=0.3)`. §5.74와
동일한 재사용 원칙(`moving_average_cross`/`volume_spike` 기본 5/20 인자를
그대로 씀 — 일봉 근사 땐 "5일/20일"이라는 왜곡이 있었는데 1분봉에선 원래
의도인 "5분/20분"이 정확히 맞아떨어짐, `auto_trade_rules.py`의 순수 판정
함수, `collectors/auto_trader.py`의 lookback 헬퍼 인자 하나도 안 바꿈,
`_summarize`는 `auto_trade_backtest.py`에서 그대로 import). 범위는 여전히
§5.54 핵심 규칙만 — §5.55 안전규칙(EOD강제청산 등)은 1분봉이라 흉내낼 수는
있지만 트레일 설계 비교가 뒤섞이는 걸 막으려고 의도적으로 제외(§5.74와
동일한 판단). `routers/auto_trade.py`에 `GET /api/auto-trade/
intraday-backtest?code=&days=(1~180)&trail_mode=` 추가 — `StockIntradayBar`
를 `(date, time)` 순으로 조회해 그대로 위임, 완전 읽기전용.

**검증**: 신규 순수함수 유닛테스트(`tests/test_auto_trade_intraday_backtest.py`)
8건 — 진입/손절 분봉 이식, `daily_reset`이 하루 안에서도 타이트한 당일
조건 덕에 `ratchet`보다 먼저(114.6 vs 114.4) 청산되는 것 직접 확인,
오버나잇 반전 시나리오에서 `ratchet`/`daily_reset`은 peak 근처(+18.8%)에서
청산하는데 `fixed_floor`는 트레일청산을 놓치고 결국 손절(-1.98%)까지
밀리는 것 확인(§5.74가 이미 보인 구조적 문제의 1분봉 재확인), `daily_reset`
이 `ratchet`보다 절대 늦게 청산되지 않음(OR 결합 속성) 확인 — 전부 통과.
실행 시점 실계좌에 보유 중 포지션(`status: trailing`)이 있어
`test_auto_trader_collector.py`/`test_auto_trade_router.py` 제외하고
나머지 `pytest -q` 실행 — 878 passed(무관 기존 실패 1건 `test_markets_
positioning_hitrate_router.py` 그대로 존재 확인, 이번 변경과 무관). 새
라우터 테스트(`test_get_intraday_backtest_*` 4건)는 코드에 추가해 뒀으나
포지션이 열려 있는 동안은 실행 보류(§5.76과 동일 절차). `curl localhost:
8123/api/auto-trade/intraday-backtest?days=180&trail_mode=fixed_floor`로
실 데이터 직접 확인 — 439개 봉(8/24+8/26 합계)으로 이미 거래 1건 산출
(§5.74 일봉 버전은 108일 표본으로도 거래 0건이었던 것과 대조 — 1분봉이
실제로 의미 있는 백테스트를 가능하게 함을 확인), `daily_reset`은 같은
데이터에서 거래 2건(승률 50%)으로 다른 결과 산출. `trail_mode=bogus`
400 확인.

**하지 않은 것 / 남은 것**: 라이브 규칙(`auto_trade_rules.py`,
`collectors/auto_trader.py`, `AutoTradeState`)은 건드리지 않음 —
`daily_reset`을 실거래에 적용하는 건 별도 결정(데이터 더 쌓인 뒤 재검증 +
포지션 없을 때). 프런트 UI 없음(`/backtest`와 동일하게 curl 전용 유지).
`daily_giveback_pct` 기본값(0.3%)은 잠정치 — 1분봉 이력이 더 쌓이면
재보정 필요.

### Phase 5.78 — 주문 체결확인을 실보유수량 기준으로 교체 (§5.71 재발 방지, 2026-08-26)

**계기**: 사용자가 직접 매도(09:31 KST)한 지 7분 뒤 자동매매가 골든크로스+
거래량스파이크로 재진입(09:38 KST, 17,430원)했는데, 실제로는 매수가
체결되지 않았다(직전 매도 대금이 아직 결제 전이라 가용 현금 부족으로
거부됐을 가능성 — 추정). 그런데도 `AutoTradeState`는 `status=holding`
으로 정상 전이됐고, 이후 36분간 손절/수급반전조기청산/실시간호가감시
등 여러 매도 시도가 전부 "매도가능수량 부족, 0주 매도가능"으로 실패하며
재시도만 반복했다. 사용자가 키움 HTS로 실계좌를 직접 확인해 실보유 0주를
확인 — `AutoTradeState`를 idle로, entry_* 필드를 전부 null로 수동 정정해
응급 조치(감사로그 id=3171)를 먼저 완료한 뒤 근본 원인을 조사했다.

**근본 원인**: `_order_still_unfilled`(§5.71에서 추가)가 `get_unfilled_
orders`(ka10075, **미체결** 주문 목록)에 방금 낸 주문번호가 "없으면"
체결된 것으로 간주했다. 그런데 주문은 체결돼서 그 목록에서 빠질 수도
있지만 거부/취소돼서 빠질 수도 있다 — 그 함수는 이 둘을 구분하지
못했다. 이 함수는 매수/매도 양쪽 다 쓰였다(호출부 4곳: 자동 매수 진입,
`_execute_sell` 공용 매도, `watch_stop_loss`의 30초 실시간호가 매도,
`routers/auto_trade.py`의 수동 매수) — 같은 결함이 매도 쪽에서
재현되면 §5.71 원래 사고(실제로는 보유 중인데 상태가 idle로 넘어가
손절 감시가 꺼짐)가 그대로 재발할 수 있었다. 이번 사고는 그 반대
방향(실제 idle인데 상태가 holding)이었을 뿐, 근본 결함은 방향과
무관하게 열려 있었다.

**구현**: `clients/kiwoom.py`에 `get_account_holdings_qty(code)`(kt00018,
계좌평가잔고내역요청) 추가 — 2026-08-26 읽기전용 실호출로 URL/최상위
필드(`acnt_evlt_remn_indv_tot`)까지 확인(보유 0종목이라 빈 배열로 옴 —
이 사고를 그대로 재현/검증하는 조건). 배열 원소의 개별 필드명(`stk_cd`/
`rmnd_qty`)은 실제 보유가 없어 실측하지 못해 추정치로 남겨 뒀다 —
그래서 방어적으로 설계: 빈 배열/해당 종목 못 찾음 → 확실히 0(실측
확인됨), 종목은 찾았는데 수량 필드를 못 읽으면 조용히 틀린 숫자 대신
`ValueError`(호출부가 "미확인"으로 안전 처리). `collectors/auto_trader.py`
의 `_order_still_unfilled`를 `_confirm_holdings_qty(client, code,
expected_qty)`로 교체(추론 대신 직접 조회 — 매수 후 기대값 `TARGET_QTY`,
매도 후 기대값 0) — 4개 호출부 전부 교체, "확인 안 되면 이전 상태 유지"
보수적 철학은 그대로 유지.

**검증**: `test_kiwoom_client.py`에 `get_account_holdings_qty` 신규
테스트 5건(요청 형태, 빈 배열=0, 종목 찾음, 종목 못 찾음=0, 필드명 추정
틀림→ValueError) 추가. `test_auto_trader_collector.py`의 기존 미체결
시나리오 테스트(매수측/매도측/watch_stop_loss측)를 "응답은 성공했지만
실보유수량은 그대로"인 상황(`_RejectedButAcceptedBuyClient`/
`_RejectedButAcceptedSellClient`)으로 교체 — 오늘 실사고를 정확히
재현하는 형태로 강화됐다(예전 버전은 "미체결 목록에 남아있음"만
흉내냈지 "거부돼서 목록에서 아예 사라짐"은 재현 못 했음). `test_auto_
trade_router.py`의 수동매수/매도 관련 테스트도 동일하게 교체. 실행 전
`GET /api/auto-trade/state` 확인 — `enabled=true, status=idle`이라
절차대로 킬스위치를 잠시 껐다(`POST /toggle {"enabled": false}`) 두 파일
포함 전체 테스트 실행(119 passed) 후 즉시 원래 값으로 복원(`enabled=true`,
상태 조회로 정확히 원복 확인). 나머지 전체 `pytest -q` 883 passed(무관
기존 실패 1건 그대로).

**하지 않은 것**: 라이브 규칙(진입/청산 신호)은 무관, 전혀 손대지 않음.
이번 사고의 응급 조치(AutoTradeState 정정)는 조사 착수 전에 이미 완료.
`get_account_holdings_qty`의 개별 필드명은 여전히 실측 미확정 — 다음에
실제 보유 중일 때 `acnt_evlt_remn_indv_tot` 원소 하나를 로그로 남겨
확정할 것.

### Phase 5.79 — kt00018 stk_cd "A" 접두사 누락 수정 (§5.78 당일 재발, 2026-08-27)

**계기**: §5.78 배포 당일, 사용자가 대시보드에서 수동 매수(01:39:26 UTC,
지정가 17,605원, 1주)를 실행했는데 "체결 미확인"으로 502 응답을 받았다.
사용자가 "자동매매 진입했는데 모니터링 안 하는 거 같아, 버그 있어"라고
지적 — `AutoTradeLog`엔 `buy_unconfirmed`만 있고 `entry`/`manual_entry`가
없어(§5.78이 만든 새 판정 경로가 "미확인"으로 결론냈다는 뜻) 조사에 착수,
`GET /api/auto-trade/state`도 `status=idle`로 실보유 포지션이 전혀 감시되고
있지 않음을 확인했다.

**근본 원인**: `get_account_holdings_qty`(kt00018, §5.78에서 신규 추가)가
`stk_cd`를 응답 그대로("0167A0"과 정확히 일치해야 매치) 비교했는데, 실제
계좌를 직접 조회(kt00018 읽기전용 실호출, 안전)해보니 이 종목이 실제로
1주 체결돼 있었고(`rmnd_qty="000000000000001"`, `pur_pric=17605` — 정확히
그 수동 매수 그대로) **`stk_cd` 값이 `"A0167A0"`**(종목코드 앞에 "A" 접두사)
로 왔다. §5.78 도입 당시 이 필드명 자체("`stk_cd`/`rmnd_qty` 추정")는
계좌가 무보유라 실측 못 하고 "미확정"으로 남겨 뒀는데(모듈 docstring 참고),
그 미확정이 바로 이 접두사 문제였다 — 정확히 일치 비교라 "0167A0"을 못 찾고
0으로 오판, `_confirm_holdings_qty`가 "미확인"으로 결론 내려 실제 체결된
매수가 취소 시도됐고(원 주문은 이미 체결이라 취소는 무해하게 실패) status는
idle로 남아 **약 30분간 실보유 포지션이 완전히 무감시 상태**였다.

**응급 조치**: `AutoTradeState`를 실제 체결 내역대로 정정(status=holding,
entry_price=17605, entry_qty=1, entry_at=매수 체결 시각) — 즉시 `GET /state`
로 감시 재개(가격 갱신) 확인, 이후 `_run_auto_trade_watch`(30초 간격) 로그로
계속 정상 실행되는 것 확인.

**근본 수정**: `get_account_holdings_qty`에서 `stk_cd`의 선행 "A" 한 글자를
벗기고 비교하도록 정규화(`raw_stk_cd[1:] if raw_stk_cd.startswith("A") else
raw_stk_cd`) — `rmnd_qty` 필드명 자체는 맞았다(실측 확정). 이번엔 실제
보유 상태로 실호출했으므로 필드 전체를 실측 확정(모듈 docstring 갱신,
"미확정" 문구 제거).

**검증**: `test_kiwoom_client.py`에 "A" 접두사 재현 회귀 테스트 추가 +
오늘 캡처한 실제 응답 전체를 그대로 고정한 회귀 테스트(`test_get_account_
holdings_qty_matches_real_captured_response`) 추가 — 37 passed. 실행 시점
실계좌에 보유 중 포지션이 있어(`status: holding`, 이번 사고의 그 포지션)
`test_auto_trader_collector.py`/`test_auto_trade_router.py`는 절차대로
제외(이번엔 status가 holding이라 킬스위치 토글도 불가 — §5.71/§5.78 규칙
그대로 완전 제외만 가능), 나머지 `pytest -q` 884 passed(무관 기존 실패
1건 그대로).

**교훈**: §5.78에서 "필드명 실측 미확정"을 알고도 방어적 설계(빈 배열/
못 찾음=0, 파싱 실패=예외)로 넘어갔는데, 그 방어가 정확히 "확인 실패 시
안전하게 미확인 취급"이라는 기존 철학과 결합해 **거짓 음성(진짜 체결을
미확인으로 오판)** 방향으로 조용히 실패했다 — 반대 방향(거짓 양성, §5.78이
고친 문제)은 로그에 명확히 남지만 거짓 음성은 "그냥 아무 일도 안 일어남"
으로 보여 더 늦게 발견됐다(사용자가 직접 알아채야 했음). 다음에 실측
미확정 필드가 남아있는 채로 배포할 땐, 가능하면 배포 직후 짧은 시간 안에
실제 케이스로 검증을 마치는 쪽이 안전하다.

### Phase 5.80 — 전일 대비 수급 소화 체크리스트 (범용 종목, 2026-08-27)

**계기**: 사용자가 알테오젠 신주 상장 관련 유튜브 링크(youtu.be/Lp4-1yLVZ6U)
를 주며 "영상 내용 보고 알테오젠 분석해보자"고 요청 — WebFetch로는 YouTube
페이지가 JS 렌더링이라 제목만 나오고 실제 내용을 못 가져와서, `yt-dlp
--write-auto-sub`로 한국어 자막을 직접 받아 실제 내용을 확인했다. 영상 핵심은
"신주 상장 이틀째, 어제 버틴 가격이 진짜 매수세로 만들어졌는지 오늘 확인하는
체크리스트"(고정 수치 규칙 아님) — 이걸 대화 중 알테오젠 실데이터(자체
`/series`, `/volume-profile-history`, 셀트리온/삼성바이오로직스/리가켐바이오
비교)로 수동 검증한 뒤, 사용자가 "이걸 참고해서 전략을 만들어보자"고 제안.
AskUserQuestion으로 범위 확정: 실거래 없는 분석 도구, 임의 종목코드로 범용화
(신주 상장에 국한하지 않고 "전일 대비 오늘 수급 소화 여부"로 일반화).

**구현**: `quant/supply_absorption_checklist.py`(신규, 순수 함수) —
`evaluate_supply_absorption(prices, flows, peer_changes=None, market_is_open=False)`.
새 TR·저장소 없이 전부 기존 자산 재사용: `routers/stocks.py::_ensure_candles_
cached`+`get_stock_series_from_db`(일봉), `_ensure_flows_cached`+`_read_flows`
(투자자별 수급) — `/series`가 이미 쓰는 그대로. 4개 체크: (1) 어제 고가 돌파
+유지 여부, (2) 어제 종가 부근 공방(오늘 저가~고가가 어제 종가를 가로질렀는지),
(3) 거래량-저가 4분면(영상이 설명한 "매도세 약화"/"물량 부담 지속"/"매수세
실종 우려"/"강한 매수세 유입" 라벨 그대로, 관찰 서술일 뿐 단정 아님), (4)
투자자별(외국인/기관계 우선) 연속 같은 방향 매매일수(streak). `peer_codes`
쿼리파라미터로 비교 종목을 직접 넘기면 오늘 등락률 동반 여부도 서술.
**오전/오후 수급 분리는 만들지 않음** — `intraday_investor_trading`
(ka10063)의 투자자구분 코드 의미가 미확정이라, 신뢰 못 할 숫자를 조용히
계산하느니 응답 `limitations` 필드에 "확인 불가"를 명시(이번 대화에서
사용자에게 그렇게 정직하게 답했던 태도 그대로 코드에 반영). **업종 동반
자동판별도 안 함** — `GroupSnapshot`엔 업종 집계치만 있고 종목 멤버십 매핑이
없어(구성종목 DB 없음), `peer_codes` 수동 입력으로 대체. 라우터: `GET
/api/stocks/{code}/supply-absorption-checklist?days=&peer_codes=` 추가,
완전 읽기전용.

**검증**: 신규 순수함수 유닛테스트(`tests/test_supply_absorption_checklist.py`)
16건 — 고점 돌파/가짜 돌파/미돌파, 4분면 4가지 전부, 오늘 거래량 partial
플래그(장중/장마감 분기), 투자자 streak 계산(방향 전환 시 끊김 포함), peer
비교 3가지, insufficient_data(2일 미만) — 전부 통과. 라우터 테스트
(`tests/test_stocks_router.py`) 2건(기존 `/series`/`/volume-profile-history`
테스트와 동일한 관례 — naver_index/KiwoomClient monkeypatch, 실 DB 세션,
응답 형태만 확인) 추가 — 46 passed(기존 회귀 없음). 나머지 전체 `pytest -q`
902 passed(무관 기존 실패 1건 그대로). 실 curl로 `GET /api/stocks/196170/
supply-absorption-checklist?peer_codes=068270,207940,141080` 호출 — 대화
중 손으로 확인했던 값(어제 고가 320,000 미돌파, 거래량↓저가↑="매도세 약화",
외국인 연속 순매수, peer 중 리가켐바이오만 강세)과 실제 응답이 일치함을
확인(시간이 흘러 가격 자체는 소폭 갱신됨 — 실시간 데이터라 정상).

**하지 않은 것**: 자동매매 연결 없음(순수 관찰 도구). 프런트 UI 없음
(`/backtest`류와 동일하게 curl 전용으로 시작 — 필요하면 다음에 추가).

### Phase 5.81 — 공매도 잔고 추이(숏커버링 감지) 도구 (2026-08-29)

**계기**: 사용자가 또 다른 유튜브 영상(youtu.be/cqY8ajo6T-I, yt-dlp로 자막
확보해 실제 내용 확인)을 공유 — "자사주 매입 잔여 실탄 vs 공매도 잔고 추이,
누가 방어/공격 중인지"를 분석하는 방식이었으나, 영상 자체는 특정 종목
홍보 + 유료 텔레그램 리딩방 가입 유도(전화번호로 "시초가" 문자 보내라는
전형적 패턴)로 끝나는 콘텐츠였다 — 이 부분은 신뢰도 낮음을 사용자에게
먼저 명확히 알리고, "채널 홍보는 배제하고 분석 방식만 취득하자"는 사용자
요청에 따라 방법론만 분리했다. 두 다리 중 자사주 매입 공시는 DART 연동
(신규 API 키 발급 필요)이 필요해 AskUserQuestion으로 확인 후 이번 범위
에서 제외, 이미 데이터가 있는 공매도 잔고 추이만 먼저 구현.

**구현**: `quant/short_balance_trend.py`(신규, 순수 함수) —
`evaluate_short_balance_trend(balance_history)`. 새 TR·저장소 없이 기존
`routers/stocks.py::_ensure_short_selling_cached`+`_read_short_selling`
(`ShortSellingStock.balance_qty`, KRX 정보데이터시스템, `/series`가 이미
쓰는 그대로)만 재사용. **중요한 제약**: 순보유잔고는 "보고의무 발생
종목만 T+2 지연으로 채워지고 그 외엔 NULL"(기존 모델 docstring에 이미
명시돼 있던 제약) — 유효 데이터 2개 미만이면 `insufficient_data`로 정직한
실패(대부분 종목에서 정상 응답). 방향/연속일수(streak), 조회 구간 내
peak 대비 며칠·몇 % 줄었는지(`days_since_peak`/`pct_off_peak`), 이를
조합한 관찰 라벨(`phase`) 3가지 — "공매도 잔고 확대 중"/"공매도 잔고
감소 중(숏커버링 국면일 수 있음)"/"방향 불분명" — 영상이 쓴 "숏커버링"
용어는 서술에만 쓰고 판단 문구는 없음(house rule §5). 라우터: `GET
/api/stocks/{code}/short-balance-trend?days=` 추가, 완전 읽기전용.

**검증**: 신규 순수함수 유닛테스트(`tests/test_short_balance_trend.py`)
10건 — None 섞인 sparse 데이터 스킵, 상승/하락 방향, peak 이후 감소폭
계산, 소폭 감소는 "국면"이라고 과장하지 않음, 방향 전환 시 streak 끊김,
insufficient_data 케이스들 — 전부 통과. 라우터 테스트 2건(`test_stocks_
router.py`, 기존 관례와 동일 — krx_short_selling monkeypatch, 실 DB 세션,
응답 형태만 확인). 나머지 전체 `pytest -q` 914 passed(무관 기존 실패
1건 그대로). 실 curl로 `GET /api/stocks/196170/short-balance-trend` 확인
— T+2 지연이 실제로 보임(`today_date`가 오늘이 아니라 8/25로 나옴, 문서화된
그대로), peak(8/12) 대비 -12.34%, streak=1이라 "방향 불분명"으로 과장 없이
정직하게 응답.

**하지 않은 것**: 자사주 매입 공시(DART)는 범위 밖 — 사용자가 API 키
발급받으면 후속 작업. 자동매매 연결 없음, 프런트 UI 없음(curl 전용).

### Phase 5.82 — 매도 확인 지연으로 인한 상태 불일치 수정 + 수동 동기화 버튼 (2026-09-07)

**계기**: 사용자가 대시보드를 보고 "지금 보유하고 있는 게 없는데 자동매매는
보유한 것처럼 되어 있다"고 지적. 조사 결과 9/4 09:21 KST 수동 매도가 실제로는
체결됐지만(키움 실계좌 kt00018 재조회로 0주 확인, 이후 EOD 강제청산·재수동
매도 시도가 전부 "매도가능수량 0"으로 실패한 로그가 뒷받침), 매도 직후
`_confirm_holdings_qty`가 그 찰나에 kt00018 스냅샷이 아직 안 따라와 "미확인"
으로 오판해 `AutoTradeState`가 `trailing`에 그대로 멈춰 있었던 것으로 확인.
전체 로그(`/performance` pairing, anomalies=[])를 다시 훑어 다른 놓친 매매는
없음을 확인했으나, 정확히 반대 방향(매수는 체결됐는데 상태는 idle)의 같은
버그가 2026-08-27에도 한 번 있었고(log id 3233→3234, 그때는 사용자가 직접
발견해 수동 정정) — 이번이 두 번째 발생. 즉시 조치로 DB `AutoTradeState`를
`idle`로 수동 정정(스크립트로, `AutoTradeLog`에 사유 기록)한 뒤, 재발방지
방안을 사용자와 논의해 "①`_confirm_holdings_qty` 재시도 추가 + ②수동
동기화 버튼" 조합으로 확정.

**구현 1 — `_confirm_holdings_qty` 재시도**(`collectors/auto_trader.py`):
첫 조회가 불일치하면 즉시 미확인으로 단정하지 않고 `_CONFIRM_HOLDINGS_
RETRY_DELAYS_SEC`(1초, 1초) 간격으로 최대 2회 더 조회 — 불일치 없으면
추가 호출 0회, kt00018은 TR별 독립 토큰버킷(1req/s)이라 불일치 시에도
부담 무시할 수준. 렉이 이보다 길면(과거 두 사고 모두 정확한 지연 시간은
불명) 여전히 못 잡을 수 있어 아래 수동 동기화로 보완.

**구현 2 — `POST /api/auto-trade/sync`**(`routers/auto_trade.py`, 신규,
`_position_lock` 사용): DB status와 실계좌 보유수량(kt00018)을 직접 비교.
일치하면 무변경. 실보유 0인데 DB가 보유 중(9/4 방향)이면 항상 안전하게
idle로 자동 정정(진입가를 이미 알고 있으므로). 실보유가 있는데 DB가
idle(8/27 방향, 더 위험한 쪽)이면 kt00018 새 필드를 추측하지 않고(이
TR은 이미 §5.78/§5.79에서 두 번 실측 오판이 있었던 곳) 우리 로그의 가장
최근 `entry`/`manual_entry`/`buy_unconfirmed` 가격으로만 백필, 참고할
로그가 없거나 그 외 애매한 조합(이미 holding/trailing인데 실보유가 0도
기대수량도 아님)이면 자동 정정을 포기하고 409로 사람에게 넘김(틀린
진입가를 지어내는 것보다 안전). 매도와 동일한 이유로 킬스위치 상태와
무관하게 항상 허용. 프런트: `ManualTradeButtons` 바로 아래 "동기화"
버튼(`SyncButton`, `AutoTradePage.jsx`) — 새 주문 없이 조회·정정만 하므로
확인 대화상자 없이 바로 실행, 결과(정정 여부/사유)를 인라인으로 표시.

**검증**: `tests/test_auto_trader_collector.py`의 기존 미확인 케이스 4건에
재시도 지연을 0으로 몽키패치해 속도 유지하며 그대로 통과 확인(50 passed).
`tests/test_auto_trade_router.py`에 `/sync` 신규 테스트 9건 추가 — 무변경
케이스(idle/holding 각각), 9/4 방향 자동 정정, 8/27 방향 백필 정정, 백필
근거 로그 없을 때 409, 애매한 수량 조합일 때 409, 잔고조회 실패 시 502(상태
불변), 킬스위치 꺼져 있어도 동작 — 전부 통과(41 passed). 전체 `pytest -q`
1005 passed(무관 기존 실패 1건 그대로, §5.76 이후와 동일). 실 배포 컨테이너
킬스위치를 테스트 시작 전 끄고 끝난 뒤 즉시 원상복구(끄기/켜기 상태 확인
완료), 이 과정에서 DB 상태를 idle로 정정한 것도 실제 `curl`로 확인.

**하지 않은 것**: 주기적 자동 재점검(폴링에 얹어 상시 비교)은 사용자가
명시적으로 거절 — 사람이 필요할 때 누르는 수동 버튼만 추가.

### Phase 5.83 — 트레일 청산을 ratchet 방식(고점 기준)으로 교체 (2026-09-09)

**계기**: 사용자가 "수동 매수 후 자동매매가 손절/익절한 경우 성과를 누구
공으로 잡아야 하냐"고 물어 `/performance`(§5.76)를 진입×청산 방식 4분할로
다시 뜯어봤다. 실거래 26건을 청산 이유별로 쪼개보니 `exit_stop_loss`가
15건(전체 손실 -25.38%의 거의 전부)인 반면 `exit_trail`(트레일 청산, dead
cross AND 진입가+0.5% 이하)은 5주 동안 **딱 1번**만 발동했다 — 트레일
진입(+1%) 후 반전되면 이 조건을 거의 못 맞고 그대로 `STOP_LOSS_PCT`
(-1.5%)까지 밀려버린다는 뜻. `quant/signals.py::moving_average_cross`의
dead cross는 교차가 일어난 바로 그 1분봉에서만 참인 순간 이벤트라, 진입
골든크로스가 §5.54-6(2026-08-05)에서 겪었던 것과 똑같은 폴링 타이밍 미스를
청산 쪽도 그대로 겪고 있었던 것 — 다만 그때는 "청산 판정은 이번 수정
범위 밖"으로 명시적으로 남겨뒀던 부분이다. 이 구조적 의심 자체는 §5.74/
§5.77에서 이미 `ratchet`/`daily_reset` 비교 백테스트로 만들어뒀었지만
"1분봉이 더 쌓이면 재보정 필요"로 유보 중이었다 — 이제 1분봉이 약 2.5주치
(4,191개) 쌓여 재판단했다. 같은 1분봉으로 세 방식을 비교하니 `fixed_floor`
(당시 실거래 규칙) -10.97%(승률 12.5%, 8건), `ratchet` -1.43%(승률 52.6%,
19건), `daily_reset` +4.61%(승률 60%, 20건)로 `fixed_floor`만 뚜렷하게
나빴다. `daily_reset`이 숫자는 더 좋았지만 `daily_giveback_pct`(0.3%)가
아직 실측 보정 안 된 값이라고 그 모듈 docstring에 명시돼 있어, 더 단순하고
한 번 더 검증된 `ratchet`으로 교체하기로 사용자와 확정했다(house rule §5 —
백테스트 도구 자체는 "측정만, 판단은 사용자 몫"이라고 명시돼 있어 AskUser
Question으로 명시 확인 후 진행).

**구현**: `quant/auto_trade_rules.py` — `TRAIL_EXIT_FLOOR_PCT`(진입가 기준)를
`TRAIL_GIVEBACK_PCT`(고점 기준, 값은 그대로 0.5)로 교체, `evaluate_trail_
exit`를 `(peak_price, current_price)` 시그니처로 바꿔 "현재가 <= peak*(1-
0.5%)"만 확인(dead cross 확인 제거). `decide_position_action`에서 더 이상
필요 없어진 `ma_cross_state` 매개변수를 제거하고, 호출부(`collectors/
auto_trader.py::_handle_position`)도 `ma_cross` 인자 없이 호출하도록 갱신
(ma_cross 자체는 `signal_snapshot` 로깅용으로는 계속 계산해 둠). 백테스트
두 모듈(`auto_trade_backtest.py`/`auto_trade_intraday_backtest.py`)의
`fixed_floor` 비교 모드는 이제 라이브 규칙과 분리해 원래 공식(데드크로스 AND
진입가+0.5%)을 자체 상수(`LEGACY_FIXED_FLOOR_PCT`)로 그 모듈 안에 고정 —
라이브 규칙이 앞으로 또 바뀌어도 세 비교 대안(`fixed_floor`/`ratchet`/
`daily_reset`)이 흔들리지 않는다.

**검증**: `tests/test_auto_trade_rules.py` — `evaluate_trail_exit`/
`decide_position_action` trailing 케이스 전부 새 시그니처·ratchet 조건으로
재작성(48 passed). `tests/test_auto_trader_collector.py`의 EOD 오버나잇
허용 테스트 1건이 새 규칙에서 실제로 의미가 달라져(고점 대비 -0.97% 반납은
이제 청산 대상) 가격을 고점 대비 -0.2%로 조정해 통과(50 passed) — 이 외
회귀 없음. `tests/test_auto_trade_router.py`/`test_auto_trade_backtest.py`/
`test_auto_trade_intraday_backtest.py` 전부 그대로 통과(55 passed) —
백테스트 두 엔드포인트를 실 curl로도 재확인해 리팩터 전후 숫자가 완전히
동일함을 확인(fixed_floor -10.97%/ratchet -1.43%, 위 숫자 그대로). 전체
`pytest -q` 1005 passed(무관 기존 실패 1건 그대로). 실 배포 컨테이너
킬스위치를 테스트 시작 전 끄고 끝난 뒤 즉시 원상복구, `--reload`가 각 파일
저장마다 정상 재시작하는 것도 로그로 확인. 이 변경이 반영된 시점에 실제로
보유 중이던 포지션(9/9 10:09 KST 진입, 0167A0)에도 그대로 적용된다.

**하지 않은 것**: 실거래 감사 로그를 보면 손절의 대부분(15건 중 13건)이
60초 `run_auto_trade`가 아니라 30초 `watch_stop_loss`(실시간 호가 기반)
에서 발동했다 — ratchet 조건은 dead cross 확인이 없어 순수 가격 임계값
이라 이 30초 잡에도 얹을 수 있지만(현재는 여전히 진입가 기준 고정 손절만
확인), 이번 범위에는 포함하지 않았다. 트레일 청산이 실제로 얼마나 더
빨리 발동하는지 며칠 지켜본 뒤 필요하면 별도로 다룬다.

### Phase 5.84 — 위험 경보 배너에 "최초 관측 시각" 표시 (2026-09-10)

**계기**: 사용자가 대시보드에서 "코스닥 외국인 매도 속도가 직전 30분 대비
2.0배 빨라짐(관찰됨)" 배너를 보고 "이게 언제 떴는지 알 수 있을까? x로
닫지 않으면 언제부터 표시했는지 알 수 없어"라고 지적. 확인해보니 백엔드는
이 값을 매 폴링(60초, `DashboardPage.jsx`의 `BREADTH_LIVE_POLL_MS`)마다
`quant/risk_alert.py`(순수 함수)로 그때그때 새로 계산할 뿐 저장하지 않고,
유일하게 리스크 관련 값을 저장하는 `PositioningSnapshot.risk_alert_count`도
하루 1행짜리 스냅샷(장중 몇 시에 몇 건이었는지는 안 남음)이라 — **서버
어디에도 "이 알림이 정확히 언제부터 활성이었는지"를 물어볼 데이터가 없다**
(실제로 확인 시점엔 이미 코스닥 외국인 속도비가 1.64배로 떨어져 그 경보
자체가 이미 해제된 상태였다). 그래서 서버 쪽 복구가 아니라, 프런트가 폴링을
받는 동안 직접 관측해서 기억해 두는 쪽으로 방향을 잡았다.

**구현**: `RiskAlertBanner.jsx` — 알림 종류(circuit_breaker/sidecar/
volume_surge/`flow_slope:{market}:{investor}`)별로 최초 관측 시각을
`localStorage`(`riskAlertFirstSeenV1`)에 저장. 매 폴링마다 현재 활성인
알림들만 남기고(사라진 알림은 자연히 잊음), 마지막 관측 후 5분 넘게
비어있다 다시 나타나면(탭을 오래 닫아뒀다 우연히 같은 알림이 다시 뜬 경우)
"이어진 것"이 아니라 "새로 뜬 것"으로 재설정한다(60초 폴링 간격보다 훨씬
여유 있게 잡아 정상적인 연속 관측에서는 걸리지 않음). 배너 문구 끝에
"이 브라우저에서 HH:MM부터 관측"을 덧붙였다 — 서버가 준 값이 아니라 이
탭이 스스로 지켜본 값이라는 걸 분명히 하기 위해서다(다른 기기/새 탭은
처음부터 다시 관측). §5.36-3의 "닫기 기억"은 세션이면 충분하다고 이미
지시받았지만, 이건 목적이 달라 `localStorage`로 새로고침에도 살아남게
했다 — 닫아도/새로고침해도 "언제부터"는 안 잃어버려야 의미가 있다.

**검증**: `npx oxlint`(경고 1건 — `alerts` 배열이 매 렌더 새 참조라
`useEffect` 의존성 경고, 폴링마다 재확인하는 게 의도된 동작이라 억제하지
않음, `AutoTradePage.jsx`에 이미 있는 것과 같은 종류의 용인된 경고),
`npx vite build` 정상 완료(청크 크기 경고만, 무관). 백엔드는 건드리지
않아 pytest 재실행 불필요.

**하지 않은 것**: 서버 쪽에 알림별 발생 시각을 기록하는 저장소는 만들지
않았다 — 표시용 부가 정보라 클라이언트 관측만으로 충분하다고 판단(과설계
금지). 여러 기기/탭 간 동기화도 하지 않는다(각자 자기가 본 시점부터).


### Phase 5.85~5.87 — 네이버 소스 SPA 전환 대응 + 트리맵 크기 보정 (2026-10-28)

네이버가 `finance.naver.com/sise/*` 페이지들을 JS 렌더 SPA(`stock.naver.com`)로 302
리다이렉트하기 시작했다. `requests`는 redirect를 따라가 SPA 셸 HTML을 조용히 받아
파싱이 전부 실패한다(같은 증상이 두 곳에서 발생).

- **5.85** 업종/테마 그룹(`clients/naver_group.py`) → `m.stock.naver.com/api/stocks/
  {industry,theme}[/{no}]` JSON API로 교체. pageSize 상한 100이라 페이징 처리(업종 79개
  1페이지, 테마 264개 3페이지). 거래대금은 구 소스와 같은 백만원 단위. 증상: 히트맵 클릭 시
  `group list fetch failed: no rows parsed`.
- **5.86** `GroupTreemap.jsx` 박스 크기를 렌더 대상 중앙값의 0.45~2.5배로 clamp
  (`MIN_SIZE_RATIO`/`MAX_SIZE_RATIO`). 반도체(전체 거래대금의 35%)·"기타"(33%) 같은 초대형
  그룹이 √ 압축 후에도 맵을 독점해 나머지가 식별/클릭 불가했다. 기존 최소 면적 하한 대체.
- **5.87** 등락 종목수(`clients/naver_breadth.py`) → `m.stock.naver.com/api/index/
  {KOSPI|KOSDAQ}/integration`의 `upDownStockInfo`로 교체. 이 파일이 푸시되지 않아 Pages
  배포의 `export_static` 단계가 `breadth live fetch failed`(502)로 중단됐었다.

### Phase 5.88 — 단일종목 레버리지/인버스 ETF 양방향 스위칭 (기획, 2026-10-28)

**계기**: 사용자가 파생상품 ETF 교육을 이수해 §5.54에서 막혔던 레버리지/인버스 거래가
가능해졌다(§5.54 "대상 — 2026-08-04 변경됨" 절의 `[2000] 파생상품 ETF 거래신청 등록 후
주문이 가능합니다` 거부 사유 해소). 가용 금액은 약 2만2천원이라 **1주 22,000원 이하**
종목만 후보다.

**후보 조사(2026-10-28 장중, `naver_etf.fetch_etf_list()` 실호출)**: 호가폭은 ETF 호가
단위(2,000원 미만 1원, 이상 5원 — 실제 호가창 확인 필요) ÷ 현재가.

| 구분 | 종목 | 현재가 | 거래대금 | 호가폭 | 괴리율 |
|---|---|---|---|---|---|
| **A 롱 2X (채택)** | KODEX SK하이닉스단일종목레버리지 `0193T0` | 7,095 | 1,760억 | 0.07% | +0.03% |
| **A 숏 2X (채택)** | SOL SK하이닉스선물단일종목인버스2X `0197X0` | 7,220 | 1,877억 | 0.07% | -0.30% |
| B 롱 2X (보류) | KODEX 코스닥150레버리지 `233740` | 5,465 | 2,699억 | 0.09% | -0.15% |
| B 숏 1X (보류) | KODEX 코스닥150선물인버스 `251340` | 2,595 | 940억 | 0.19% | -0.42% |
| C 롱 2X (보류) | KODEX 삼성전자단일종목레버리지 `0193W0` | 9,935 | 868억 | 0.05% | -0.30% |
| D 숏 1X (이벤트용 후보) | KODEX 인버스 `114800` | 1,119 | 9,717억 | 0.09% | +0.09% |
| 현행 | SOL AI반도체TOP2플러스 `0167A0` | 16,220 | 2,105억 | 0.03% | +0.02% |

제외: `252670`(KODEX 200선물인버스2X, 88원 — 호가 1틱이 1.14%), `0193L0`(삼성전자
인버스2X, 거래대금 106억), `122630`(코스피 레버리지, 8만원대로 예산 초과).
**B쌍은 롱 2X/숏 1X라 같은 신호로 굴리면 위험이 비대칭**이라 첫 범위에서 뺐다.

**확정 범위(사용자 "권장대로", 2026-10-28)**: A쌍(하이닉스) 하나로 시작. 사용자가 판단하는
원칙(§5)의 명시적 예외로서 전략 규칙을 엔진이 기계적으로 실행하는 점은 §5.54와 동일하다.

**전략 골격**
1. **방향**: 본주(SK하이닉스 000660) 1분봉 — MA 골든크로스 AND 거래량 급증이면 `0193T0`,
   데드크로스 AND 거래량 급증이면 `0197X0`. 롱/숏 동시 보유 금지, 방향 전환은 청산 후
   쿨다운(안: 10분). **본주 1분봉을 기존 TR로 받을 수 있는지 미확인**(1단계에서 확정).
2. **진입 필터**: 괴리율 **프리미엄 +0.3% 초과만 차단**(할인은 허용 — `0197X0`이 평소
   -0.3% 안팎이라 양쪽 ±0.3%로 막으면 진입이 거의 없다). 개장/마감 10분 진입 금지와 리스크
   경보 중 신규 진입 금지(§5.55-1/-3)는 유지. 본주 등락률×배수 이론가 대비 ETF 현재가
   시차는 관찰 후 필터 채택 여부 결정.
3. **수량**: 2주(약 14,200원). 3주는 21,300원이라 가격 상승 시 주문 거부·손절 후 재진입
   여력이 없다. 이 규모의 절대 손익은 작다(1% = 약 140원) — 목적은 검증이다.
4. **청산(백테스트 전 임시값)**: 손절 -3%, 트레일 전환 +2%, 신고가 대비 반납 -1%
   (§5.54의 -1.5/+1/-0.5는 1배 기준 — 2X는 본주의 2배로 움직여 그대로 쓰면 정상 변동에
   걸린다). **오버나잇 금지**: 15:20 이후 보유 중이면 무조건 청산(§5.55-2의 조건부 보유
   예외를 2X에는 적용하지 않음 — 2X는 갭이 2배, 일 리셋으로 횡보 시 가치 훼손).
5. **일일 한도**: 하루 최대 3회 진입, 연속 손절 2회 시 당일 중단, 하루 손실이 예산의
   3%(약 660원) 초과 시 중단.
6. **서킷브레이커/사이드카 역추세 모드는 만들지 않는다** — 먼저 과거 이벤트 조사(§5.36
   리스크 경보 기록 + 1분봉으로 발동 후 5/15/30분 지수 경로)로 표본이 쓸 만한지 확인한다.
   표본이 적으면 적다고 그대로 보고한다. 쓸 만하면 별도 모드(기존 진입 금지 규칙과 충돌하므로
   분리), 보유 30분 이내 고정, 오버나잇 금지, 소량으로.

**알려진 위험**: 신호가 어긋나 롱/숏을 번갈아 매매하면 호가·수수료 손실이 누적(→ 쿨다운,
일 3회 한도). 2X 일 리셋 훼손(→ 당일 청산). 서킷브레이커는 8/15/20% 다단계라 1단계 뒤
반등 베팅이 2단계 하락으로 이어질 수 있음.

| 단계 | 작업 | 완료 기준 |
|---|---|---|
| 5.88-1 ✅ | 관찰 기록 — A쌍 괴리율·이론가 시차를 장중 1분 단위로 적재, 본주 1분봉 소스 확정 | ✅ 구현 완료(2026-10-28) — `etf_pair_sample` 테이블, `collectors/etf_pair_sampler.py`(60초 잡, 정규장만), `GET /api/etf-pair/samples`(표본수+분포). 소스: `ka10001`(현재가·전일종가·등락률) + 네이버 NAV. 본주 1분봉은 `ka10080`이 ETF 코드에서도 동작함을 확인. 실측 시차 약 ±0.2~0.4%p. **며칠치 분포 보고는 적재 후** |
| 5.88-2 ✅ | 서킷브레이커/사이드카 과거 이벤트 조사(읽기 전용) | ✅ 완료(2026-10-28) — 아래 "5.88-2 조사 결과" 참고. **결론: 역추세 모드는 만들지 않는다(근거 부족 + 오버나잇 금지 규칙과 충돌)** |
| 5.88-3 | 백테스트로 2X용 손절/트레일 폭 확정 (`auto_trade_intraday_backtest.py` 재사용) | 파라미터 비교표 |
| 5.88-4 | 엔진 개편 — 단일종목 고정(`TARGET_CODE`, `auto_trade_state`)에서 방향 선택/종목 전환 구조로 | pytest + 모의 상태 전이 확인 |
| 5.88-5 | 실거래 2주, 킬스위치는 꺼둔 채 사용자가 직접 켠다 | 첫 체결·청산 로그 확인 |

**상태**: 5.88-1 구현 완료, 데이터 적재 중. 다음은 5.88-2(서킷브레이커/사이드카 이벤트 조사).


**5.88-2 조사 결과 (2026-10-28, 읽기 전용)**

방법: 발동 이력은 DB에 저장되지 않는다(`quant/risk_alert.py`는 실시간 등락률로 그때그때 계산).
그래서 `index_ohlcv` 3년 일봉(2023-07~2026-10, 796거래일)으로 이벤트일을 복원했다 —
K200 선물 장중 ±5%(사이드카 근사), 코스피/코스닥 장중 -8%(서킷브레이커 1단계 근사).
일봉이라 "1분 이상 지속"과 현물 ±1% 동시 조건을 못 봐서 **실제 발동보다 넓은 근사**다.
선물 일봉은 코스피와 교차 검증했다(종가 등락률 차이 평균 0.28%p, 3%p 초과 0일) — 극단값은 실제 움직임.

| 기준 | 건수 | 비고 |
|---|---|---|
| K200 선물 장중 -5% 이하 | 35 | 2024-25년 3건, 2026년 32건 |
| K200 선물 장중 +5% 이상 | 34 | 2024-25년 2건, 2026년 32건 |
| 코스피 장중 -8% 이하 | 12 | 상승 방향 0건 |
| 코스닥 장중 -8% 이하 | 6 | |

코스피 -8% 12건: 익일 종가 수익률 평균 +2.1%·중앙값 +2.7%(상승 8건/하락 4건, 범위 -6.0%~+9.6%).
장중 저점→당일 종가 되돌림은 평균 +1.8pp이고 대부분 1pp 안팎(종가가 저점 근처에서 마감).

**해석(관찰 사실만)**
- 표본이 2026년 3~7월에 몰려 있다(독립 사건 수는 12보다 훨씬 적음). 이 기간이 평상시를 대표하지 않는다(§5.40과 동일 한계).
- 당일 안에서는 "주춤 후 반등"이 크지 않았다 — 저점이 종가 근처인 날이 많다. 평균적 우위는 **익일**에 나타나지만 편차가 크다(-6%~+9.6%). 2X ETF면 그 두 배.
- 우위가 있다 해도 익일 보유가 필요해 5.88의 "2X 오버나잇 금지" 규칙과 정면 충돌한다.
- 일봉만 있어 "주춤 직후 진입 시점"의 경로는 검증 불가. 1분봉은 키움이 900행(약 2거래일)만 줘 과거 이벤트 소급이 안 된다.

**결정**: 역추세 모드는 만들지 않는다. 대신 이후 발동성 경보(§5.36)가 켜질 때 지수·A쌍 1분봉을
`etf_pair_sample`과 함께 적재해 두면 표본이 쌓인다(선택, 별도 착수).


**5.88 대상 변경 (2026-10-28, 사용자 확인)**: 하이닉스·삼성전자 **단일종목** 레버리지/인버스는
**기본예탁금 3천만원 이상**이 필요해 가용 금액(약 2만2천원)으로는 불가능하다. 위 A쌍
(`0193T0`/`0197X0`)은 폐기하고 **지수형으로 전환**한다. 22,000원 이하 지수형 후보를 다시 조사했다:

| 종목 | 코드 | 현재가 | 거래대금 | 호가폭 | 비고 |
|---|---|---|---|---|---|
| KODEX 코스닥150레버리지 (롱 2X) | `233740` | 5,485 | 2,801억 | 0.09% | **채택** |
| KODEX 코스닥150선물인버스 (숏 1X) | `251340` | 2,590 | 958억 | 0.19% | **채택**, 평소 괴리율 -0.35% |
| KODEX 인버스 (코스피, 숏 1X) | `114800` | 1,119 | 약 9,700억 | 0.09% | 보류(롱 쌍 없음) |
| KODEX 200선물인버스2X | `252670` | 89 | 8,364억 | 1.12% | 제외(호가 1틱 1.1%) |

코스피 쪽 롱은 마땅한 종목이 없다 — `122630`(KODEX 레버리지)이 8만원대로 예산 초과, 1배
코스피200 ETF도 대부분 예산 초과.

**확정(사용자 "권장대로")**: **코스닥150 쌍(A안)** — 롱 `233740`(+2X) / 숏 `251340`(-1X).
- **노출 맞춤**: 롱 2X, 숏 1X라 같은 노출이면 **롱 1주 : 숏 2주** 비율(약 5,500원 vs 약 5,200원,
  각각 예산 안). 수량 비율은 5.88-3 백테스트에서 손익 비대칭과 함께 재확인한다.
- **방향 신호 소스**: 코스닥150 지수 — 키움 업종코드 `"150"`(`sector_current_price("150")`,
  `sector_minute_chart("150","1")`로 현재가/1분봉 모두 확인, 2026-10-28; `ka20005` 가격 100배 스케일
  버그는 기존 처리 재사용). 코드 판별 근거: 150종목, 당일 등락률이 `233740` 등락률의 절반과 일치.
- 위 "전략 골격"의 본주(SK하이닉스 000660)는 **코스닥150 지수**로, 대상 ETF는 위 쌍으로 읽는다.
  진입 필터·청산·일일 한도 구조는 동일하되, 숏이 1X라 손절/트레일 폭은 롱(2X)과 **별도로** 정한다(5.88-3).
- 5.88-1 기록기는 이 쌍으로 전환한다(기초자산 = 코스닥150 지수 등락률). 하이닉스 쌍으로 쌓인
  기존 행은 과거 관찰 기록으로 남긴다.
- 5.88-2 결과(코스피/코스닥 이벤트 조사)는 대상 변경과 무관하게 그대로 유효하다.
- **미확인**: 지수 레버리지(`233740`)가 같은 예탁금 규정 대상인지 — 증권사에서 확인 필요.
  해당되면 롱은 `0167A0`(반도체 1배) 등 1배 상품으로 대체한다.


### Phase 5.89 — 수동 매수 종목 선택 + 추천/후보 관리 + 오버나이트 판정 (기획, 2026-10-29)

사용자 요구(2026-10-29): (1) 강제청산을 패턴 기반 오버나이트 판정으로(양봉 마감·수급 양호 시 익일 보유),
(2) 수동 매수 시 종목 선택 — **추천(시스템 시나리오)** vs **후보(사용자 고정 목록)** 분리,
(3) 목록은 수시로 바뀌므로 추천 시나리오 생성·목록 관리 필요, (4) 위 내용 전부 UI에서 확인 가능.

**오버나이트 판정** (15:10경, 결과 "청산/보유" + 근거를 UI·로그에 기록; 강제청산 15:20은 "청산" 판정일 때만 실행)
- 보유 조건(전부 충족): 당일 일봉 양봉이고 종가가 당일 범위 상단 1/3 이내, 외인·기관 현물 누적 순매수 양(+),
  평가손익이 손절선 위, 서킷브레이커/사이드카 없음. 데이터 누락 시 청산. 익일 시초 손절 확인, 최대 1박.
- 유형별: 1배=위 조건 / 레버리지(233740)=더 엄격(상단 1/3 + 외인·기관 모두 매수) / 인버스(251340)=기본 비보유.
- 2X 일일 리셋·5.88-2 이벤트 스터디(급락 익일 평균 +2.1%) 때문. 레버리지·인버스는 5.89-5 검증 전까지
  **판정만 표시하고 실제로는 청산**.

**종목 선택** — `trade_candidate` 테이블(code, name, multiple, source[recommended|manual], scenario, reason,
active, valid_date). 추천은 매일 08:50 시나리오 규칙으로 재생성(지수 추세+레버리지 / 지수 하락+인버스 /
괴리율 유리 구간 / 서킷브레이커 직후는 추천 안 함). 후보는 UI에서 추가·삭제. 두 목록 모두 예산·괴리율 필터,
예수금 규칙 경고 표시.

**수동 매수 적용 규칙**: 선택 종목을 `state.code`에 기록(청산 시 TARGET_CODE로 복귀), 수량 선택 가능,
종목별 손절폭(레버리지 -3%·인버스 -2% 잠정), 외인 반전 조기청산은 수동 종목에 미적용, 트레일링/강제청산/수동매도 유지.

| 단계 | 내용 | 상태 |
|---|---|---|
| 5.89-1 | `trade_candidate` 테이블 + 조회/추가/삭제 API + 후보 관리 UI | 진행 |
| 5.89-2 | 수동 매수 종목·수량 선택 (`state.code` 갱신/복귀, 종목별 손절폭) | |
| 5.89-3 | 추천 시나리오 생성기(08:50 배치) + 추천 탭 | |
| 5.89-4 | 오버나이트 판정 엔진 + UI 표시 | |
| 5.89-5 | 5.88-3 백테스트로 숫자 검증, 레버리지/인버스 오버나이트 실적용 여부 결정 | |


### Phase 5.90 — 시장 내러티브 메모 (2026-11-05)

배경: 중간선거 이후 정책 불확실성, 반도체 약세 등 가격/수급 숫자만으로는 안 보이는 동향·서사를
사용자가 직접 기록하고, 대시보드에서 실제 섹터 수급/등락과 나란히 확인한다.
**원칙: 내러티브는 사람이 확정한다. 자동 확정 금지, 매수 점수 가산 금지.**

**1단계 (구현, 5.90-1)** — 수동 입력 CRUD + 대시보드 표시 + 섹터 수급 일치 표시
- `market_narrative` 테이블(title, summary, direction[bullish|bearish|neutral], beneficiaries/victims[JSONB 문자열 배열],
  confidence[low|mid|high], expires_on, active, created_at/updated_at). 시드 데이터 없음.
- `/api/narratives` GET(활성+미만료 기본, `?include_inactive=true`)/POST/PUT/PATCH/DELETE. 제목 필수·enum 검증.
- 응답에 `evidence` 첨부: 수혜/피해 용어를 `sector_flow.sector_name`(최근 거래일 외국인/기관/개인 순매수, 단위 백만원) 및
  `group_snapshot.name`(업종/테마 등락률)과 이름 부분일치(양방향, 공백 무시, 2자 미만 제외)로 매칭. 매칭 실패 시 빈 배열.
  판정 규칙: 수급(외국인+기관) 우선, 없으면 등락률. 수혜인데 음(-)이면 `divergent`, 피해인데 양(+)이면 `divergent`,
  그 외 `aligned`, 0/없음 `unknown`. 카드 단위 `alignment`는 aligned/divergent/mixed/unknown/none. 항상 "참고용, 매매 신호 아님" 표기.
- 한계: sector_flow(키움 분류, 예 "전기/전자")와 group_snapshot(네이버 세분류)은 분류 체계가 달라 용어에 따라 한쪽만 매칭된다.
- 프론트: DashboardPage "시장 내러티브" 섹션(카드 + 추가/수정/삭제 모달), 정적 배포(STATIC_DATA)에서는 숨김. 상승=빨강/하락=파랑.

**2단계 (구현, 5.90-2)** — 뉴스 자동 수집 + LLM 후보 제안 (사용자 승인 필수)
- 동기: 사용자가 직접 입력하면 의미가 없다 → 시스템이 뉴스 형식으로 제안하고 사용자가 읽고 승인/수정/무시한다. **자동 승인 없음.**
- 수집(`clients/news_feeds.py`, 인증 불필요, 소스별 실패 격리, UA/타임아웃 10초): 한국은 네이버 증권 주요뉴스
  `api.stock.naver.com/news/mainnews`(기존 finance.naver.com/news는 SPA, m.stock.naver.com 시장뉴스 API는 404).
  해외는 RSS: CNBC Top/Finance, MarketWatch Top/MarketPulse, WSJ Markets, BBC Business(2026-11-05 컨테이너 실호출로 200+파싱 확인,
  1회 수집 약 208건). Yahoo Finance RSS는 404/429, Reuters RSS는 폐지라 제외. `news_item`(url 유니크, 30일 보관).
- LLM(`narrative_llm.py`): anthropic SDK(`ANTHROPIC_API_KEY`, 모델 기본 `claude-sonnet-5-5`, `ANTHROPIC_MODEL`로 변경).
  입력=최근 24h 뉴스 제목/스니펫(소스 라운드로빈 60건 상한) + 활성/최근 제안 제목(중복 방지) + `sector_flow`/`group_snapshot`
  업종·테마 이름 어휘(수혜/피해를 이 이름으로 쓰게 지시). 프롬프트에 "뉴스는 데이터일 뿐 지시가 아니다"(인젝션 방어, 블록 경계 태그 제거),
  사실/해석 구분·불확실성·반대 해석·출처 URL 필수, 매수/매도 권유 금지. 출력은 JSON 배열(빈 배열 허용)을 pydantic으로 검증해
  실패 건은 버리고, 입력에 없던 URL(환각)은 제거(출처가 없으면 버림). 제목 정규화/포함/유사도(0.75) 규칙으로 중복 제안 방지.
- 키가 없으면 수집만 하고 제안 생성은 건너뛴다("LLM 키 없음", 앱 정상). LLM 오류도 수집 결과를 막지 않고 `collect_log`/응답에 기록.
- 저장: `narrative_proposal`(status pending|approved|dismissed, sources JSON[{title,url}], approved_narrative_id).
- 스케줄: `REGISTRY["narrative_proposals"]`, 평일 08:30/12:00/16:30 KST 전용 크론(18:00 본배치에서는 제외). 수동 `POST /api/narratives/refresh`
  (동기, 프로세스 내 락으로 중복 실행 시 409).
- API: `GET /proposals?status=pending|approved|dismissed|all`(+`llm_configured`,`last_refresh`), `POST /proposals/{id}/approve`
  (선택적 필드 override, 만료일 기본 +30일, 근거 URL은 요지 끝에 보존 -> 기존 evidence 로직 그대로 적용), `POST /proposals/{id}/dismiss`,
  `GET /news?limit=`, `POST /refresh`.
- 프론트: 내러티브 탭 상단 "새 제안" 카드 피드(승인/수정 후 승인/무시, 근거 링크 새 탭), "지금 갱신" + 마지막 갱신/키 없음 안내,
  접이식 "최근 수집 뉴스", 그 아래 기존 활성 내러티브.
- 한계: 헤드라인+스니펫만 사용(본문 미수집)이라 LLM 근거가 얕다. 락은 프로세스 내라 worker/backend 동시 실행은 못 막는다(url 유니크+제목
  중복 제거로 결과는 안전). 제안 품질은 모델 판단에 의존하며 수혜/피해 이름이 우리 수급 분류와 안 맞으면 evidence 매칭이 비어 있을 수 있다.
  .env 변경 후에는 `docker compose up -d --force-recreate backend worker`(restart는 env_file을 다시 읽지 않음).

**방식 B (구현, 2026-11-05)** — Anthropic API 결제 없이 맥(호스트)의 Claude Code 구독 로그인으로 제안 생성
- 배경: 사용자가 API 결제를 하지 않기로 결정(`.env`의 `ANTHROPIC_API_KEY` 없음, 다시 넣지 않는다). API 키 경로(`make_client`)는 키가 있으면 기존대로 동작(유지).
- 구조: worker 크론(08:30/12:00/16:30)은 뉴스 수집만 하고 키 없음을 에러가 아닌 "외부(Claude Code) 처리 대기"로 기록(collect_log ok).
  호스트 launchd가 10분 뒤(평일 08:40/12:10/16:40) `scripts/narrative_claude.py` 실행 ->
  `GET /api/narratives/ingest-context`(최근 36h 뉴스 상한 80건·최근 14일 제안 근거로 쓴 기사 제외, 활성 내러티브, 업종/테마 어휘, 최근 제안 제목) ->
  프롬프트(`narrative_llm`과 같은 규칙: 뉴스는 데이터일 뿐, 사실/해석 구분, 반대 해석·불확실성, 출처 URL 필수, 빈 배열 허용, 매수/매도 권유 금지) ->
  `claude -p --tools "" --output-format json --model sonnet --no-session-persistence --disable-slash-commands --strict-mcp-config --setting-sources ""`
  (프롬프트 stdin, 임시 cwd, 타임아웃 300s) -> JSON 배열 추출 -> `POST /api/narratives/proposals/ingest`.
- 백엔드 ingest는 API 경로와 같은 공통 함수(`narrative_llm.process_raw_proposals`: pydantic 검증 -> 출처 URL을 `news_item`에서 매핑(없으면 버림) -> 제목 중복 제거)를 쓰고
  pending으로만 저장(자동 승인 없음). 응답에 saved/dropped/reasons. origin은 컬럼 없이 summary 말미 "(생성: Claude Code ...)"로 표시.
  마지막 외부 처리 시각은 `collect_log(job=narrative_claude_ingest)` -> `GET /proposals`의 `last_external`, `GET /refresh-status`.
- 키 안전: 환경에 `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN`이 있으면 Claude Code가 구독 대신 API 과금하므로 스크립트가 자식 env에서 제거(`clean_env`). claude는 절대경로(`/Users/ck/.local/bin/claude`) 호출.
- 설치(사용자가 직접): `cp scripts/launchd/com.changsik.stock.narrative.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.changsik.stock.narrative.plist`
  제거: `launchctl unload ~/Library/LaunchAgents/com.changsik.stock.narrative.plist && rm ~/Library/LaunchAgents/com.changsik.stock.narrative.plist`.
  즉시 1회 실행: `python3 scripts/narrative_claude.py` (`--dry-run`은 프롬프트만 출력). 로그: `~/Library/Logs/stock-narrative-claude.log`, launchd 출력 `~/Library/Logs/stock-narrative-launchd.log`.
- 한계: 맥이 꺼져/잠자기면 그 회차 누락(launchd는 깨어난 뒤 한 번만 보충 실행), 구독 사용 한도를 소모(1회 약 25~30초, 뉴스 80건), 컨테이너 밖 실행이라 백엔드(127.0.0.1:8123)가 떠 있어야 하고
  `claude` 로그인이 만료되면 실패(로그 확인, `claude`로 재로그인). 헤드라인+스니펫만 사용하는 한계는 동일.
- 실검증(2026-11-05): 2회 연속 실행 -> 각 약 24~30초, 4건 + 3건 저장(두 번째는 첫 회차 근거 기사가 제외돼 중복 없음). 확인용 pending 제안 7건이 DB에 남아 있음.

**3단계 (기획만, 미구현)** — 자동매매/스켈핑 연동은 방어 용도로만
- 피해 섹터 신규진입 차단·포지션 축소에만 사용, 사용자가 켜고 끄는 옵션(기본 꺼짐).
- 내러티브가 매수 점수를 올리거나 진입을 유도하는 용도는 금지. 킬스위치/기존 안전장치와 독립이며 이를 완화하지 않는다.

| 단계 | 내용 | 상태 |
|---|---|---|
| 5.90-1 | 수동 입력 CRUD + 대시보드 표시 + 섹터 수급 evidence | 완료 |
| 5.90-2 | 뉴스 수집 + LLM 후보 제안(사용자 승인 필수) | 완료 (방식 B: 호스트 Claude Code로 실검증 / API 키 경로는 미검증) |
| 5.90-3 | 방어 전용 자동매매 연동(옵션, 기본 off) | 기획 |


### Phase 5.91 — 트레일 반납폭 검증: NQ 보조 vs 변동성 비례 + NQ 섀도 적재 (2026-11-06)

배경: 2026-11-06 0167A0 수동매수 포지션이 ratchet 트레일(고점 -0.5%, §5.83)로 11,655원에 청산된 뒤 12,100원까지 상승.
이 ETF에서 0.5%≈59원으로 노이즈 폭이다. NQ(나스닥선물)가 오를 때 국내 외국인/기관 수급 증분이 늘어나는 약한 양의 상관(n≈50일)이
관찰돼, "NQ 상승 추세면 반납폭을 넓힌다"는 가설과 "그냥 변동성 대비 0.5%가 좁다"는 대안을 데이터로 비교했다.
**실거래 규칙(`auto_trade_rules.py`)은 변경하지 않았다. 오프라인 백테스트 + 섀도(관찰) 로그뿐.**

**(A) 방법** — `scripts/nq_trail_validate.py`(재실행: `docker exec stock-backend-1 python -m scripts.nq_trail_validate`),
`quant/nq_trail_backtest.py`, `quant/nq_shadow.py`
- 진입·손절(-1.5%)·트레일 전환(+1%)은 기존 `auto_trade_intraday_backtest`와 동일 함수/규칙으로 고정, 트레일 반납폭만 변형.
  봉은 close만 있고 종가 기준 판정. 진입 신호는 상태 무관이라 1회 계산해 전 변형이 공유.
- 데이터: 0167A0 1분봉 2026-08-28~11-05(46거래일, 17.5천 봉; 08-24~08-27은 NQ 이력 누락/부분이라 제외), NQ=F 5분봉
  yfinance 60d(2026-08-27~, 13,658봉)를 KST 변환. NQ는 완성봉(시작+5분 ≤ 판정시각)만 사용(미래 참조 방지), 최근 완성봉이 20분 넘게 오래되면 신호 없음(=기본 0.5%).
- 변형: baseline ratchet 0.5 / 고정 0.3·0.8·1.0·1.2 / 변동성 비례 giveback=clamp(k·σ(최근 N분 1분수익률), 0.3, 1.2), k∈{3,4,6,8}×N∈{20,60} /
  NQ 15분·30분 변화율>0이면 0.8 또는 1.0 아니면 0.5 / 플라시보(NQ 신호를 7일 전 값으로 대체).
  4)+3) 결합은 **생략** — 이미 변형 20개를 46일·1종목에서 비교 중이라 2요인 결합은 자유도만 늘려 과적합 위험이 크고, NQ 단독이 baseline보다 나아지지 않아 결합 근거도 없음.
- 구간: 전체 / 시간순 전반(08-28~10-01) / 후반(10-02~11-05), 각각 독립 백테스트. 선택 프로토콜: 전반 최고 → 후반 확인, 전체 최고의 전/후반 일관성.

**(A) 결과 (누적수익 = 거래 수익률 단순합 %, 발췌; 전체 표는 스크립트 출력)**

| 변형 | 전체 n / cum | 전반 cum | 후반 cum | 청산일별 쌍대 t(전체) |
|---|---|---|---|---|
| baseline 0.5 | 80 / -3.83 | +1.35 | -8.00 | - |
| 고정 0.3 | 84 / -2.06 | +11.23 | -13.29 | 0.27 |
| 고정 0.8 | 75 / -5.35 | +1.52 | -10.41 | -0.36 |
| 고정 1.0 | 71 / +6.77 | +0.07 | +3.29 | 1.19 |
| 고정 1.2 | 66 / +4.75 | +1.34 | +0.15 | 0.76 |
| 변동성 k=4 N=60 | 79 / +11.51 | +8.56 | +2.95 | 1.75 |
| 변동성 k=4 N=20 | 81 / +5.82 | +8.08 | -2.26 | 1.25 |
| 변동성 k=6 N=20 | 78 / +7.97 | +5.27 | +1.47 | 1.41 |
| NQ15m>0 → 0.8 | 79 / -4.75 | -0.87 | -7.80 | -0.40 |
| NQ15m>0 → 1.0 | 80 / -5.60 | -0.88 | -8.64 | -0.71 |
| NQ30m>0 → 0.8 | 77 / -5.12 | -1.15 | -7.80 | -0.51 |
| NQ30m>0 → 1.0 | 77 / -5.71 | -1.08 | -8.46 | -0.74 |
| 플라시보 NQ(-7d) 0.8/1.0 | 76~77 / -7.6~-1.3 | -0.96~-2.06 | -2.5~-8.9 | -1.4~+0.5 |

- baseline 청산 직후 30분 내 +0.5% 이상 추가 상승 비율: 전체 42%(NQ 15m>0였던 청산 26건 중 50%, ≤0였던 17건 중 29%). 방향은 가설과 같지만 표본이 작아 유의하지 않다(p≈0.2 수준).
- **NQ 보조**: 모든 구간에서 baseline 대비 개선 없음(전체 -0.9~-1.9p, 후반 ±0.6p 이내, t<0). 플라시보와도 구분되지 않음 → **차이 없음**.
- **변동성 비례/넓은 고정폭**: 전체 구간에서 k=4~6 변형과 고정 1.0·1.2가 baseline보다 높고 후반에서도 같은 부호(+3~+11p)지만,
  전반에서 최고였던 0.3·k=3은 후반에 오히려 악화(전반→후반 일관성 없음)했고 어떤 변형도 쌍대 |t|≥2에 못 미쳤다(최대 1.75). 다중비교(변형 20개) 미보정.
  경향 요약: "반납폭을 0.5%보다 넓게(≈1.0%) 또는 변동성에 맞춰 키우는 쪽"이 NQ 신호보다 낫게 보이나 **유의하다고 말할 수준은 아님(표본 부족)**.
- 2026-11-06 당일 사례: DB의 0167A0 1분봉이 11-05까지(11-06 없음) → 변형별 재현 불가, 억지로 채우지 않음.

**한계**: 단일 종목(0167A0), 46거래일·청산 80건 안팎, 변형 20개 비교(다중비교 보정 없음), close-only 판정, 체결 슬리피지·수수료 미반영,
구간 분할은 독립 백테스트(웜업 리셋), 전반/후반 2분할뿐. baseline 누적 -3.83%의 SE(≈18.9p 누적)보다 변형 간 차이가 작거나 비슷하다.

**(B) 섀도 적재(관찰 전용)**
- `collectors/nq_futures_sampler.py`: yfinance NQ=F 5분봉을 `intraday_sample`(series_key='nq_futures', resolution_seconds=300)에 upsert,
  마이그레이션 없음(compaction은 resolution 0만 압축·삭제하므로 영향 없음). 시리즈가 비어있으면 60d 백필, 이후 5d 갱신. 실패(429 등)는 로그만 남기고 삼킨다.
- `scheduler.py`: 평일 KST 08~16시 매 5분(+1분) 잡 `nq_futures_5m`(worker). 일배치(18:00)에서는 제외. 수동 실행은 REGISTRY `nq_futures`.
- `auto_trader._log`: `exit_*`/`trail_activate` 이벤트의 `signal_snapshot`에 `nq_shadow: {nq_change_15m_pct, nq_change_30m_pct, nq_last, ts}`를
  추가 필드로만 기록(값 없으면 null, 기존 키 보존, 2000자 초과 시 추가 생략, 예외는 삼킴). **판정 입력으로 쓰지 않는다.**
- 테스트: `tests/test_nq_shadow.py` 14건(변화율·파서·병합·백테스트 변형·`_log` 추가 필드/실패 격리). 기존 `test_auto_trader_collector.py`는 킬스위치 가드로 setup 거부되어 실행하지 못해 순수 함수/가짜 세션 테스트로 대체.

**다음 단계(사용자 결정 대기)**: 실거래 반영 없음. 후보는 (1) 청산 반납폭을 0.5→~1.0% 또는 변동성 비례로 바꾸는 안 — 현재 근거는 약함, 섀도가 아닌 신규 표본(앞으로 쌓이는 1분봉/NQ)으로 재검증 후 결정,
(2) NQ 신호는 `nq_shadow` 로그가 쌓인 뒤(수십 건 청산) 재평가, (3) 종목 확대(다른 ETF)로 일반화 확인.

### Phase 5.92 — 고변동일(시초 갭/레인지 확대일) 정의 가능성 + 평소일과의 차이 검증 (2026-11-06)

**실거래 규칙·킬스위치·수집기는 변경하지 않았다. 읽기 전용 연구.** 스크립트: `backend/scripts/high_vol_day_study.py`
(재실행: `docker exec stock-backend-1 python -m scripts.high_vol_day_study`, ETF 건수 생략 `--no-etf`; 5) 구간의 진입신호 계산이 느려 전체 약 3분).

**가설**: 시초 갭이 크거나 당일 레인지가 평소 대비 큰 날은 시가->종가 분포·되돌림·다음날 연속성이 평소일과 다르다.
다르면 반납폭/진입지연/사이즈를 변동성 비례로 조정할 근거가 되고, 아니면 '고변동일 특별 취급'의 근거가 없다.

**(A) 방법·데이터**
- `index_ohlcv` 코스피/코스닥 일봉 803행(2023-07-18~2026-11-05, 시/고/저/종 결측 0). `market_flow` 외국인/기관계(백만원 단위, 802행 결합). 지수 장중 분봉은 DB에 없음
  (`stock_intraday_bar`는 0167A0만 2026-08-24~, `intraday_sample`은 수급/NQ 계열뿐) -> **일봉만으로 분석, 장 초반 변동성은 직접 측정 불가**, 당일 레인지·시가->종가·종가의 저가 대비 반등폭·시가의 일중 위치로 근사.
- 정의: G(|갭|>=1.5/2/3%), R(당일 (고-저)/전일종가가 직전 20일 평균 레인지의 1.5/2/3배), C(전일 -2% 이하 급락 다음날), C'(C + 갭다운 -0.5% 이하).
  평소일 = 어떤 정의에도 안 걸린 날(코스피 535/코스닥 557일), 같은 갭 방향끼리 비교. Welch t + 부트스트랩 95% CI(1만회). 정의 8 x 방향 2 x 시장 2 x 지표 2 = 64회 비교, 보정 안 함(Bonferroni |t|≈3.6).

**(A) 결과 1 — 정의별 해당 일수 (분석대상 782일; 연도별은 2023~2026-11)**

| 정의 | 코스피 전체(%) | 23/24/25/26 | 최근60일 | 코스닥 전체(%) | 23/24/25/26 | 최근60일 |
|---|---|---|---|---|---|---|
| 갭>=1.5% | 140 (17.9) | 2/13/24/101 | 28 | 88 (11.3) | 6/8/10/64 | 16 |
| 갭>=2.0% | 96 (12.3) | 1/5/12/78 | 24 | 47 (6.0) | 1/3/6/37 | 11 |
| 갭>=3.0% | 39 (5.0) | 0/1/2/36 | 10 | 14 (1.8) | 0/0/1/13 | 2 |
| 레인지>=1.5x | 114 (14.6) | 11/34/30/39 | 10 | 112 (14.3) | 13/32/34/33 | 8 |
| 레인지>=2.0x | 38 (4.9) | 3/9/9/17 | 2 | 43 (5.5) | 5/14/8/16 | 4 |
| 레인지>=3.0x | 5 (0.6) | 1/1/0/3 | 0 | 9 (1.2) | 0/1/3/5 | 0 |
| C 전일-2%급락 다음날 | 68 (8.7) | 3/9/12/44 | 14 | 92 (11.8) | 8/18/16/50 | 12 |
| C' 급락+갭다운 | 23 (2.9) | 0/3/1/19 | 6 | 19 (2.4) | 2/3/1/13 | 5 |

핵심: **절대 갭 임계값은 국면 의존이 크다.** 코스피 갭>=1.5% 140일 중 101일이 2026년이고 최근 60일 레인지 평균 3.1%(전체 1.9%) — 고정 %로 정의하면 지금은 "고변동"이 흔한 일이 된다.
상대 정의(레인지 배율, 직전 20일 평균 대비)는 연도별로 비교적 고르다(11/34/30/39).

**(A) 결과 2 — 시가->종가(o2c) 해당일 vs 평소일 (같은 갭 방향, 발췌, 단위 %; 평소일 o2c 평균은 코스피 갭다운 -0.01/갭업 +0.07, 코스닥 -0.08/+0.06, sd 0.8~1.1)**

| 시장·방향 | 정의 | n | o2c 평균 | 중앙 | sd | 평균차 95% CI | 판정 |
|---|---|---|---|---|---|---|---|
| 코스피 갭다운 | 갭>=1.5% | 64 | -0.37 | -0.30 | 2.56 | [-1.01, 0.26] | 차이 없음 |
| | 갭>=3% | 18 | -1.40 | -1.45 | 3.06 | [-2.83, -0.02] | 경계(미보정, n 작음) |
| | 레인지>=2x | 21 | -1.99 | -2.04 | 3.79 | [-3.59, -0.40] | 미보정 유의 |
| | C 급락다음날 | 26 | -0.52 | 0.04 | 3.38 | [-1.85, 0.72] | 차이 없음 |
| 코스피 갭업 | 갭>=1.5% | 76 | +0.24 | +0.09 | 1.96 | [-0.27, 0.62] | 차이 없음 |
| | 갭>=3% | 21 | +0.79 | +0.23 | 2.39 | [-0.26, 1.76] | 차이 없음 |
| | 레인지>=2x | 17 | +0.58 | -0.33 | 5.41 | [-1.72, 3.23] | 차이 없음 |
| 코스닥 갭다운 | 갭>=1.5% | 45 | -1.11 | -0.69 | 3.23 | [-2.01, -0.10] | 미보정 유의(경계) |
| | 레인지>=2x | 19 | -2.39 | -2.25 | 3.71 | [-4.06, -0.81] | 미보정 유의 |
| 코스닥 갭업 | 갭>=1.5% | 43 | +0.93 | +0.57 | 2.54 | [0.15, 1.67] | 미보정 유의(경계) |
| | 갭>=2% | 20 | +1.33 | +0.61 | 3.00 | [0.07, 2.62] | 미보정 유의(경계) |

- **분산(sd)은 일관되게 평소일의 2~4배** (예: 코스피 갭다운 평소 0.89 vs 갭>=1.5% 2.56). 이것이 가장 안정적으로 보이는 차이 — 단 정의에 갭/레인지 크기가 이미 들어가 있어 어느 정도 순환적.
- **평균 방향 차이는 대부분 유의하지 않다.** 미보정 유의 항목도 64회 비교 중 일부이고 CI 하한이 0에 붙어 있어 다중비교 보정 시 사라질 가능성이 높다. 방향성(갭다운 후 추가 하락 vs 되돌림)을 주장할 근거 없음.
- 레인지 정의(R)의 갭다운 o2c 음수는 **정의의 순환(당일 하락이 레인지를 키움 = 사후 판정)** 이라 시초 시점에 쓸 수 없다. 갭 정의(G)만 시초에 알 수 있다.
- 되돌림 근사: 고변동일의 '저가 대비 종가 반등폭'(코스피 갭다운 1.4~2.5% vs 평소 0.65%)과 레인지 배율(1.3~2.7x vs 0.9x)이 큰 것은 당연히 레인지가 커서 생긴 결과. 시가 위치(0=저가,1=고가)는 갭>=1.5% 코스피 0.51 vs 평소 0.52로 **시가가 저가/고가 근처에서 형성되는 경향은 없음**.
- 다음날 연속성: 다음날 갭·o2c 모두 평균차 CI가 0을 포함(코스피 급락 다음날 다음갭 +1.07 vs 평소 +0.12가 가장 눈에 띄나 다음날 o2c는 CI [-0.17, 1.64]). 표본 n<=30대로 **차이 없음/표본 부족**.
- 수급: 코스피 갭>=1.5%에서 외국인 순매수가 갭과 같은 방향 75%(평소일 64%), 기관 66%(평소 67%). 이 부호는 장마감 확정치라 시초에 모름. 같은/반대 방향별 다음날 o2c 차이는 전 항목 |t|<2 -> **수급 방향 일치가 이후 반등/지속을 예측한다는 근거 없음**.

**(A) 결과 3 — 0167A0 1분봉 구간(2026-08-24~11-05, 49거래일)**: 코스피 기준 고변동일(갭>=1.5% 또는 레인지>=1.5x) 26일 / 그 외 23일. 진입일 기준 거래 건수 — baseline 0.5%: 고변동 47 / 기타 37, 변동성비례(k=4,N=60): 47 / 36, 고정 1.0%: 42 / 33.
정의 충족일이 이 구간의 53%라 '평소일' 대비가 성립하지 않고(구간 전체가 고변동 국면), 표본·분류 모두 부족해 **성과 비교와 결론은 하지 않았다(건수만 보고)**.

**(B) 한계**
1. 일봉만: 장 초반 N분 변동성·되돌림을 직접 못 봄(지수 분봉 소스 없음). 시가->종가·고저 위치는 거친 근사.
2. 단일 국면 편향: 해당일의 70% 안팎이 2026년(급등락 국면). 연도별로 나눌 표본은 코스피 갭>=3% 등에서 2023~2025 합계 3일 수준. 국면이 바뀌면 결과가 뒤집힐 수 있음.
3. 다중비교 64회 무보정, 인접일 군집(자기상관)으로 실효 표본은 보고된 n보다 작음, 평균 차이의 t/CI는 독립 가정.
4. R·C' 정의는 사후/부분 사후 정보를 포함, 수급은 장마감 확정치 — 시초 시점 의사결정 입력이 아님.
5. 원인 태그(정책/전쟁 등)는 과거 부여 불가라 제외. **앞으로 `narrative_proposal`(현재 pending 7건) 이력이 쌓이면 '원인 유형별 고변동일' 별도 검증** 필요.

**(C) 규칙 후보 시사점(검증 전 아이디어, 규칙 변경 제안 아님)**
- 임계값 후보: 고정 % 갭보다 **직전 20일 평균 레인지 대비 상대 기준**이 국면 변화에 견고. 시초에 쓸 수 있는 것은 갭(예: 갭 크기 / 직전20일 평균 레인지)뿐.
- 데이터가 뒷받침하는 것: 고변동일의 **분산이 크다**(sd 2~4배) -> 노이즈 폭 대비 고정 0.5% 반납폭이 좁아지는 방향성 근거(§5.91의 변동성 비례 아이디어와 일관). 뒷받침하지 못하는 것: 갭 방향별 평균 수익/되돌림 예측(방향 판단), 수급 일치를 이용한 지속/반등 판단, 시가 위치 이용.
- 진입지연·포지션크기의 변동성 비례 조정은 일봉 연구로 직접 근거가 안 나온다(분산 증가 외 정보 없음).

**(D) 추가 검증 필요 항목**
1. 지수/ETF 장중 분봉 확보(수집 시작 후) 뒤 시초 N분 변동성 정의(예: 첫 30분 레인지/평균)와 이후 시간대 분포 비교.
2. 상대 임계값(갭/20일 평균 레인지) 후보별로 연도·국면 분할 안정성, 군집 보정(블록 부트스트랩).
3. 0167A0 외 종목/ETF의 갭일 반납폭 성과(표본 확대), 1분봉 누적 후 §5.91 변형과 결합 재평가.
4. `narrative_proposal` 승인/반려 이력과 고변동일의 대응 관계(원인 유형별) 누적 후 검증.

## 6.5 개발 진행 방식 (컨텍스트/토큰 운영)

- **계획·리뷰는 메인 세션, 코딩은 Sonnet 서브에이전트**: 위 표의 작업(1-1, 1-2, …)
  하나가 에이전트 1회 위임 단위. 에이전트 프롬프트에는 "PLAN.md §5.2/§5.3의 해당 부분 +
  완료 기준"만 전달해 자기완결로 실행
- 작업 간 의존이 없으면 병렬 위임 (예: 1-2와 1-4는 1-1 완료 후 동시 진행 가능)
- 각 작업 완료 시 에이전트가 **실행 검증**(완료 기준의 명령/호출)까지 마치고 결과만 보고
- 메인 세션은 큰 파일을 직접 읽지 않고 에이전트 보고 + 스모크 테스트로 확인

### Phase 5.93 — 지수·대표 ETF 1분봉 장중 적재 (2026-11-06)

**목적**: 5.92 고변동일 연구가 '지수 분봉이 DB에 없어 시초 N분 변동성을 직접 못 쟀다'는 한계를 가졌다. 분봉 소스가 과거를 무한정 주지 않으므로 지금부터 쌓는다. **순수 데이터 적재 — 매매 판정·킬스위치·실거래 규칙 무관.**

**소스(실호출 검증 2026-11-06)**: 키움 `ka20005`(업종분봉, 코스피 001/코스닥 101, 가격 ÷100 보정은 기존 `parse_minute_chart_rows`) + `ka10080`(ETF 069500 KODEX 200, 229200 KODEX 코스닥150 — ETF 코드에서도 정상 동작). 네이버 등 대안 불필요. 한 콜 900행(약 2.4거래일)이지만 `cont-yn/next-key` 연속조회로 더 과거까지 받는다. 09:00 봉 포함, 지수는 15:30~15:33(종가 단일가 구간) 봉까지, ETF는 15:35까지.
**0167A0**은 기존 `stock_intraday_history`(18:00 배치) 그대로 유지.

**스키마**: ETF는 `stocks` FK를 만족하므로 기존 `stock_intraday_bar` 재사용. 지수는 stocks 미등재 + 소수 2자리라 신규 `index_intraday_bar(code,date,time,OHLCV)` (alembic `a4c7e19b52d8`). `intraday_sample`은 OHLC가 없어 부적합.

**구현**: `collectors/market_minute_bars.py`(REGISTRY `market_minute_bars`, 18:00 본배치 제외, 수동 실행 가능), 스케줄러 평일 09:00~15:40 5분 간격(15:40 = 마감 후 보정). 평소엔 1페이지(4콜/5분)만 upsert, DB가 비었거나 공백이 있으면 DB 최신 일자까지(상한 40페이지) 거슬러 백필. 대상별 try/except 격리, 멱등 upsert. 테스트 `backend/tests/test_market_minute_bars.py`(파서 + 롤백 트랜잭션 upsert).

**백필 결과**: 4종목 각 36,000행(40페이지 상한에 도달) — 지수 2026-06-19~, 069500 2026-06-19~, 229200 2026-06-18~ (약 95거래일). **상한에서 끊긴 것이라 소스가 더 깊을 수 있다**(`BACKFILL_MAX_PAGES` 상향 후 수동 실행으로 확장 가능; 0167A0도 같은 방식으로 깊게 백필 가능).

**한계**: 5분 주기라 진행 중 봉은 최대 5분 지연(확정 봉은 다음 틱에 덮어써짐). 공휴일은 게이트가 없어 호출은 나가나 같은 키 덮어쓰기라 무해.

**다음 단계**: 이미 쌓인 약 95거래일 지수 1분봉으로 5.92의 시초 N분(5/10/30분) 변동성·갭 이후 구간 분포를 일봉 근사 없이 직접 재검증한다. 이력이 충분하므로 굳이 기다릴 필요는 없고, 신규 일자는 계속 누적된다.

### Phase 5.94 — 시초 정보(갭 + 초반 N분 변동성)로 고변동일 예측: 1분봉 재검증 (2026-11-06)

**실거래 규칙·킬스위치·수집기는 변경하지 않았다. 읽기 전용 연구.** 스크립트: `backend/scripts/opening_vol_study.py`
(재실행: `docker exec stock-backend-1 python -m scripts.opening_vol_study`, 약 2분; `--no-trail`이면 1)·4)만). 5.92의 '일봉만이라 시초 N분을 직접 못 쟀다' 한계를 5.93 분봉으로 해소.

**가설**: (H1) 갭만으로는 그날 변동성을 거의 못 맞히지만 장 시작 후 N분(5/10/15/30)의 실현변동성·레인지를 더하면 크게 개선된다. (H2) 초반 N분 변동성 상위 구간 진입 거래는 트레일 성과/변형 간 우열이 평소와 다르다. (H3) 고변동일 시초 N분 진입을 쉬면 이득이다.

**(A) 데이터 점검**
- 지수 001/101 각 36,029행 95거래일(2026-06-19~11-06), ETF 069500/229200 36,028행, 0167A0 18,675행(49일, 08-24~11-05; 11-06은 18:00 배치 전이라 없음). 시간대는 KST 'HHMM'.
- 첫 봉 09:00: 지수 94/95일(06-19는 10:23 시작 부분일 -> 제외), 069500은 07-31(09:02 시작) 추가 제외, 229200은 06-18 제외. 일봉(`index_ohlcv`) 대조: 시가·종가 불일치(>0.2%) 0건 -> 분봉 품질 양호. 지수는 15:30~15:33(종가 단일가), ETF는 15:35까지.
- **중간 결측**: 지수 코스피에 정확히 29분짜리 연속 공백이 8일(06-23·06-26·07-07·07-13·07-28·07-29·10-15·**11-06**), 코스닥 3일. 원인 미확정(수집 공백 가능성). 초반 윈도우를 침범한 날은 11-06 하나뿐이며 표준 정의에서 제외, 나머지는 장 초반 윈도우에 영향 없음. 15:20~15:29 공백은 종가 단일가라 정상.
- **11-06 코스피**: 09:00 시가 5,263 -> 09:02 봉 저가 4,911(-8.8%, 전일 종가 5,383.8 대비) 직후 09:03~09:32 봉이 없고(069500·229200도 동일, 코스닥 지수는 연속) 09:33 재개. 코스피 서킷브레이커(20분 정지+10분 단일가) 패턴과 일치하지만 DB만으로 확정할 수 없다.

**(B) 방법**
- 갭 = 09:00 봉 시가 / 전일 종가(index_ohlcv) -1. 초반 N분 레인지 = (고-저)/전일종가, 실현변동성 rv = 1분 로그수익률 제곱합의 제곱근(%). 결과변수: ①나머지 구간(09:00+N~종가) 레인지 ②나머지 실현변동성 ③당일 레인지 / 직전 20일 평균 일레인지(③은 초반 N분이 결과에 포함돼 기계적 상관이 섞임).
- 모델(로그-로그 OLS): A 갭만 / B 갭+rv / R rv만 / C 20일평균(국면) / D 20일평균+갭 / E 20일평균+갭+rv. 보고: R², 조정 R², 시간순 10분할 교차검증 R²(cvR²), 상위20% vs 나머지, Spearman. CI는 5일 블록 부트스트랩(인접일 군집 반영).
- 트레일: §5.91과 동일 진입/손절/전환 규칙(`nq_trail_backtest`)을 069500·229200·0167A0 전체 구간에 적용(진입신호는 최근 120봉 창으로 계산, 전체 창과 동일함을 앞 3,000봉에서 검증). 진입 규칙은 가격·거래량 기반이라 3종목 모두 계산은 정의되나 **실거래는 0167A0만**이고 069500/229200은 유동성·호가 구조가 달라 일반화 근거가 아니다. 변형 3종(baseline 0.5 / 변동성비례 k=4,N=60 / 고정 1.0), 상위 30%(종목별 전체표본 분위수 -> 약한 look-ahead) vs 나머지, 진입일 귀속.

**(C) 결과 1 — 예측력 (나머지 실현변동성, 로그 OLS, 코스피 93일 / 코스닥 94일; cvR² 발췌)**

| 시장 N분 | A 갭만 | B 갭+rv | D 20일평균+갭 | E 20일평균+갭+rv | rv만 Spearman [95% CI] | 예측 상위20% 중 실제 상위20% |
|---|---|---|---|---|---|---|
| 코스피 5 | -0.00 | 0.47 | 0.31 | 0.52 | 0.76 [0.62,0.81] | 68% |
| 코스피 15 | -0.00 | 0.51 | 0.30 | 0.55 | 0.82 [0.68,0.87] | 68% |
| 코스피 30 | +0.00 | 0.61 | 0.31 | 0.62 | 0.87 [0.75,0.90] | 79% |
| 코스닥 5 | +0.05 | 0.53 | 0.27 | 0.54 | 0.70 [0.51,0.82] | 47% |
| 코스닥 15 | +0.05 | 0.68 | 0.27 | 0.67 | 0.81 [0.66,0.88] | 63% |
| 코스닥 30 | +0.04 | 0.75 | 0.26 | 0.73 | 0.85 [0.72,0.91] | 68% |

- **갭만(A)**: cvR² ≈ 0(-0.05~+0.05), 갭 Spearman +0.17~0.24(CI가 0을 포함하거나 경계) -> 갭 크기는 그날 나머지 변동성을 거의 설명 못 한다. 포착률도 우연(20%) 이하~비슷(11~21%).
- **갭+초반 N분(B)**: 모든 N·시장·결과변수에서 cvR² 크게 상승(나머지 rv: 코스피 0.46->0.61, 코스닥 0.53->0.75). 갭 대비 개선 ΔMSE 블록부트 CI가 전 조합에서 0 위. 효과는 N이 길수록 커지지만 N=30분은 그만큼 시간이 지난 뒤라 실행 가능성이 줄어든다(N=5분만으로도 코스피 0.47, 코스닥 0.53).
- **직전 20일 평균 레인지(C, 전일 정보)와 비교**: C만으로도 cvR² 0.27~0.34로 꽤 설명하고, 거기에 갭을 더해도(D) 오히려 낮아진다(갭은 순잡음). 초반 N분을 더한(E) 증분도 CI가 0 위(코스피 ΔMSE +0.04~0.08, 코스닥 +0.06~0.12)지만, 그러나 rv만(R)의 R² 대비 20일 평균(E)의 추가분은 +0.02~0.05 수준(예: 코스피 N=30 0.627->0.677, 코스닥 N=30 0.736->0.746)이라 초반 변동성이 있으면 전일 정보의 한계 기여는 작다.
- 결과변수 ③(당일 레인지/20일 평균)은 상대적으로 약함: rv Spearman 0.26~0.43(CI 하한 0.05~0.21), 예측 상위20% 중 실제 상위20% 32~42%. 초반 N분이 결과에 포함되는 기계적 상관을 감안하면 이 수치도 과대일 수 있다.
- **상위20%(rv 상위) vs 나머지** (나머지 레인지 평균, 코스피 N=15): 5.92% vs 3.33% (차 +2.58, CI [1.51,3.81]); 갭 상위20%는 3.48 vs 3.96 (차 -0.47, CI [-1.36,0.31], 차이 없음).
- 비교 횟수: 시장당 모델 72개 + 상관/분위 다수. 다중비교 미보정이지만 신호가 모든 조합에서 같은 방향·큰 효과라 소수 비교의 우연으로 보기 어렵다. 그러나 **독립 표본은 95일, 인접일 군집**(변동성 군집이 크다)이라 실효 표본은 더 작다.

**(C) 결과 2 — ETF 트레일: 초반 N분 변동성 상위 30% 진입일 vs 나머지 (3종목 합, 진입 거래 n=403, 수익률 %/건, 슬리피지·수수료 미반영)**

| N | 변형 | 상위 n/평균 | 나머지 n/평균 | DiD(변형-baseline의 상위-나머지) 95% CI |
|---|---|---|---|---|
| 10 | baseline 0.5 | 150 / +0.136 | 253 / -0.246 | (상위-나머지 평균차 +0.38 CI [-0.33,1.71]) |
| 10 | 변동성비례 k4N60 | 148 / +0.192 | 252 / -0.223 | +0.077 [-0.150,0.357] |
| 10 | 고정 1.0 | 140 / +0.137 | 218 / -0.322 | +0.031 [-0.381,0.519] |
| 30 | baseline 0.5 | 155 / +0.074 | 248 / -0.216 | (평균차 +0.29 CI [-0.35,1.40]) |
| 30 | 변동성비례 k4N60 | 152 / +0.125 | 248 / -0.189 | +0.064 [-0.170,0.336] |
| 30 | 고정 1.0 | 144 / +0.062 | 214 / -0.280 | +0.004 [-0.375,0.446] |

- N=5/15도 동일 양상(평균차 +0.17~0.21, DiD CI 전부 0 포함). 종목별(069500/229200/0167A0) 분리 결과는 이번 출력에 넣지 않았다(표본 더 작음).
- 상위 구간 평균 거래수익이 나머지보다 높아 보이나(+0.0~0.14 vs -0.2) CI가 0을 포함한다. 변동성비례·고정 1.0이 baseline보다 나은 정도가 상위/나머지에서 다르다는 증거도 없다 -> **차이 없음/표본 부족**. 전체 합계 -40.6(baseline)/-27.3(변동성비례)/-51.2(고정 1.0)로 이 3종목·95일에서는 모든 변형이 마이너스이며, 변동성비례가 상대적으로 낫다는 §5.91 경향은 유지되나 통계적으로 확정 못 한다.
- 거래는 3종목이 같은 날 동시에 발생하므로(상관 큼) n=403은 독립 표본이 아니다. 종목 확대 효과는 사실상 날짜 수(0167A0 49일 -> 약 95일)뿐.

**(C) 결과 3 — 시초 N분 신규 진입 휴식 (baseline 0.5 기준, 3종목 합; 다른 변형도 같은 방향)**

| 라벨 | N | 고변동일 초반 진입 n/평균 | 이후 진입 n/평균 | 차이 CI | 판정 |
|---|---|---|---|---|---|
| 갭 상위30% (09:00에 알 수 있음, 실행 가능) | 5/10/15 | 8 / +0.46 | 121 / -0.10 | +0.56 [-0.60,1.73] | 표본 부족(초반 진입 n=8) |
| 갭 상위30% | 30 | 11 / +0.26 | 118 / -0.10 | +0.35 [-0.60,1.30] | 표본 부족 |
| rv 상위30% (사후 라벨, 실행 불가) | 10 | 9 / -0.35 | 141 / +0.17 | -0.51 [-1.38,0.45] | 표본 부족 |
| rv 상위30% (사후 라벨) | 15 | 9 / -0.80 | 146 / +0.08 | -0.87 [-1.61,-0.17] | 미보정 경계 |

- 갭 기준 휴식은 오히려 초반 진입이 평균 양(+)이라 '쉬는 게 이득'이라는 근거가 없다(n=8~11, CI가 크게 0을 포함). 막고 다시 돌린 백테스트 누적 차이도 N=10: -0.21(baseline)/-1.70(변동성비례)/+1.78(고정 1.0), N=30: +0.49/-0.97/+3.19 로 변형마다 부호가 엇갈려 방향이 없다.
- 초반 변동성 상위 라벨은 N분이 끝나야 알 수 있어 '쉬는 규칙'이 아니다. 해당 구간에 이미 진입한 거래만 보면 고정 1.0의 초반 진입 평균이 -0.96~-1.17%/건(N=5/10/15, n=5~7건)이고 이후 진입과의 차이 CI가 0 미만으로 보이지만, 사후 라벨 + 12개 조합 비교 + 소표본이므로 **우연 가능성이 높아 결론으로 쓰지 않는다**.

**(C) 결과 4 — 사례**

| 날짜 | 시장 | 갭 (백분위) | 초반 N분 | 나머지/당일 | 판정 |
|---|---|---|---|---|---|
| 11-05 | 코스피 | -1.82% (57, 평범) | rv5/10/15/30 = 0.36/0.61/0.75/0.94% -> 백분위 23~42 (비상위) | 나머지 레인지 4.2~3.5%, rv 2.4~2.6%(고변동), 당일 4.39% (평균 대비 1.11배) | **초반 N분으로는 못 잡음**: 시초는 평범했고 하락은 장중 내내 누적 |
| 11-05 | 코스닥 | -0.20% (8) | rv 0.89~1.25% -> 백분위 61~75 (비상위) | 당일 6.11% (1.72배) | 못 잡음(상위20% 기준 미달) |
| 11-06 | 코스피 | -2.24% (65) | 09:02 봉까지 3분 만에 -8.8%, 부분계산 rv 6.95% (백분위 99, 09:03~09:32 결측) | 당일 레인지 6.65% (1.64배) | **잡음**(단 결측 때문에 표준 정의 불가, 부분계산) |
| 11-06 | 코스닥 | -3.53% (99) | rv5/10/15/30 = 3.16/3.19/3.26/3.33% (백분위 100) | 당일 4.24% (1.14배) | 갭과 초반 N분 모두 상위 -> 잡음 |

- 이 사례는 정의의 장단점을 같이 보여준다: 급변이 시초 직후에 몰린 날(11-06)은 갭·초반 N분 모두에서 잡히고, 급락이 서서히 누적된 날(11-05 코스피)은 시초 정보로 예측 못 한다. 백분위는 직전 날만으로 계산한 값도 거의 같다(사후편향 작음). ETF: 069500 11-06 시가 갭 -8.92%, 229200 -7.08%(초반 N분은 코스피 결측과 동일 구간 결측), 0167A0 11-06은 분봉 미적재.

**(D) 통계적 판정**
- 확실히 말할 수 있는 것: 이 표본(2026-06~11)에서 **갭만으로는 하루 변동성을 못 맞히고, 장 시작 후 5분만 지나도 실현변동성·레인지가 훨씬 잘 맞힌다**(cvR²·블록부트 CI 모두 일관). 전일 20일 평균 레인지와는 대체 관계가 크다.
- 말할 수 없는 것: 트레일 반납폭(변동성비례/고정 1.0)의 상대 우열이 초반 변동성에 따라 달라진다는 점, 초반 진입을 쉬면 이득이라는 점 -> 차이 없음/표본 부족.

**(E) 한계**
1. 단일 국면(코스피 5,000대 급등락기, 평균 일레인지 약 3~4%) 약 95거래일. 국면이 다르면 상관 구조·변동성 수준이 달라질 수 있다.
2. 인접일 군집(변동성 군집) -> 블록 5일 부트스트랩으로 일부 반영했으나 블록 길이 선택에 민감하고 실효 표본은 보고된 n보다 작다. 10분할 CV도 시간 인접 구간으로 나눴지만 군집을 완전히 제거하진 못함.
3. 다중비교 미보정(N 4 x 시장 2 x 결과변수 3 x 모델 6 + 트레일 변형·분할 수십 개).
4. 결과변수 ③은 초반 N분이 결과에 포함(기계적), ①②는 N이 클수록 나머지 구간이 짧아져 분산이 달라짐. 결측 분 처리(수익률 폐기)로 결측일 rv가 소폭 낮아질 수 있음.
5. 트레일: close-only 판정, 슬리피지·수수료 미반영, 상위 구간 임계값은 전체 표본 분위수(look-ahead), 거래가 종목 간·일 간 상관, 069500/229200은 실거래 대상이 아님, 진입일 귀속(보유 중 변동성 변화는 무시), 3종목 모두 누적 마이너스인 국면.
6. 11-06 코스피 초반 결측 구간(서킷브레이커 추정, 미확정)은 표준 정의로 처리 불가.

**(F) 시사점 (규칙 변경 제안 아님)**
- '고변동일' 판단 입력으로 갭보다는 **장 시작 후 N분(5~15분) 실현변동성**이 정보가 있다는 점이 확인됨. 단 이를 트레일 폭/진입 휴식에 쓰면 이득이라는 증거는 아직 없음(차이 없음).
- 5.91의 '변동성 비례 반납폭이 baseline보다 낫다' 경향은 이번 3종목·95일에서도 같은 방향(합계 -27.3 vs -40.6)이나 유의하지 않음.

**(G) 실거래 반영 전 체크리스트 (추가 검증 필요)**
1. 다른 국면(저변동 구간) 분봉 확보 후 상관/ cvR² 재현 여부(5.93 `BACKFILL_MAX_PAGES` 상향으로 더 과거 확보 가능한지 확인).
2. 트레일 비교는 look-ahead 없는 임계값(전일까지 분위수, 롤링)과 종목별 분리 결과로 재검증, 진입일 귀속 대신 청산 시점 변동성 기준도 비교.
3. 실행 가능한 규칙만 대상: 'N분 시점에 알 수 있는 rv' 기준으로 N분 이후 진입/반납폭만 바꾸는 시나리오(휴식은 N분 이전 진입 자체가 대상이라 불가).
4. 11-06 같은 거래 정지/결측일은 분봉 결측과 구분(서킷브레이커 여부 확인, 수집 공백이면 재수집).
5. 슬리피지·수수료·호가 단위 반영, 0167A0 신규 일자 누적 후 1분봉 연구 재실행.
6. `narrative_proposal` 원인 유형과 초반 변동성 상위일의 대응 관계(5.92 (D)-4 이월).

### Phase 5.95 — 오늘 변동성 레짐 표시 (대시보드, 2026-11-06)

**표시 전용 — 매매 판정·킬스위치·실거래 규칙과 연결하지 않는다.** 근거는 §5.94(갭만으로는 못 맞히고 장 시작 후 5~30분 실현변동성 rv가 당일 나머지 변동성을 설명: 코스피 5분 cvR² 0.47/30분 0.61, 코스닥 0.53/0.75).

- **공통 모듈** `backend/app/quant/opening_vol.py`: rv 정의(1분 로그수익률 제곱합의 제곱근, 첫 기준=09:00 시가, 2분 이상 간격 수익률 폐기, 15:19/20->15:30 단일가 점프 유지), `day_features`, `build_daily_context`(전일 종가·직전 20일 평균 레인지), 백분위(strict <), 라벨 경계, 대시보드 스냅샷. `scripts/opening_vol_study.py`는 이 모듈을 import하도록 바꿨고 `--no-trail` 출력이 변경 전과 diff 0임을 확인(시드 고정).
- **API** `GET /api/markets/vol-regime`(markets 라우터): 코스피 001/코스닥 101의 최신 거래일 분봉(오늘 없으면 최근 거래일, `is_today=false`+경고). 시장별 갭, 5/15/30분 rv(status ok/partial/pending)·백분위·표본 일수, 오늘 레인지/20일 평균 배율, 라벨(calm<40/normal<80/high>=80, 가장 긴 **완전** 윈도우 기준; 아직 N분 전이면 wait; 초반 윈도우에 분봉 결측이 있으면 라벨을 만들지 않고 partial), 경고 목록, `disclaimer`, `as_of`. 응답 60초 캐시 + 과거 rv 분포는 (시장, 대상일)별 1시간 캐시.
- **프론트** `VolRegimeCard.jsx`: 지수 섹션 위 카드, 1분 폴링 티어에 편입(마감 후 마지막 값 유지), 평온/보통=회색, 고변동=주황(badge-warn), 부분계산/대기=점선 회색(방향색과 분리), 설명 모달(정의·근거·한계·매매 신호 아님). STATIC_DATA에서 숨김.
- **실검증(2026-11-06 장 마감 후)**: 코스피 label=partial(09:03~09:32 29분 공백이 5/15/30분 윈도우를 모두 침범, 부분 rv 6.95% P99로 표시하되 라벨 없음, 레인지 1.64배), 코스닥 label=high(rv5/15/30 = 3.16/3.26/3.33%, 전부 P100, 갭 -3.53%, 레인지 1.14배). §5.94 사례 표와 일치.
- **테스트** `tests/test_opening_vol.py`(순수 함수), `tests/test_markets_vol_regime_router.py`(DB 미사용).
- **한계**: 약 95거래일·단일 국면, 슬리피지 미반영, 11-05 코스피처럼 장중 누적 급락은 시초로 못 잡음, 백분위는 표본 군집(인접일) 때문에 정밀한 확률이 아님, 공백 원인(서킷브레이커 vs 수집 공백) 미확정, 분봉은 5분 주기 수집이라 장중 최대 5분 지연.

### Phase 5.96 — 공통 버튼 시스템 + 디자인 가이드 (프론트, 2026-11-08)

`index.css`에 `.btn`(+primary/secondary/ghost/danger/link, `-sm`) 정의, 내러티브 탭·TOP5 더보기·변동성 레짐 안내 버튼에 적용. 가이드는 `frontend/DESIGN.md`. 스타일만 변경, 기능·API 불변.

### Phase 5.97 — 모바일형 디자인 시범 (프론트, 2026-11-08)

토스/네이버 증권형 방향 시범: Pretendard(npm `pretendard`, 가변 dynamic-subset self-host), 간격/타입 토큰, `MetricTile`(핵심 숫자+▲▼ 등락), 변동성 레짐 카드 요약/접기, 내러티브 탭 리스트화·스켈레톤·빈/에러 상태. 대상은 대시보드 최상단 + 내러티브 탭뿐이며 스타일/표현만 변경(기능·API 불변). 기록과 체크리스트는 `frontend/DESIGN.md` '모바일형 방향(시범)'.

### Phase 5.98 — 에이전트 규칙(CLAUDE.md) + 디자인 가이드 보강 (문서, 2026-11-08)

저장소 루트 `CLAUDE.md` 신설(UI 가이드 준수·실거래 안전·컨테이너·단위 규칙). `frontend/DESIGN.md`에 사용 맥락·엘리베이션·모션·문구 톤·하드 게이트·목적 테스트 절 추가(anti-slop 아이디어 흡수, MIT). 문서 변경 + 모바일(≤640px) 터치 영역 44px 반영: `.btn` 높이 44px, `.btn-sm`/`.btn-link`는 시각 32px 유지 + `::after` 투명 확장(index.css). 데스크톱 불변. 390px에서 확장 영역 44px 측정 확인.

### Phase 5.99 — 스켈핑 후보 유효성 점검 + 개편 방향 결정 (조사/결정 기록, 2026-11-09)

**코드 변경 없음(조사·결정 기록).** 계기: 사용자 지적 "스켈핑 후보가 도움이 안 되고 추천 이유도 모르겠다 / 테마 주도 후보(예: 데이터센터 이슈로 수급 쏠린 네이버)가 낫지 않나".

**(0) 부수 확인 — 11-09 자동매매 미동작**: 고장 아님. 킬스위치 on·idle, 수집 잡 정상. 오늘 1분봉으로 봉 단위 재현 시 골든크로스(lookback 포함) 18봉/거래량급증 36봉이 있었으나 동시 성립 0봉이라 진입 조건 미충족. idle 미충족은 로그를 남기지 않는 설계(`auto_trade_log` 마지막 행은 11-06 `entry_blocked_risk`). 규칙·킬스위치는 변경하지 않음.

**(1) 현행 스켈핑 후보 사후 성과** — `scalp_pick` 3,419건(2026-07-21~11-09), 진입 시 등락률 대비 이후 등락률 차이(근사, 수수료·세금·슬리피지 미반영):

| 후보 등장 시 당일 등락률 | 건수 | 마감까지 평균 | 오른 비율 |
|---|---|---|---|
| 하락 중 | 600 | +2.9%p | 53% |
| 0~3% | 468 | -0.9%p | 40% |
| 3~8% | 428 | -1.4%p | 37% |
| 8~15% | 795 | -3.2%p | 31% |
| 15%+ | 1,128 | -7.0%p | 26% |

전체 마감까지 -2.9%p/35%. 순위 1~3위는 -8.1%p(관심순위 편입 시 -4.2%p). 시간대별로 뚜렷한 좋은 구간 없음(타이밍이 아니라 후보 종류의 문제). 원인: 점수에 `abs(등락률)`이 들어가 이미 급등한 종목이 상위 → 추격 매수 목록이 됨. 점수는 "돈·관심이 몰린 정도"일 뿐 진입 시점·손절 기준·이유 문장이 없고 가중치(수급 .40/등락 .20/회전 .20/거래대금순위 .10/관심 .10)는 코드 주석대로 "검증 안 된 첫 배정".

**(2) 수급 기반 일봉 검증** — 거래대금 상위 200 개별주(ETF·상하한가 근접 제외), 2026-03-16~11-05 159거래일 31,393건. D일 외국인+기관계 순매수로 선정 → D+1 시가 매수·종가 매도(스켈핑 근사):

| 선정 기준 | 건수 | 시가→종가 | 오른 비율 |
|---|---|---|---|
| 유니버스 전체(기준선) | 31,393 | -0.48% | 42% |
| 수급 금액 top20 | 3,180 | -0.52% | 42% |
| 등락률 top20(현행 유사) | 3,183 | -0.97% | 39% |
| 3일 연속 순매수+3일 누적 top20+당일 3%↑ | 613 | -0.95% | 38% |
| **거래대금 대비 수급 비중 top20 + 당일 3% 미만** | 1,413 | **-0.01%** | 47% |

해석: 수급 *금액*만으로는 이득 없음(대형주가 상위 점유). 이미 오른 종목은 불리. "거래대금 대비 수급 비중이 크고 아직 덜 오른" 조합만 기준선 대비 약 +0.5%p 우위이며 월별 9개월 중 8개월 기준선 상회(9월만 -0.10 vs -0.02). **다만 절대 수익은 0 근처 — 왕복 비용(약 0.2~0.25%)을 빼면 손실.** "사면 돈 된다"가 아니라 "후보를 이 조건으로 거르면 덜 손해 본다" 수준.

**(3) 한계**: 일봉 근사(진입 D+1 시가·종가 청산 가정, 장중 타이밍 미반영), 하락장 편향 기간(기준선 자체가 -0.48%), 단일 국면, `scalp_pick`에는 당시 수급이 저장되지 않아 현행 점수의 수급 요소 단독 검증은 못 함, `stock_ohlcv.value` 비어 있어 `close*volume`으로 유동성 대용. **테마 주도 가설은 미검증** — 종목↔테마 편입 매핑이 DB에 없음(`group_snapshot`은 테마 등락률뿐, 그룹 상세 크롤링은 345회 호출 2~3분이라 장중 부적합).

**(4) 결정**:
1. 현행 스켈핑 점수를 그대로 더 개발하지 않는다(추격 편향이 구조적). 개편 방향은 "거래대금 대비 수급 비중 + 덜 오른 종목" 중심, 추격 구간(+15%↑) 경고, 점수 구성 요소별 기여도를 이유 문장으로 노출.
2. 테마 주도 후보는 방향상 유망하나 **먼저 검증**한다: 테마 편입 종목을 하루 1회 배치로 수집 → "같은 테마 안에서 수급 비중 상위 종목이 복수"인 경우를 (2)와 같은 방식으로 백테스트. 대형주(네이버 등)는 테마 초반에 이미 반영되므로 "테마 선정 → 그 안의 덜 오른 종목" 2단계 필터 필요.
3. 신규 점수는 현행과 나란히 `scalp_pick`류로 병행 추적 후 비교(자동매매 규칙과는 연결하지 않음).

**(5) 다음 작업(미착수)**: ① 점수 개편안 + 병행 추적 테이블, ② 테마 편입 종목 배치 수집, ③ 테마 주도 백테스트, ④ UI 이유 문장·추격 경고(UI 작업 시 `frontend/DESIGN.md` 준수, 스크린샷 확인).

### Phase 5.100 — 만기 사이클 누적 수급 (2026-11-10 사용자 요청)

K200 선물 만기(둘째 목요일) 사이클 기준으로 외국인·기관계·개인의 **선물 순매수** 누적을 보여준다. 새 수집 없음(`market_flow` market='k200_futures', source='naver', 2023-07-20~). 사이클 = 직전 만기 익일 ~ 만기 당일(만기일은 해당 사이클에 포함).

| # | 작업 | 상태 |
|---|---|---|
| 1 | `backend/app/quant/expiry_cumulative.py` — 순수 함수 `aggregate_expiry_cumulative` + 세션 래퍼 `compute_expiry_cumulative`(현재 사이클 합계·일자별 누적 곡선, 최근 N=6 완료 사이클) | 완료 |
| 2 | `GET /api/markets/basis/expiry-cumulative` (`routers/basis.py`, 캐시 없음) | 완료 |
| 3 | 프런트: `fetchExpiryCumulative`, 다음 만기 타일에 사이클 누적 한 줄(외인/기관, 억/조, ▲▼), `ExpiryPatternModal` 상단 섹션(사이클 선택 칩 + `ExpiryCumulativeChart` + 사이클별 합계 표) | 완료 |
| 4 | 단위테스트 `tests/test_expiry_cumulative.py`(사이클 경계·만기 당일·데이터 없는 사이클) + 실DB 대조(현재 사이클 2026-10-12~11-09, 21거래일, 외 +7,003,400 / 기관 -6,654,500 / 개인 -287,200 백만원 일치) | 완료 |
| 5 | Playwright 라이트/다크 × 390/1280 스크린샷 확인 | 미실시(환경에 Playwright 없음) |

**정직한 요약**: 선물 순매수 기준이며 옵션 수급은 수집하지 않아 "양손" 중 한 손만 본 값이다(UI에 '선물 기준, 옵션 아님' 명시). 사이클 누적이 이후 방향을 예고하는지는 **검증하지 않았다** — 관찰 통계일 뿐 매매 신호가 아니다. 데이터 시작(2023-07-20) 이전에 걸친 부분 사이클과 데이터가 없는 사이클은 완료 목록에서 제외한다.

### Phase 5.101 — 현물 누적 수급 + 기간 선택 (2026-11-10 사용자 요청)

5.100을 확장: 같은 기간의 **현물 순매수**(`market_flow` kospi/kosdaq, source='kiwoom')와 해당 지수 등락률(`index_ohlcv` 종가)을 함께 보여주고, 사이클 외에 최근 N거래일·고점 이후 기간을 고를 수 있게 했다. 새 수집 없음.

| # | 작업 | 상태 |
|---|---|---|
| 1 | `quant/expiry_cumulative.py` — 사이클 항목에 `spot_totals`/곡선 `spot_*`/`index_pct`(구간 직전 종가 대비 %) 추가(선물 필드 불변), 순수 함수 `build_recent_window`·`build_peak_window` + 세션 래퍼에 `market`/`mode`/`days` | 완료 |
| 2 | `GET /api/markets/basis/expiry-cumulative?market=kospi\|kosdaq&mode=cycle\|recent\|peak&days=N`(잘못된 값 422). 고점 = 최근 120거래일 종가 최고일(동률은 늦은 날), 구간은 그 다음 날~오늘, 등락률 기준은 고점 종가 | 완료 |
| 3 | 프런트: 모달에 시장 토글·기관 포함 토글·기간 칩(사이클/20/60/120일/고점 이후), 차트에 외인 현물·선물 + 보조축 지수 등락률(중립색 얇은 선), 현·선 방향 엇갈림 관찰 문구, 고점 이후 모드는 고점 날짜·고점 대비 등락률 표시. 다음 만기 타일에 현물 외인 누적 줄 추가 | 완료 |
| 4 | 단위테스트 추가(현물·지수 등락률, 현물 없음, 최근N 경계·데이터 부족, 고점 이후·고점=오늘·종가 없음·탐색 범위) — 10건 통과. 기존 실패 3건(`test_market_minute_bars.py::test_upsert_idempotent_rolled_back`, `test_markets_positioning_hitrate_router.py` 2건)과 킬스위치 가드 ERROR는 변경 전에도 동일 | 완료 |
| 5 | 실DB 대조: 코드 결과는 DB 직접 합계와 일치(현재 사이클 코스피 외 -26,788,100 / 기관 +10,648,000 / 개인 +7,938,000, 직전 사이클 지수 -5.8%). 요청서 기대값(-29,277,900 등)과는 **불일치** — DB 합계와 다름(원인 미확인) | 부분 |
| 6 | Playwright 라이트/다크 × 390/1280 스크린샷 확인(타일·모달·고점 이후), 가로 오버플로 없음 | 완료 |

**정직한 요약**: 수급과 지수 등락률을 **같은 기간에 나란히 둔 비교**일 뿐이며 인과 관계나 이후 방향을 뜻하지 않는다. 현물은 키움 시장 합계, 선물은 K200 선물(옵션 아님)로 출처·범위가 다르다. 고점 이후 구간은 고점 선택 기준(120거래일)에 따라 크게 달라진다. 매매 신호 아님.


### Phase 5.102 — 휴장일 유령 수급 행 차단 (2026-11-10)

**원인 (코드로 확인)**: `collectors/market_flow.py`는 키움 `ka10051`에 `base_dt=요청일`을 넘기고 응답을 그 날짜로 upsert한다. `ka10051`은 비영업일 `base_dt`에 에러 없이 **직전 확정치를 그대로** 돌려주고(`clients/kiwoom.py` docstring 2026-07-18 토요일 실측), 응답 필드에 실제 기준일이 없어 요청일과 대조할 수 없다. 그래서 휴장일 날짜로 전 거래일 값이 저장됐다. `sector_flow`도 같은 응답에서 적재하므로 같은 유령이 생겼다.

**정리 이력**: 유령 행 1,560행(kospi/kosdaq 각 780행, 60일, 2023-08-15~2026-10-09)을 백업 테이블 `market_flow_ghost_backup_20261110`에 복사한 뒤 `market_flow`에서 삭제(사용자 승인). 백업은 보존한다.

| # | 작업 | 상태 |
|---|---|---|
| 1 | `backend/app/krx_calendar.py` 신설 — `is_krx_closed(date)`: 토/일 + 날짜 고정 휴장일(1/1·3/1·5/1·5/5·6/6·8/15·10/3·10/9·12/25·12/31) + 실측 비고정 휴장일(위 60일) | 완료 |
| 2 | `market_flow.collect` 1차 가드: 휴장일이면 키움 호출 없이 로그 후 0행 반환 | 완료 |
| 3 | 2차 가드 `_is_copy_of_previous_day`: 응답 13분류가 DB의 직전 영업일 값과 전부 동일하면 해당 시장의 market_flow·sector_flow 적재를 건너뜀(달력에 없는 휴장일 대비). `index_ohlcv` 존재 여부에는 의존하지 않음 | 완료 |
| 4 | 단위테스트: `test_krx_calendar.py` 신설, `test_market_flow_collector.py`에 휴장일/주말/대체휴일 skip, 정상 거래일 적재, 직전일 복사 skip 추가(`FakeSession`이 SELECT 응답 지원) | 완료 |
| 5 | 다른 수집기 점검(읽기 전용, 변경 없음): `futures_flow`(네이버 3값 전부 0이면 None → 유령 0일), `program_flow`/`program_stock`/`short_selling_market`(응답 행의 자체 날짜로 적재 → 안전), `stock_flow`·`program_trade`·`short_selling_market`에 유령 날짜 0건. `sector_flow`는 `market_flow` 수집기가 적재하므로 위 가드로 함께 막힘 | 완료 |

**남은 위험 / 미결정**:
- `sector_flow`에 코스피·코스닥 지수 시세가 없는 날 7일(2026-06-03, 07-17, 08-17, 09-24, 09-25, 10-05, 10-09) 406행(코스피 27 + 코스닥 31 업종 x 7일)이 유령 의심으로 **남아 있다**(확인만, 삭제하지 않음). 삭제 여부는 사용자 결정.
- 최근 4일(8/17·9/24·10/5·10/9)은 유령 값이 전 거래일 값과 **달랐다** — 휴장일 날짜 행이 직전 거래일의 확정치(장 마감 후 갱신된 값)일 수 있다. 이 경우 직전 거래일 행이 장중 잠정치로 남아 있을 가능성이 있어 **직전 거래일 행을 휴장일 값으로 갱신할지는 미결정**.
- `market_breadth`에 휴장일(2026-08-17, 10-05, 10-09) 행이 3일 존재(미점검, 이번 범위 밖).
- 달력의 비고정 휴장일은 2026-11 이후분이 없다(설·추석·대체휴일). 매년 말 `krx_calendar._KNOWN_CLOSED`에 추가 필요. 누락분은 2차 가드가 잡지만, 직전 값과 다른 휴장일 응답(위 최근 4일 유형)은 못 잡는다.
- 실제 키움 호출 검증(휴장일 base_dt 응답 재확인)은 하지 않았다 — 단위테스트(모의 클라이언트)만 수행. 가드 적용 후 worker/backend 재시작함.

### Phase 5.103 — 외인 현물 매도 흡수율 + 사이클 라벨 (2026-11-10 사용자 요청)

5.100~5.102 확장. 응답에 이미 있는 현물·선물 누적만 사용(새 수집 없음, DB 읽기 전용).

| # | 작업 | 상태 |
|---|---|---|
| 1 | `quant/expiry_cumulative.py` — 순수 함수 `compute_absorption`(외인 현물 누적 < 0일 때 (기관+개인)/\|외인\|, 기관·개인 기여도 분해, 외인 순매수·0·현물 없음은 None), `pair_label`(현·선 부호 4종 + 해당없음), `inst_flip`(직전 완료 사이클 대비 기관 현물 부호 전환), `absorption_stats`(최소/중앙/최대/n) | 완료 |
| 2 | 사이클·구간(최근N/고점이후) 항목에 `absorption`·`pair_label` 추가, 사이클에는 `inst_flip`, 최상위에 `absorption_stats`(완료 사이클 최대 30개 기준, 외인 순매도 사이클만 표본). 기존 필드 불변 | 완료 |
| 3 | 모달: 현재/선택 구간 요약 한 줄("외인 -X조 순매도 중 기관·개인이 Y% 받아냄") + 과거 흡수율 범위(표본수 명시), 흡수율·외인 현·선 라벨·기관 부호 전환 표(390px에서 가로 스크롤 없이 줄바꿈, 기존 합계 표와 분리). 다음 만기 타일에는 "기관·개인 N% 흡수" 짧은 표기 | 완료 |
| 4 | 단위테스트 7건 추가(흡수율 기본/분해/외인 매수·0·없음 None/부호 상이, 라벨 4종, 부호 전환, 통계, 통합) | 완료 |
| 5 | 실DB 대조(코스피): 현재 사이클 2026-10-12~11-09 외인 -26,788,100 / 기관 +10,648,000 / 개인 +7,938,000 -> 흡수율 69.4%(기관 39.7% + 개인 29.6%). 직전 사이클(2026-10-08 만기) 외인 -27,576,800 / 기관 -3,559,300 / 개인 +5,807,800 -> 8.2%(기관 -12.9%, 개인 21.1%) | 완료 |
| 6 | Playwright 라이트/다크 x 390/1280(타일, 모달 사이클·코스닥+기관 포함·고점 이후) 확인, 페이지 가로 오버플로 없음 | 완료 |

**정직한 요약**: 흡수율은 "같은 기간 외인 현물 순매도를 기관·개인 순매수가 몇 % 상쇄했나"를 보는 관찰 지표다. 표본은 외인 순매도 완료 사이클 22개(코스피)로 적고, 분모(외인 매도 규모)가 작으면 -179%~+397%처럼 크게 튄다(중앙값 90%). 지수와의 상관은 약하다(예: 2026-03 사이클 외인 -30조에도 지수 +1.1%, 2026-07 사이클 외인 -42조에 지수 -6.1%). **이후 방향에 대한 예측력은 검증하지 않았다.** 매매 신호 아님.

### Phase 5.104 — 마감 후 배치 전 잔여 타일 오늘 값 표시 (2026-11-11, GitHub 이슈 #3)

정규장 마감(15:30)~일배치(18:00) 사이 환율·외인 선물·업종테마 타일이 어제 값(또는 장중 마지막 캐시)으로 보이던 문제. 지수·수급 타일은 커밋 4b40f88에서 먼저 고쳤고 이번이 잔여분이다.

**원인**: (1) 프론트가 세 타일 모두 `market_closed === false`(장중)일 때만 라이브를 썼다. (2) 백엔드 `futures-flow/live`·`groups/live`는 마감이면 네이버 호출을 생략하고 마지막 캐시를 재사용(캐시 없으면 빈 값)했는데, 실측해 보니 마감 후 값이 장중 마지막 캐시와 다르다(외인 선물 15:28 캐시 -73,400 → 15:55 확정 -398,700 백만원, 업종 1위 8.40% → 9.12%).

| # | 내용 | 상태 |
|---|---|---|
| 1 | `market_hours.py` — 확정 기준 시각 `CLOSE_CONFIRM_TIME_KST = 18:05`(일배치 직후), 마감 후 재조회 간격 `CLOSED_REFETCH_TTL_SECONDS = 300`, `last_close_confirm_kst`/`required_confirm_kst`. 2026-11-11 1분 간격 실측(네이버 K200 선물수급 외국인, 백만원): 15:28 -73,400 → 15:47 -269,400 → 15:55 -398,700(10분 고정) → 16:05 -805,100(재점프, 16:10까지 고정). 고정 시각으로 "확정"을 단정할 수 없어(15:50·16:05 두 번 잡았다가 철회) 배치 시각까지 계속 재조회하기로 함 | 완료 |
| 2 | `_warm_futures_flow_live`·`_warm_groups_live` — 마감 후에도 기준 시각(18:05) 이후 조회분이 확보될 때까지 5분마다 재조회, 확보 후엔 다음 개장까지 재호출 없음(캐시 엔트리 `fetched_at`, 응답 스키마 불변). 마감 재조회 실패는 502 대신 기존 캐시/빈 값 폴백 후 재시도. 선물 None(휴장)은 조회 완료로 기록 | 완료 |
| 3 | `liveFallback.js` 순수 함수 `pickFxDisplay`·`pickClosedFuturesFlow`·`shouldUseGroupLive` + DashboardPage 적용. 선물·업종테마는 지수 라이브 bar가 거래일 증거(`closedLiveIndexUsed`)일 때만 마감 후 라이브 사용(휴장일 오늘 날짜 퀴크 방지), 라이브 날짜는 `baseDate`에 섞지 않음. 마감 후 라이브에는 장중 배지 없음(선물 "확정", 업종테마 "오늘 종가") | 완료 |
| 4 | 환율 전일비 기준 수정 — 라이브 date가 EOD 마지막보다 최신이면 prev = EOD 마지막 값, 같으면 끝에서 두 번째. 기존엔 항상 끝에서 두 번째라 EOD 마지막이 어제인 시간대(장중 포함)엔 "그제 대비"로 표시되고 있었다 | 완료 |
| 5 | 백엔드 단위테스트(캐시 없음/기준 시각 전·후 캐시/다음날 개장 전/재조회 실패/휴장 None/경계값), 프론트는 테스트 러너가 없어 node 검증 스크립트로 판정 함수만 확인. lint·build 통과 | 완료 |
| 6 | Playwright 라이트/다크 x 390/1280 확인, 15:49 실화면 값과 API 대조(환율 1,334.2원 ▼10.3원 = EOD 11-10 1,344.5 대비, 외인 선물 "확정") | 완료 |

**남은 것 / 한계**: 등락종목수는 화면이 이미 오늘 값이라 손대지 않았다(라이브 응답에 date 없음은 그대로 — 네이버 응답에 날짜가 없어 억지로 붙이면 휴장일에 틀린 날짜가 찍힌다). 마감 후 선물수급이 16:05에 왜 두 배로 뛰는지(장 종료 후 거래 반영 추정)와 16:10 이후에도 더 바뀌는지는 확인하지 못했다 — 그래서 18:05까지 5분 간격 재조회로 덮었다(하루치 실측 근거). 마감~18:05 화면 값은 최대 5분 늦을 수 있다. 묶음 실행 시 `test_intraday_snapshot`의 1건이 이벤트 루프 에러를 내는 것은 변경 전 코드에서도 동일한 기존 문제(단독 실행은 통과). 휴장일·18:00 배치 후 전환은 실화면으로 보지 못했고 단위 검증만 했다. 업종테마 마감 후 라이브는 등락률만 반영하고 박스 크기(거래대금)는 배치 전까지 전일 기준이다. "외인 양손" 섹션의 외인 현물·프로그램 타일은 이번 범위가 아니라 배치 전까지 전일 값이다.

### Phase 5.105 — 외인 양손 타일 마감 후 오늘 값 + 키움 계좌 TR 유량제어 대응 (2026-11-11 사용자 요청)

Phase 5.104의 연속. "외인 양손 · 현선물" 섹션의 외인 현물·베이시스 타일이 마감~배치 사이 전일 값으로 남던 것을 같은 방식으로 고쳤다.

| # | 내용 | 상태 |
|---|---|---|
| 1 | `routers/basis.py` `_warm_basis_live` — 마감 후에도 `required_confirm_kst`(18:05) 이후 조회분이 확보될 때까지 5분 간격 재조회(`_refetch_basis_closed`, 캐시 `fetched_at`, 응답 스키마 불변). 기존엔 마감 후 재시작하면 `basis: null`, 재시작이 없어도 15:30 직전 값이 굳었다. 재조회 실패·선물/현물 일봉 날짜 불일치는 502 대신 기존 캐시/null 폴백 | 완료 |
| 2 | `liveFallback.js` `pickClosedForeignSpot`·`pickClosedBasis` + DashboardPage 적용. 외인 현물은 수급 섹션이 이미 쓰는 `flowClosedLiveSummary`를 재사용(두 타일 값 불일치 해소), 베이시스는 거래일 증거(`closedLiveIndexUsed`) + 라이브 date가 EOD보다 최신일 때만. 현·선 방향 배지용 부호(`foreignSpotSign`)는 기존대로 장중 라이브/그 외 EOD 기준 유지(표시값과 분리) | 완료 |
| 3 | 백엔드 단위테스트(마감 후 9개 시나리오), 프론트 node 검증 스크립트, lint·build 통과. Playwright 라이트/다크 x 390/1280은 **회귀 확인용**(18:01 배치 후라 EOD 경로) | 완료 |
| 4 | 키움 공지(2026-11-09 "국내주식 계좌 TR 유량제어 정책 변경", 2026-11-12 18시 이후 계좌 TR 19종 초당 5회 → 1회: kt00001~05·07~09·13·15~18, kt50020·21·30·31·32·75) 대응 — 사용 중인 대상 TR은 kt00018(체결 후 보유수량 확인)뿐(kt00001은 호출처 없음). 클라이언트 토큰버킷이 이미 TR당 1req/s라 초과는 아니지만 여유가 0이어서 `_CONFIRM_HOLDINGS_RETRY_DELAYS_SEC`를 (1.0, 1.0) → (1.5, 1.5)로 늘림(최악 대기 2초 → 3초). 주문 TR(kt10000~03)·ka 계열은 공지 대상 아님 | 완료 |

**남은 것 / 한계**: 마감 후 라이브 경로(외인 현물·베이시스)는 작업 시점이 18시 배치 이후라 **실화면으로 검증하지 못했다** — 다음 거래일 15:30~18:00에 확인 필요. 프로그램 차익/비차익 타일은 라이브 경로가 없어 그대로 배치 전까지 전일 값이다(2026-11-11 17:58 실측: 키움 소스는 배치 전에도 당일 행을 줌 — 15:30 직후에도 주는지는 미확인). 개인 방향성(파생ETF)은 T+1 이상 늦는 지표라 범위 밖. 토큰버킷이 `KiwoomClient` 인스턴스·프로세스별이라 worker의 체결 확인과 backend의 수동 동기화가 같은 1초에 겹치면 kt00018이 2회 나갈 수 있다(429/return_code 5 재시도로 복구, 미조치). 참고 실측: 네이버 선물수급 외국인은 16:10 -805,100 → 18:01 -794,100으로 16시 이후에도 또 바뀌었다(Phase 5.104의 "18:05까지 재조회" 결정 근거 보강).

### Phase 5.106 — 내러티브 개편: 기사 목록 → 오늘의 이슈 (2026-11-12 사용자 요청)

**배경(사용자 지적)**: "내러티브가 별로 도움이 안 된다. 기사는 비슷한 내용이 너무 많고 숨겨져 있어서 보기 힘들다."
점검 결과: (1) 제안 생성이 2026-11-05 이후 멈춤 — 호스트 launchd 미설치, 컨테이너의 `ANTHROPIC_API_KEY`는 무효(401)라 worker 경로도 매회 실패. 제안 7건 전부 pending, 승인 0건. (2) 최근 36h 국내 기사 150건 중 제목에 "코스피" 31건·엔비디아/젠슨 황 22건·"빅스텝" 12건 — 같은 사건을 언론사마다 다르게 써서 제목 중복 제거로는 안 걸리고, 시장 무관 기사(연예·부동산 매물)도 섞임. (3) 제안 카드는 기본 접힘 + 500자 한 문단, 뉴스는 링크 뒤 60건 평면 목록.

**목적 재확인(5.90)**: 숫자만으로 안 보이는 서사를 **실제 섹터 수급·등락과 나란히** 본다. 사람이 확정, 매수 신호 아님. → 지금 구조는 "승인해야만 수급 대조가 붙는" 탓에 목적이 화면에 드러나지 않았다.

**결정**: LLM은 Claude Code 구독 방식만(API 키 방식은 불가 — 사용자 확인 2026-11-12). 읽기(오늘의 이슈, 승인 불필요)와 추적(내러티브로 고정)을 분리한다.

**설계**
- 새 테이블 `news_issue`(배치 단위): `batch_at`, `rank`, `title`(한 줄), `direction`, `confidence`, `continuing`(직전 배치에서 이어지는 이슈), `facts`(JSONB 문자열 ≤3), `interpretation`, `counter`(반대 해석·불확실성), `beneficiaries`/`victims`(JSONB), `sources`(JSONB [{title,url,source,published_at}], 첫 항목이 대표 기사), `status`(new|tracked|hidden), `narrative_id`, `generated_by`, `created_at`. 30일 보관.
- 생성: 호스트 `scripts/narrative_claude.py`가 `GET /api/narratives/issues/context`(최근 24h 뉴스 상한 150건, 직전 배치 이슈 제목, 활성 내러티브, 업종/테마 어휘) → `claude -p`(기존 안전 플래그 유지) → `POST /api/narratives/issues/ingest`. LLM은 같은 사건 기사를 한 이슈로 묶고(이슈 최대 8개, 중요도순), 시장과 무관한 기사는 어느 이슈에도 넣지 않는다. 기사는 번호로 지정하게 하고 스크립트가 URL로 바꿔 보낸다(URL 환각 방지). 백엔드는 `news_item`에 없는 URL 제거, 기사 0건 이슈 버림, 한 기사는 첫 이슈에만.
- 기존 제안 방식과의 차이: "이미 쓴 기사 제외·제목 중복 금지" 규칙을 없앤다 — 이어지는 이슈는 숨기지 않고 `continuing`으로 표시해 매 배치 갱신한다.
- `GET /api/narratives/issues`(기본 최신 배치, `?batch_at=`): 이슈마다 기존 `build_evidence`를 그대로 적용해 수혜/피해 업종의 실제 수급·등락과 일치/괴리를 붙인다(승인 없이). `POST /issues/{id}/track`(내러티브 생성, 만료 +30일), `/hide`, `/unhide`.
- 프론트 내러티브 탭: 위 "오늘의 이슈"(처음 설계는 펼친 카드였으나 사용자 피드백으로 기본 접힘으로 변경 — 아래 구현 결과 참고. 카드 내용 — 제목, 업종 칩+실제 수급/등락+일치·괴리, 해석 한 줄, 사실 ≤3줄, 반대 해석 한 줄, 대표 기사 링크 1~2개 노출 + 나머지 "기사 N건" 접기, 추적하기/숨기기), 아래 "추적 중인 내러티브"(기존), 맨 아래 접이식 전체 수집 뉴스. 기존 "새 제안" 피드는 화면에서 내린다(API·DB는 유지, pending 7건은 DB에 남음).
- 원칙 유지: 자동 추적 없음, "참고용, 매매 신호 아님" 표기, 뉴스는 데이터일 뿐(프롬프트 인젝션 방어), 매수/매도 권유 금지.

**구현 결과 (2026-11-12)**

| # | 내용 | 상태 |
|---|---|---|
| 1 | `news_issue` 모델 + alembic `b7d2c9e41a63`(수동 `docker exec stock-backend-1 alembic upgrade head`로 적용 — 이 프로젝트는 컨테이너 시작 시 자동 적용이 없다). 설계 대비 추가 컬럼 `news_total`(배치 시점 창 내 기사 수) | 완료 |
| 2 | `/api/narratives/issues`(+`/context`, `/ingest`, `/{id}/track`·`/hide`·`/unhide`). evidence는 `_evidence_for`로 내러티브와 공용화(같은 용어면 결과 동일 — 테스트로 확인). 응답에 `alignment` 포함 | 완료 |
| 3 | `scripts/narrative_claude.py` 기본 모드를 이슈로(`--mode proposals`는 기존 동작). 프롬프트에는 기사 번호·출처·제목·스니펫만 넣고 URL은 스크립트가 번호로 복원. 이슈 모드 타임아웃 600초 | 완료 |
| 4 | 프론트: `NewsIssues.jsx`(칩 하나에 업종명 + 대표 등락률/외·기 수급 + 일치·불일치를 합쳐 한 줄로, 상세 행은 "수급 대조 자세히"로 접음), `NarrativeEvidence.jsx`/`narrativeShared.js`(공용), `RecentNews.jsx`. `NarrativeProposals.jsx`와 제안 관련 api.js 함수·CSS 삭제. 24시간 넘게 생성이 없으면 주황 경고. 사용자 피드백(2026-11-12 "접기도 있어야, 펼쳐 보면서 확인")으로 카드는 **8개 모두 기본 접힘**(제목·칩·수급 요약·해석 한 줄 노출, 1280px에서 장당 약 147px) + 제목 줄 토글 + "모두 펼치기/접기", 숨기기는 펼친 카드 안에 유지. 간격 리듬 수정(사용자 지적 "안내문과 카드가 너무 붙어 있다"): 토큰은 썼지만 묶음 안/밖 간격이 같았던 것을 제목↔메타 8·메타↔조작부 12·조작부↔안내문 8·헤더↔목록 16px로, 카드 패딩 16px·본문을 제목 시작선에 정렬(데스크톱). 기존 `NarrativeSection` 영역의 비토큰 값(10/6/3px, 11px 글자)은 미정리 | 완료 |
| 5 | 테스트: 백엔드 37건 통과(이슈·제안·라우터). 스크립트 테스트 11건은 컨테이너에 `scripts/`가 없어 기본 실행에선 skip — `NARRATIVE_SCRIPT` 지정 시 통과 | 완료 |
| 6 | launchd 설치(`~/Library/LaunchAgents/com.changsik.stock.narrative.plist`, 평일 08:40/12:10/16:40) + `launchctl kickstart`로 launchd 경로 1회 실검증 | 완료 |
| 7 | Playwright 라이트/다크 x 390/1280 실데이터 확인, 가로 오버플로 없음 | 완료 |

**실검증(2026-11-12 00:27·00:34 두 배치)**: 각 약 20초, 최근 24h 기사 150건 중 52건을 이슈 8개로 묶음(나머지 98건은 미배정). 수혜/피해 이름은 전부 어휘(192개) 안, 길이 제한 준수. 두 번째 배치는 같은 8개 주제를 다시 묶고 전부 `continuing=true`로 표시. 예: "젠슨 황 스캔들 → 반도체 피해" 이슈가 실제 반도체 업종 급등과 "불일치"로 표시됨(서사와 수급의 괴리가 화면에 드러남 = 5.90의 원래 목적).

**한계 / 미확인**: 미배정 98건이 정말 시장 무관 기사뿐인지는 전수 확인하지 않았다(중요 이슈가 8개 상한에 밀렸을 수 있음). 칩의 대표 값은 이름이 같은 첫 매칭 1건이라 같은 용어의 업종/테마 값이 다르면 상세에서만 보인다. "불일치"는 방향 판정의 기계적 결과다(피해로 적은 업종이 올랐다는 뜻일 뿐 원인 판단 아님). 추적하기·숨기기·배치 선택은 실데이터에서 눌러 보지 않았다(가짜 응답에서 요청 경로만 확인, API는 단위테스트). 맥이 꺼져 있으면 그 회차는 빠진다. 컨테이너 `.env`의 `ANTHROPIC_API_KEY`가 무효(401)인 채 남아 있어 worker의 뉴스 수집 크론이 매회 LLM 단계 실패를 기록한다(수집·이슈 생성에는 영향 없음, 사용자 결정 대기). 기존 내러티브 1건(id 5)은 만료일이 생성일과 같아(2026-11-05) 만료 상태라 "추적 중" 목록에 안 보인다. 기존 pending 제안 7건은 DB에만 남는다. 작업 중 테스트 정리 버그(`like` 대소문자)로 `news_issue`에 테스트 행 1건이 남았다가 삭제됨(`ilike`로 수정).

### Phase 5.107 — NXT 프리·애프터마켓에서 나스닥 선물(NQ) 선행성 점검 (기획 + 사전 분석, 2026-11-12 사용자 요청)

**사용자 관찰**: "프리마켓(NXT)·애프터마켓에서 미니 나스닥이 선행지표로 거의 비슷하게 간다. 선행지표로 참고 가능한지 계획해 봐."

**사전 분석(일회성 스크립트, 코드 미반영)**: 키움 ka10080에 `종목코드_NX`를 주면 NXT 08:00~20:00 5분봉이 온다(이번에 실호출 확인. ETF 069500·0167A0은 NXT 미상장이라 빈 응답). 대형주 5종목(005930, 000660, 005380, 035420, 373220) x 2026-08-26~11-11(52거래일) 5분봉과 DB의 `intraday_sample(nq_futures)` 5분봉(yfinance, 봉 시작 시각 기준 — 키움도 봉 시작 기준)을 맞춰 계산.

| 구간 | 같은 5분 상관 | NQ가 5분 먼저 | NQ가 10분 먼저 | 표본 |
|---|---|---|---|---|
| 프리 08:00~08:50 | 0.00~0.13 | 0.04~0.12 | -0.01~0.05 | 종목당 446봉 |
| 정규 09:00~15:20 | 0.29~0.60 (삼성 0.56·하이닉스 0.60) | 0.01~0.07 | -0.02~0.01 | 3,607봉 |
| 애프터 15:40~20:00 | 0.10~0.45 (삼성 0.27·하이닉스 0.45) | 0.07~0.12 | 0.04~0.07 | 2,564봉 |

세션 단위(일별 1점): 전일 정규 마감→당일 프리 시가(밤사이) NQ 변화 vs 종목 갭 상관 삼성 0.74·하이닉스 0.66·나머지 0.51~0.54, 방향 일치 62~72%(n=40일). 애프터마켓 구간 전체 변화끼리 상관 0.44~0.61(n=49일).

**해석**
- "거의 비슷하게 간다"는 맞다 — 특히 반도체 대형주는 정규장·애프터에서 같은 5분 안에 같이 움직인다.
- "선행"은 구간마다 다르다. 정규장은 5분 해상도에서 시차 상관이 0이다(동시). 애프터는 5~10분 시차 상관 0.07~0.12로 **약한 선행**이 통계적으로는 잡히지만(n=2,564) 설명력은 1~2% 수준이고, 애프터 봉의 43~45%가 시가=종가(체결 정체)라 "종목 체결가가 늦게 따라오는" 효과가 섞여 있다. 프리마켓은 봉 단위로는 약하고, 대부분이 08:00 시가 갭에 한 번에 반영된다(밤사이 NQ 변화).
- **실시간 제약**: yfinance `NQ=F`는 약 10~11분 지연이다(2026-11-12 실측 650초). 지금 소스로는 5~10분 선행을 실시간으로 쓸 수 없다. 대시보드의 기존 NQ 타일도 같은 지연이다.
- 한계: 52일·한 국면(반도체 급등락기)·5종목. 상관은 방향 예측력이나 거래 가능성(호가 스프레드, 정체 호가)을 뜻하지 않는다. 정규장 동시 상관이 높은 것은 NQ가 아시아 장의 반도체 움직임에 반응한 결과일 수도 있어 인과 방향은 모른다. 프리마켓 구간 beta(1.4~4.6)는 불안정.

**계획**

| 단계 | 내용 | 판단 기준 / 산출물 |
|---|---|---|
| 1 | 데이터 적재: NXT 5분봉(가능하면 1분봉) 수집기 — 관심 대형주 `_NX`, 08:00~20:00, 기존 `stock_intraday_bar`와 구분되게 저장(거래소 구분 컬럼 또는 별도 테이블). NQ 샘플러 실행 시간을 평일 08~16시에서 08~20시로 연장. 1분봉은 yfinance가 7일만 보관하므로 지금부터 적재 | 1분 해상도 재검증의 전제. 실거래 무관 |
| 2 | 검증 정식화 `quant/nq_lead_lag.py` + 테스트: 이번 계산 재현, 1분 해상도, 체결 없는 봉 제외, 기간 분할(전반/후반), 플라시보(날짜 섞기), 조건부 검정("NQ 5분 변화가 임계 초과일 때 이후 5~10분 종목 수익률"의 적중률·크기를 스프레드와 비교) | 시차 상관이 1분 해상도·체결 봉만·두 기간 모두에서 유지되고 플라시보와 구분되면 "선행 참고 가능", 아니면 "동행 지표"로 결론 |
| 3 | 실시간 NQ 소스 조사: 무지연(또는 1분 이내) 소스가 있는지, 비용·약관. 없으면 3단계에서 종료하고 4단계는 "지연 명시 동행 지표"로만 | 지연 실측 표 |
| 4 | 화면(참고용): 프리·애프터 시간대에만 "NQ 대비" 타일 — (a) 08:00 전: 밤사이 NQ 변화와 그에 따른 삼성전자·SK하이닉스 예상 갭 범위, (b) 세션 중: 세션 시작 이후 NQ 누적 변화 vs 종목 누적 변화와 그 차이(괴리). 데이터 지연 시각 표기, "참고용, 매매 신호 아님" | 2단계 결과에 따라 문구 결정(선행/동행) |
| 5 | 자동매매 연동은 하지 않는다 — Phase 5.91에서 NQ 보조 신호가 baseline 대비 개선 없음(플라시보와 구분 안 됨). 재검토는 2단계 결과와 별도 사용자 결정 후 | — |

**방향 확정(2026-11-12 사용자)**: 쓰임새는 "분 단위 선행"이 아니라 **"밤사이 NQ를 보면 오늘 프리마켓 시작점을 기대할 수 있다"**이다(코스피 야간선물을 보는 것과 같은 용도). 이 용도는 10분 지연과 무관하므로 4단계 (a)를 최우선으로 한다.

밤사이 NQ 변화(전일 15:20 → 당일 07:55)로 프리 08:00 시가 갭을 회귀한 결과(n=40일, 단순 선형, 표본 내):

| 종목 | 갭 ≈ 절편 + beta x NQ | 오차 절댓값 중앙 | 오차 표준편차 | 갭 자체 표준편차 | NQ ±1% 이상인 13일 중 방향 일치 |
|---|---|---|---|---|---|
| 005930 삼성전자 | -0.17 + 1.32 | 0.93%p | 1.26%p | 1.88% | 11일 |
| 000660 SK하이닉스 | -0.14 + 1.26 | 1.11%p | 1.50%p | 2.01% | 12일 |
| 005380 현대차 | -0.18 + 0.65 | 0.51%p | 1.07%p | 1.27% | 12일 |
| 035420 NAVER | +0.19 + 0.63 | 0.63%p | 1.14%p | 1.32% | 11일 |
| 373220 LG에너지솔루션 | -0.13 + 0.77 | 0.64%p | 1.32%p | 1.55% | 10일 |

읽는 법: NQ가 밤사이 크게(±1% 이상) 움직인 날은 방향이 거의 맞는다(13일 중 10~12일). 하지만 시작점의 **크기** 오차가 약 ±1%p로, NQ의 평소 밤사이 변동(절댓값 중앙 0.66%)과 비슷한 크기라 NQ가 조금 움직인 날은 정보가 거의 없다. 표본 내 적합이라 실제 예측 오차는 이보다 크다(표본 외 검증 필요).

**코스피 야간선물**: 사용자는 야간선물과도 비율이 비슷하게 유지된다고 관찰. 야간선물이 국내 요인까지 반영하므로 NQ보다 직접적인 지표일 가능성이 높지만, **데이터 소스가 없어 검증하지 못했다** — Phase 5.8 무렵 조사에서 키움 REST API에 선물/옵션 카테고리가 없어 범위 밖으로 합의(대신·LS·KIS 등 다른 증권사 계좌 필요). 소스가 생기면 "NQ만 / 야간선물만 / 둘 다"의 설명력을 비교한다.

**우선순위 재정렬**: ① 4단계 (a) "프리마켓 예상 시작점" 타일(08:00 전 표시: 밤사이 NQ 변화, 종목별 예상 갭과 오차 범위, NQ 변화가 작으면 "참고 정보 약함" 표기, 08:00 이후엔 실제 시가와의 차이) ② 1단계 데이터 적재(NXT 분봉 — 예상 대비 실제를 매일 기록해 표본 외 정확도를 쌓는다) ③ 2단계 검증에 "밤사이 갭 예측의 표본 외 오차" 추가 ④ 분 단위 선행(애프터)과 실시간 소스 조사는 후순위.

**구현 결과 — ① 프리마켓 예상 시작점 + ② NXT 분봉 적재 (2026-11-12)**

| # | 내용 | 상태 |
|---|---|---|
| 1 | 테이블 3개(alembic `c8e5a1d7f3b2`, 수동 `alembic upgrade head`): `nxt_intraday_bar`(5분봉 08:00~19:55), `krx_regular_close`(KRX 정규장 종가), `premarket_outlook_log`(표본 외 기록) | 완료 |
| 2 | 수집기 `nxt_minute_bars`(ka10080 `코드_NX`, 5종목: 삼성전자·SK하이닉스·현대차·NAVER·LG에너지솔루션, 평일 08:12/08:55/20:05, 본배치 제외) — 백필 종목당 7,200봉(2026-08-25/26~11-11). NQ 샘플러 평일 07~20시로 연장 | 완료 |
| 3 | **기준 종가는 일봉이 아니라 통합 시세 5분봉의 15:30 봉 종가**를 쓴다. 키움 일봉(ka10081)·`stock_ohlcv`의 종가는 NXT 애프터(~20:00)까지 반영돼 장 마감 후에도 바뀐다(삼성전자 11-11: 15:30 봉 206,000 / 18시 배치 적재 206,500 / 다음 날 새벽 일봉 208,000). 11-10의 15:30 봉(198,900)이 키움 `base_pric`과 일치해 KRX 종가로 판단(KRX 원본 대조는 못 함) | 완료 |
| 4 | `quant/premarket_outlook.py`: 갭 = ln(08:00 NXT 시가 / 전일 KRX 종가), NQ 변화 = 전일 15:30 → 대상 시각 이전 최근 봉, 종목별 OLS(대상일 이전 최근 60거래일, 20일 미만이면 예측 안 함), `weak` = \|NQ\| < 0.5%. 워크포워드 검증 함수 포함 | 완료 |
| 5 | `GET /api/markets/premarket-outlook`(60초 캐시, `routers/premarket.py`): phase forecast(장 마감 후~익일 08:00, 잠정)/opened(08:00~09:00, 실제 시가 포함)/hidden(정규장). 최신 NQ는 yfinance 직접 조회(5분 캐시) + DB 폴백. 시각은 봉 종료 기준으로 표기 | 완료 |
| 6 | 로그 잡 `premarket_outlook_log`(평일 08:15): 그날 이전 데이터로만 적합한 예측과 실제 프리 시가를 기록(과거분 백필 없음 — 실제로 낼 수 있었던 예측만) | 완료 |
| 7 | 프론트 `PremarketOutlookCard.jsx`: 변동성 레짐 카드 바로 위, 1분 티어 폴링 편입, 정적 배포·정규장 중 미표시. 핵심 숫자 = NQ 변화, 종목별 예상 갭·범위(±과거 오차 표준편차)·예상가, opened에서는 실제 갭·차이, weak이면 회색 "참고 정보 약함", 자세히(계수·표본·한계) | 완료 |
| 8 | 테스트: 백엔드 신규 44건 포함 관련 63건 통과, 프론트 lint·build 통과. Playwright 라이트/다크 x 390/1280 실데이터(forecast) 확인 + 가짜 응답으로 weak/opened/표본 부족/hidden 확인 | 완료 |

**워크포워드(그날 이전 데이터로만 예측, 표본 20일 확보 후 29거래일)**

| 종목 | 평균 오차 | 오차 중앙 | "갭 0" 기준선 평균 오차 | 방향 일치(전체) | \|NQ\|≥0.5% (19일) | \|NQ\|≥1% (13일) |
|---|---|---|---|---|---|---|
| 삼성전자 | 1.07%p | 0.92 | 1.99 | 76% | 84% | 85% |
| SK하이닉스 | 1.51 | 1.39 | 2.31 | 72% | 84% | 92% |
| 현대차 | 0.82 | 0.55 | 1.26 | 83% | 84% | 92% |
| NAVER | 0.84 | 0.70 | 1.06 | 66% | 84% | 92% |
| LG에너지솔루션 | 1.17 | 0.93 | 1.50 | 72% | 79% | 77% |

5종목 모두 기준선보다 낫지만 표본이 29일뿐이고 한 국면이다. 첫 실응답(2026-11-12 01:15): NQ +0.92% → 삼성전자 +0.9%(−0.6~+2.5%), SK하이닉스 +1.1%, 계수 beta 삼성 1.24·하이닉스 1.36·현대차 0.58·NAVER 0.57·LG엔솔 0.74(n=49).

**미확인**: 08:12·08:15 스케줄 잡과 `opened` 단계(08:00~09:00)는 아직 실제로 돈 적이 없다(첫 실행 2026-11-12 아침). 평일 15:30~18:00에 당일 종가를 키움에서 바로 가져오는 경로는 모킹 테스트만 했다. `track`(실제 기록 성적)은 로그 0행이라 미검증. 프론트 컨테이너(Vite)가 수정 파일을 갱신하지 못하는 일이 있어 재시작 후 확인했다. 전체 테스트 실행 시 `test_markets_positioning_hitrate_router` 2건이 실패하는데(실 DB 행 수 의존) 이번 변경 전에도 실패했는지는 비교하지 않았다.

### Phase 5.108 — 누락 데이터 복구 + 수급 상위 소스 교체 + 절전 대비 자가 복구 (2026-11-15 사용자 요청)

**발견**: collect_log 점검 결과 (1) `flow_rank`가 2026-09-17부터 41거래일 연속 실패(네이버 `sise_deal_rank_iframe.naver` HTTP 410 — 페이지 삭제), 테이블은 09-15에서 멈춤. (2) `premarket_outlook_log` 11-13분 누락 — Mac 절전으로 08:15 잡이 2시간 37분 늦게 깨어나 `misfire_grace_time`(10분) 초과로 버려짐. (3) `breadth` 09-11~10-01(15거래일), `group_snapshot` 09-11~10-27(33건) 과거 실패.

**수급 상위(`flow_rank`) 소스 교체**: 개별주 = `stock_flow`(외국인·기관계, 백만원), ETF = 키움 ka10059(종목당 1콜에 100거래일치; 유니버스 = 네이버 ETF 목록 거래대금 상위 200 ∪ 최근 120일 flow_rank 등장 ETF, 실측 257개). investor별 순매수 상위 40 = buy, 순매도 상위 40 = sell. `quantity`는 NULL(소스 없음, 화면은 '-'). 키움 ka90009는 날짜 지정은 되지만 금액이 stock_flow와 5~10배 어긋나 미채택.
- 부분 적재 방지: 그날 stock_flow 종목 수가 직전 거래일의 80% 미만이면 쓰지 않는다. stock_flow 전 종목분은 `accumulation_screener`(20:00 시작, 약 65분)가 채우므로 flow_rank는 18:00 본배치에서 빼고 **평일 21:30 단일 실행**으로 옮겼다(기존 19:30 catch-up 대체). 실행마다 최근 5거래일 중 빈 날도 채운다.
- 검증(저장 없이, 기존 네이버 적재분이 있는 09-10·11·14·15, 상위 20): 16개 랭킹 중 9개 20/20 일치, 나머지 18~19/20(19~20위 경계). 금액 차이 기관 중앙값 0.00%, 외국인 중앙값 0.06~0.85%(최대 4.5%). KODEX 레버리지 09-15 기관 순매도 161,772 일치(ETF 단위 확인).
- 백필: 09-16~11-13 39거래일 × 160행 = 6,240행, 실패 0. turnover NULL 약 22%(과거 시총을 못 구한 종목).

**프리마켓 예측 기록 자가 복구**: 입력이 시각 고정(대상일 07:55 이전 NQ 봉, 대상일 이전 표본만 적합, 실제 시가 = NXT 08:00 봉)이라 늦게 기록해도 표본 외 성질이 유지됨을 코드로 확인. 잡이 최근 7일 중 기록 없는 거래일을 모두 채우게 바꾸고(yfinance NQ 조회 5d → 1mo), 평일 08:15·09:10·20:10 세 번 실행. `nxt_minute_bars`와 이 잡의 `misfire_grace_time`을 4시간으로. 11-09~11-11, 11-13분 20행 복구(11-13 오차: 삼성전자 −0.05%p, SK하이닉스 −1.29%p).

**복구 불가**: `breadth`·`group_snapshot` 과거분 — 네이버가 날짜 지정을 받지 않아 지금 받으면 오늘 값만 온다(백필 스크립트 미실행).

**후속(같은 날 사용자 결정)**: 수급 상위 표의 수량 열은 값이 하나도 없으면 숨긴다(`FlowRankTable.jsx`). 18:00 본배치 `misfire_grace_time` 1시간 → 5시간(23:00 KST까지 깨어나면 실행) — 과거 소급이 안 되는 `breadth`·`group_snapshot` 누락 방지.

**무효 API 키 401 정리**: `narrative_api_llm_enabled`(기본 false) 설정을 추가해 worker의 `narrative_proposals` 잡(08:30·12:00·16:30)이 API를 호출하지 않게 했다 — 뉴스 수집은 그대로. `.env`는 건드리지 않았다(키가 남아 있어도 호출 안 함).

**11-12 본배치 누락(같은 날 추가 발견)**: Mac이 2026-11-12 17:42 idle sleep → 11-13 10:52 wake(`pmset -g log` 확인)여서 18:00 본배치·저녁·아침 잡이 전부 misfire로 버려졌다. 날짜 지정 조회가 되는 `market_flow`(ka10051 base_dt, 26행)·`sector_flow`(58행)·`flow_path`(374행, 11-11 구성종목 기준 근사)는 복구. `value_rank`·`market_breadth`·`group_snapshot`·`etf_holdings`·`volume_profile_daily`·`accumulation_pick`의 11-12분은 소스가 현재 값만 줘서 복구 불가(실행 안 함). 복구한 market_flow 11-12 코스피 외국인(+240,900)은 stock_flow 합(+428,604)과 방향은 같으나 비율 0.56으로 다른 날(0.8~1.5)보다 차이가 크다. `etf_stats` 11-11·11-13 누락은 원인 미확인.

**절전 방지**: `scripts/launchd/com.changsik.stock.keepawake.plist`(평일 17:52부터 `caffeinate -i -s` 4시간 10분, 22:02까지) 설치·로드. 잠든 Mac을 깨우는 것은 `sudo pmset repeat wakeorpoweron MTWRF 17:50:00`(사용자가 직접 실행 — 관리자 암호 필요).

**미확인**: 21:30 flow_rank 실운영 실행과 새 프리마켓 일정은 2026-11-16(월)에 처음 돈다. 화면(Playwright)은 프론트 변경이 없어 확인하지 않았다. collect_log의 flow_rank fail 41건은 그대로 남아 있다.

### Phase 5.109 — 지표 성적표 (2026-11-15 사용자 승인)

**목적**: 대시보드 신호가 실제로 맞았는지를 같은 형식으로 채점해 한 화면에 모은다. 관찰 전용 — 매매 지시·자동매매 연결 없음.

**구현**: `quant/scorecard.py`(순수 계산) + `routers/scorecard.py`(`GET /api/markets/scorecard`, 10분 캐시, 신호별 실패 격리) + 프론트 "성적표" 탭(`pages/ScorecardPage.jsx`, `.sc-*`).

**공통 규칙**: 그룹별 n·적중률·기준선(신호와 무관하게 그 결과가 나온 비율)·차이(edge)·최근 20회·평균 결과. n<30은 `insufficient`로 수치를 내지 않는다. 날짜 t의 판정·임계값은 t 이전 데이터로만 만든다(워크포워드, 미래 누출 테스트 포함). 성적 수치에는 가격 방향 색(`--up/--down`)을 쓰지 않는다.

**첫 결과(2026-11-15)**:
| 신호 | 그룹 | n | 적중률 | 기준선 | 차이 |
|---|---|---|---|---|---|
| 시장 우세(코스닥 외인 2일+ 연속 순매수 → 다음 날 코스닥 상승) | 우세 | 95 | 60.0 | 53.3 | +6.7 |
| 〃 (2일+ 연속 순매도 → 하락, 기존 판정에는 없는 참고 그룹) | 열세(참고) | 174 | 52.3 | 46.5 | +5.8 |
| 프리마켓 예상(31거래일, 5종목 합산) | 방향(|NQ|≥0.5%) | 105 | 82.9 | 49.5 | +33.3 |
| 〃 | 범위(±1σ) | 155 | 68.4 | 68.0 | +0.4 |
| 변동성 국면(코스피, 09:30 이후 폭) | 낮음 | 53 | 88.7 | 71.8 | +16.9 |
| 스켈핑 후보 | 5분~당일 | 2,711~3,562 | 70~76 | 없음 | 없음 |

**드러난 한계**: (1) `positioning_snapshot`이 대부분 08:00에 찍혀 외인 현·선 누적이 비어 있다(75일 중 유효 2일) → 외인 현·선 방향·위험 경보는 채점 불가. 결과 컬럼도 지수가 아니라 SK하이닉스 등락률이다. (2) 스켈핑 "승률"은 진입가 대비가 아니라 전일 종가 대비 등락률>0이라 수익률이 아니며 기준선이 없다. (3) 프리마켓 방향은 급변동 구간 31일 값이고 종목 간 상관으로 독립 표본은 n보다 적다. (4) 변동성 낮음은 기준선 자체가 높은 구간.

**검증**: `tests/test_scorecard.py` 21건 통과. 화면은 라이트/다크 × 390/1280 스크린샷 확인(가로 넘침 없음, 12px 미만 없음). 신호 계산 실패(`error`) 표시는 실제 화면으로 확인하지 못했다.

### Phase 5.110 — 거래대금 상위 표 장중 라이브 전환 (2026-11-17 사용자 요청)

**배경**: 대시보드 TOP5 카드는 장중 라이브(`value-rank/live`)인데, 같은 카드의 "전체 보기" 모달과 시장 페이지 "거래대금 상위" 표는 일별 스냅샷(`value_rank`, 평일 18:00 배치)만 읽어 장중 내내 전 거래일 값이 보였다(사용자: "며칠 전 것 아니냐").

**구현(프론트만, 백엔드 변경 없음)**: `api.js fetchValueRankAuto` — 라이브가 `market_closed === false`이고 rows가 있으면 라이브, 아니면(장 마감·실패·정적 배포) 스냅샷 폴백. 코스피/코스닥 필터는 라이브 rows(시장당 100종목)를 클라이언트에서 걸러 순위를 다시 매긴다. `useValueRankAuto` 훅이 7분 주기로 조용히 갱신하며 모달·시장 페이지가 함께 쓴다. `ValueRankTable` 기준 표기는 라이브일 때 `YYYY-MM-DD 장중 잠정 · HH:MM 기준`, 스냅샷일 때 기존 `YYYY-MM-DD 기준`.

**검증**: 장중(11:00경) 라이트/다크 × 390/1280 스크린샷으로 시장 페이지 표·대시보드 모달 확인(오늘 날짜·장중 잠정 표기, 페이지 가로 넘침 없음, 코스닥 필터 동작). 장 마감 후 스냅샷 폴백 화면과 라이브 실패 폴백은 실제 화면으로 확인하지 못했다.

**미해결**: `value_rank` 2026-11-12 스냅샷이 없다(원인 미확인, 네이버 랭킹은 당일 값만 줘서 사후 복구 불가).

### Phase 5.111 — 종목 랭킹 요약 검수 수정 3건 (2026-11-17 사용자 요청)

**1. ETF 경유 상위 — 없는 유입액으로 순위가 만들어지던 문제**
- 원인: 네이버 `cumulativeNetInflow1d`의 `-`를 NULL로 저장했고, `flow_path`는 NULL이면 날짜 제한 없이 가장 가까운 non-null 값을 썼다. 11/16 상위 5종목이 전부 KODEX Top5PlusTR의 11/6 유입 547억에서 나왔다(실제 11/16 1일·1주 순유입은 `-`).
- `-`의 의미 실측(2026-11-17, ETF 150개): 1주가 `-`인데 1개월에 값이 있는 ETF 22개 → `-`는 "값 없음"이 아니라 순유입 0. 그 22개 모두 DB의 해당 주 행이 NULL이었고 반례 0건. 전 기간 `-`(통계 미제공)는 7개.
- 수정: `naver_etf.parse_net_inflow_snapshot` — 1d가 `-`이고 다른 기간에 값이 있으면 0, 전부 `-`면 None. `flow_path._load_stats_by_code` — 순유입이 관측된 적 있는 ETF의 NULL 행은 0으로 읽음(etf_stats 과거 행은 수정하지 않음). `compute_flow_path` — `MAX_INFLOW_GAP_DAYS=4`(달력일)보다 먼 날짜의 순유입은 쓰지 않음.
- 재계산: `flow_path` 2026-10-01~11-16(33일). 그 이전(07-15~09-30)은 재계산하지 않았다.
- 남은 한계: etf_stats는 네이버 기준일이 하루 늦어 "확정 11-16" 값의 순유입은 11/13분이다(기존 T-1 원칙 그대로).

**2. 수급 상위 — ETF 중복**: `stock_flow`에도 ETF 코드가 있어 ETF 유니버스와 합칠 때 같은 ETF가 연속 순위로 두 번 들어갔다. `flow_rank.compute_rankings`가 ETF 쪽 행만 남기도록 수정. 기존 저장분은 SQL로 비ETF 중복 행 285건 삭제 후 순위 재부여(2026-09-16~11-16; 장중 키움 호출을 피하려고 재수집하지 않아 해당 랭킹은 40행보다 적다). 2026-09-01의 비ETF끼리 중복 72건은 다른 원인(구 소스)이라 그대로 뒀다.

**3. 스켈핑 후보 각주 문구**: `change_rate_15m`은 포착 시점 대비 수익률이 아니라 포착 15분 뒤의 전일 종가 대비 등락률이다. "15분 후 상승 확률" → "포착 15분 뒤 전일 종가 대비 플러스 비율 … 포착 이후 수익률이 아님".

**검증**: 관련 테스트 추가·통과(`test_naver_etf_client`, `test_flow_path_collector`, `test_flow_rank_collector`). 랭킹 요약 영역 라이트/다크 × 390/1280 스크린샷 확인. 킬스위치 가드로 거부되는 자동매매 테스트는 실행하지 않았다. 저녁 배치(18:00)가 새 로직으로 0을 저장하는지는 아직 확인하지 못했다. 백업: 수정 전 `flow_rank` 전체·`flow_path` 10/1 이후 CSV(세션 스크래치패드, 임시).

**미수정(검수에서 확인만)**: 실시간 관심 TOP5에서 종목 마스터에 없는 신규 상장 종목은 시장 배지가 없고 시장 필터에서 빠진다(당일 18:00 배치 후 해소 예상).

---

### Phase 5.112 — VIX 참고 타일 (2026-11-21 사용자 요청)

**배경**: 사용자가 미국 VIX(공포 지수)를 대시보드에 넣어 달라고 요청했다. 먼저 쓸모를 평가한 뒤, 신호가 아니라 **참고용 표시**로만 추가했다. 신호·자동매매 로직에는 연결하지 않는다(`positioning_snapshot`·`auto_trade_rules` 등 미변경).

**평가(2026-11-21, 코스피 812거래일 2023-07~2026-11, 각 코스피 거래일에 직전 미국장 VIX 종가를 짝지음)**
- VIX 수준 vs 다음 날 코스피 시가→종가 상관 −0.02: 방향 정보 없음.
- 코스피 갭 ≤ −2% 날: VIX ≥ 25면 시가 아래 마감 50%(n=12), VIX < 25면 66%(n=32). "VIX가 높으면 더 빠진다"는 근거 없음.
- VIX 변화 vs 코스피 시가 갭 상관 −0.41이나 나스닥 등락이 더 잘 설명(0.52).
- 장중 변동폭: 코스피가 시가 대비 −1.5% 이하를 터치한 날 비율 — VIX < 15: 8%(n=246), 15~25: 약 22%(n=524), ≥ 25: 약 31%(n=42). 유일하게 쓸 만한 부분(자동매매 −1.5% 손절과 관련되나 연결하지 않음).
- 최근값: 11/16 22.91, 11/17 25.46, 11/18 24.56, 11/19 28.44, 11/20 35.89.

**구현**
- 백엔드: `clients/us_indices.py` `SYMBOLS`에 `us_vix`(yfinance `^VIX`, FRED `VIXCLS` 폴백) 추가, `collectors/macro.py` `US_INDEX_SERIES`에 포함(일 배치가 수집). `test_us_indices_client.py` 키 집합·VIXCLS 단언 갱신.
- 백필: 2025-11-01~2026-11-20 267행을 `macro_series(series='us_vix')`에 upsert(일회성 스크립트, 저장소에 두지 않음). 최신 2026-11-20 = 35.89.
- 프론트: `constants.js` `VIX_SERIES`(US_INDEX_SERIES와 분리 — 상승이 가격 상승이 아니라 방향색을 쓰지 않음), `DashboardPage.jsx` VIX 타일(`DiffArrow neutral` + 수준 단어 `<15 평온 / 15–25 보통 / 25–30 높음 / ≥30 공포`, 25 이상만 `--warn-text` 주황, 툴팁에 평가 요약), `index.css` `.kpi-sub-warn`, `MacroBriefingModal.jsx` VIX 행(등락률 무색), `MacroModal.jsx` VIX 라인차트 추가.

**검증**: `test_us_indices_client.py` 8건 통과. API `/api/macro/series?ids=us_vix` 정상. `oxlint` 신규 오류 없음. 대시보드 타일 라이트/다크 × 390/1280px 스크린샷, 가로 오버플로 없음, 매크로 모달 VIX 차트·브리핑 모달 행 확인. worker 재시작함. 18:00 이후 정규 배치가 `us_vix`를 실제로 수집하는지는 아직 확인하지 못했다. 킬스위치 가드 자동매매 테스트는 실행하지 않았다.

---

### Phase 5.113 — 장중 외인 매도 일관성 (2026-11-21 사용자 요청)

**배경(2026-11-21 분석)**: `intraday_sample`(`flow_{kospi|kosdaq}_{외국인|기관계}`, 장중 누적 순매수 백만원, 최근 7일 약 60초 간격·그 이전 15분 압축, 2026-07-23부터)로 "외인이 하루 종일 일정하게 파는 날"을 찾았다. 코스피 2026-07-23~11-20 82거래일 중 20일이 크기가 큰 일관 매도(final 하위 25%, 약 −2.4조 이하)였다. 그 20일 평균: 외국인 −3.60조, 비차익 프로그램 −2.56조(약 70%), 차익 ≈ 0, 외인 선물은 혼재(11일 매도/9일 매수), 개인 +3.12조, 공매도 비중 5.56%(비교 4.82%). 해석: 반대매매·공매도가 아니라 보유 주식을 같은 속도로 나눠 파는 바스켓(프로그램) 매도에 가깝다. 다음 코스피 거래일은 평균 −1.12%, 상승 40%(전체 −0.33%, 49%) — 표본이 작아 참고용. 장중 `futures_외국인` 시리즈는 공식 일별 선물 수급과 부호까지 어긋나 사용하지 않는다.

**정의**: 10분 격자 리샘플(버킷 마지막 값), 선행 0 버킷 제거, 유효 버킷 6개 미만이면 판정 없음. `down_share` = 0이 아닌 변화 중 음수 비율, `rebound` = max(값 − 그때까지 최저). 일관 매도 = final < 0 and down_share ≥ 0.75 and rebound < 0.2·|final|, 일관 매수는 대칭(up_share ≥ 0.75, pullback < 0.2·final), 나머지 혼조.

**구현**
- `backend/app/quant/flow_consistency.py`(순수 함수): `analyze_curve`, `history_stats`(일관 매도일 수, final 하위 25% 경계, 큰 일관 매도일의 다음 거래일 평균·상승률, 전체 기준선), `percentile_rank`.
- `GET /api/markets/flow/consistency`(`routers/markets.py`): 샘플이 있는 최신 거래일 곡선 분석 + 과거 전체 일별 통계(10분 메모리 캐시) + `program`(`macro_series` `prog_nonarb_*`/`prog_arb_*` 최신 값과 날짜, 일별 확정이라 하루 늦을 수 있음). 외부 호출 없음. 다음 거래일 등락은 `index_ohlcv` 종가 대비.
- 프런트: `api.js` `fetchFlowConsistency`(정적 배포는 null), `components/dashboard/FlowConsistencyCard.jsx`, `DashboardPage.jsx`(기존 1분 티어 합류, 투자자별 수급 요약 아래), `index.css` `.fc-*`. 라벨은 굵기 강조, 일관 매도만 `--warn-text`, 금액 ▲▼만 방향색. 장 마감이면 "장 마감 · MM-DD 기준", 설명 토글에 정의·과거 통계·"참고용 — 매매 신호 아님".
- 키움 `program_trading_by_date`(ka90010) 점검(코드·docstring만): 일자별 시계열(`cntr_tm` 시분초 항상 000000)이며 장중 당일 행이 잠정치로 오는지는 코드·문서 어디에도 기록돼 있지 않다. 지금은 18:00 배치가 확정치만 적재한다. 장중 시장 단위 차익/비차익 합계는 실호출로 확인해야 알 수 있어 이번에는 폴링을 추가하지 않았다.

**검증(2026-11-21, 토요일 휴장)**: `test_flow_consistency.py` 10건·`test_flow_consistency_router.py` 1건(2099년 가짜 날짜 행으로 직선 매도 판정)·`test_intraday_accumulated_router.py` 통과. 11-20 응답이 분석 수치와 일치(코스피 큰 일관 매도 20일, 다음날 −1.12%·40%). 라이트/다크 × 390/1280 스크린샷, 가로 오버플로 없음. `oxlint` 신규 오류 없음.
**미검증**: 장중 실시간 동작(분 단위로 라벨이 바뀌는 모습, 장 초반 0 구간)은 휴장일이라 확인하지 못했다.

**한계**: 과거 7일 이전은 15분 압축 데이터라 10분 격자가 성기다. 큰 일관 매도 20일(코스닥은 6일)의 다음날 통계는 표본이 작아 우연과 구분되지 않는다. 장중엔 아직 하루가 끝나지 않아 라벨이 바뀔 수 있다.

---

### Phase 5.114 — 외국인 보유 비중 (2026-11-21 사용자 요청, 미완료: 소스 없음)

**목표**: 코스피/코스닥 외국인 보유 비중(= Σ 보유수량×종가 / Σ 시가총액)과 최근 20거래일 외인 순매도의 보유액 대비 비율을 대시보드 타일로 보여준다.

**결과: 구현하지 못했다.** pykrx(`get_exhaustion_rates_of_foreign_investment`, `get_market_cap`)는 `.env`에 `KRX_ID`/`KRX_PW`가 없어 로그인 세션 없이 호출돼 JSON 파싱 오류(KRX가 `LOGOUT` 응답)로 실패했다. data.krx.co.kr `getJsonData.cmd`를 `MDCSTAT03701`(외국인보유량)·`MDCSTAT01501`(시가총액)로 로그인 없이 직접 호출해도 Referer 2종 모두 HTTP 400 `LOGOUT`이었다(공매도 서브포털 `srtLoader`는 무로그인이지만 이 통계는 해당 없음). 숫자를 지어내지 않고 중단했다 — 컬렉터·테이블·타일·엔드포인트 필드를 추가하지 않았다.

**재개 조건**: data.krx.co.kr 무료 회원 가입 후 `.env`에 `KRX_ID`/`KRX_PW` 추가(컨테이너 재생성 필요). 그러면 위 두 pykrx 호출로 구현 가능하다. `macro_series.series`가 VARCHAR(20)이라 계획했던 `foreign_hold_value_kospi`(24자) 등은 못 쓰고 `fhold_value_kospi`/`fhold_ratio_kospi`/`fhold_value_kosdaq`/`fhold_ratio_kosdaq`(17~18자)로 줄여야 한다. ETF/ETN·우선주 포함 여부는 분자·분모를 같은 범위로 맞춰야 하며 소스를 열어 본 뒤 확정한다.

---

### Phase 5.115 — 외인 선물 장중 샘플 15:45 마감까지 연장 + 확정값 대조 (2026-11-23 사용자 요청)

**배경(2026-11-23 분석, 일회성 스크립트)**: "외인이 장 막바지에 현물을 팔고 선물을 산다"는 가설을 점검했다.
- 일별(market_flow 2023-07~2026-11, 810거래일): 외인 현물매도+선물매수 조합은 183일(23%)로 가장 흔한 조합이 아니다(둘 다 매도 276일). 크게 엇갈린 날(현물 ≤ −2,000억, 선물 ≥ +2,000억) 77일의 다음날 코스피 평균은 −0.14%, 상승 58%로 전체(+0.10%, 56%)와 차이가 없다. 외인 선물 순매수와 당일 코스피 등락 상관 0.007, 현물은 0.54. 외인 코스피 현물과 비차익 프로그램 상관 0.91(비차익은 외인 바스켓 매매의 통로라 별도 지표 가치 없음).
- 장중(`intraday_sample`, 81일): 14:30 이후 막판 현물매도+선물매수 26일, 나머지 조합 15~20일. 그러나 **장중 `futures_외국인` 마지막 샘플과 일별 확정값 차이가 평균 약 5,900억**(하루 선물 순매수 절대값 평균 약 7,500억)이다. 2026-11-23: 15:29 샘플 −757억 vs 확정 +5,858억(네이버 `FUT/trend` 직접 호출로 확정값 확인). §5.113도 같은 이유로 이 시리즈를 쓰지 않았다.
- 원인: 샘플링이 `market_hours.is_market_closed`(현물 09:00~15:30)를 따르는데 K200 선물은 08:45~15:45 거래다. 15:30~15:45 구간을 아예 못 본다. 그 15분에 정말 매수가 몰리는지, 장중 소스 값이 늦거나 다른 기준인지 지금 데이터로는 구분할 수 없다.

**목표**: (1) `futures_외국인` 샘플링 창을 선물 거래시간(08:45~15:45, 마감 단일가 반영 위해 15:47까지)으로 넓힌다. (2) 매일 확정값과 장중 마지막 샘플을 대조해 기록한다. 몇 거래일 쌓이면 "막판 15분 몰림"이 실제인지 판정한다.

**범위 밖**: 현물 수급 샘플링 창(09:00~15:30)은 바꾸지 않는다. 신호·자동매매 연결 없음.

**구현 결과 (2026-11-23)**:
- `market_hours.is_futures_session(now_kst)` 추가(평일·KRX 휴장일 제외 08:45~15:47, 15:47 미포함). `is_market_closed` 불변.
- `routers/markets._warm_futures_flow_live`: 선물 창이면 현물 마감(`closed`)이어도 60초 TTL로 재조회하고 18:05 확정 캐시 재사용을 건너뛴다. payload `market_closed`는 계속 "현물 정규장 기준"이라 프론트 계약 불변. 15:47 이후는 기존 5분 재조회/18:05 확정 로직 그대로.
- `collectors/intraday_snapshot.record_futures_flow_snapshot`: 게이트를 `market_closed`에서 `is_futures_session`으로 교체(현물 수급 샘플링 09:00~15:30은 불변). 08:45~09:00은 네이버가 전부 0을 주면 기존 로직상 investors가 비어 자연 스킵(실제 갱신 여부는 미검증).
- 프론트: `IntradayFlowChart`가 시리즈 time을 병합한 카테고리 x축이라 15:30 하드 컷이 없다. 샘플이 쌓이면 15:45까지 자동 표시되어 프론트 수정 없음.
- 확정값 대조: `collectors/futures_flow.collect`가 적재 직후 `build_reconcile_message`로 확정값 vs 마지막 샘플(시각) vs 15:29 이전 마지막 샘플 차이를 `collect_log.message`(job_name='futures_flow')에 기록(새 테이블 없음). 일회성 집계 SQL:
  ```sql
  SELECT date, message FROM collect_log WHERE job_name='futures_flow' AND message LIKE 'reconcile%' ORDER BY date DESC;
  -- 장중 마지막 샘플 직접 조회
  SELECT DATE(time AT TIME ZONE 'Asia/Seoul') d, max(time) last_t FROM intraday_sample
   WHERE series_key='futures_외국인' GROUP BY 1 ORDER BY 1 DESC;
  ```
- 테스트: market_hours/intraday_snapshot/futures_flow collector·live router 단위테스트 추가·수정. 관련 파일 116 passed, 실패 1(`test_basis_live_market_closed_no_cache_history_field_present`는 변경 전에도 실패하던 기존 건), 다중 파일 동시 실행 시 이벤트 루프 ERROR 1건(단독 실행은 통과).
- **미검증**: 15:30~15:45 실제 적재(당일 장 종료 후 구현), 08:45~09:00 네이버 값 갱신 여부, 첫 reconcile 메시지 출력. 내일 장 후 확인 필요.

**후속 (2026-11-24)**
- 08:45~09:00 확인 결과: 네이버 `FUT/trend`가 09:04까지 계속 전부 0을 줬다(backend 로그 `all-zero response`). 그래서 첫 `futures_외국인` 샘플은 09:05:56이다. 우리 코드가 아니라 소스 한계다. 08:45~09:05 선물 수급은 이 소스로는 볼 수 없다.
- 샘플링 창 끝을 15:47 → **16:15**로 늘렸다. 근거는 `market_hours.py` CLOSE_CONFIRM 주석의 실측이다: 마감 후 네이버 값이 15:47 → 15:55 → 16:05에 계단식으로 바뀌고 16:10쯤 굳는다. 15:47에 끊으면 마지막 변화를 놓친다. `test_market_hours`·`test_intraday_snapshot`·`test_futures_flow_live_router` 경계 시각 갱신, 62건 통과.
- 같이 고친 별건 버그(`collectors/live_refresh._run_stock_flow_scan`): `stocks` 마스터에 없는 종목(신규 상장 등, 2026-11-24 로그에 8종목)이 `stock_flow` FK 위반을 냈다. 하나의 세션 트랜잭션이 aborted되면서 뒤 종목이 전부 `InFailedSQLTransactionError`로 실패했다(3시간 948건). 종목마다 SAVEPOINT(`session.begin_nested()`)를 두고, upsert 전에 랭킹 행의 이름/시장으로 `_ensure_stock_master_stub`을 호출하게 했다. 회귀 테스트 `test_scan_stubs_missing_master_and_db_error_does_not_poison_session` 추가, `test_stock_flow_scan.py` 4건 통과.
- 수급 상위(`flow_rank`)가 11-19에서 멈춘 원인(2026-11-24 확인): 전 종목 `stock_flow`를 채우는 20:00 `accumulation_screener`가 두 번 빠졌다. 11-20은 Mac이 17:38에 idle sleep(절전 방지 시작 17:52보다 먼저 잠듦)에 들어가 18:00 본배치와 20:00 스크리너가 모두 누락됐다. 11-23은 이번 작업의 worker 재시작(21:02)이 진행 중이던 스크리너(2500/3917)를 끊었다. 그래서 11-20·11-23의 stock_flow가 200여 종목뿐이고, flow_rank의 80% 부분 적재 방지 규칙이 그 날들을 건너뛰었다. 11-24 20:00 스크리너가 ka10059 다일치 응답으로 11-20~11-24를 다시 채우고, 21:30 flow_rank가 최근 5거래일의 빈 날을 채운다(코드 변경 없음). `accumulation_pick` 11-20·11-23분은 복구하지 않는다(스크리너는 최신일만 판정).
- 장중 절전도 확인: 11-24 11:04(9분)·13:20(5분)·15:36(17분) idle sleep. 그래서 절전 방지(`scripts/launchd/com.changsik.stock.keepawake.plist`)를 평일 **07:50~22:05**로 넓혔다(원래 17:52~22:02). 잠든 Mac을 깨우는 `sudo pmset repeat wakeorpoweron MTWRF 07:45:00`은 관리자 암호가 필요해 사용자가 직접 실행해야 한다(아직 미설정 — `pmset -g sched`에 repeat 없음).
- 운영 주의: 20:00~21:30에는 worker를 재시작하지 않는다(스크리너 → flow_rank 순서가 끊긴다).

**실측 (2026-11-24 장 후)** — 위 "미검증" 3개 중 2개 해소
- 15:30 이후 실제 적재 확인: 당일 `futures_외국인` 샘플 400개, 마지막 샘플 16:14.
- 첫 reconcile 메시지 출력 확인(`collect_log`): `확정=+688,500 마지막샘플(16:14)=+711,500 차이=-23,000 | 15:29이전=+1,647,800 차이=-959,300`(백만원).
- 값 흐름: 15:29 +16,478억 → 15:56 +14,984억 → 16:05~16:14 +7,115억 → 18:00 확정 +6,885억. 15:29 대비 차이의 대부분(약 -7,900억)은 16:05 전후 소스 정정이고, 16:15 이후에도 소폭(-230억) 더 바뀌었다(11-11에도 16:10→18:01 사이 변경 실측). **장중·16:15 마지막 값은 잠정, 18:00 배치가 확정**이다. 장 막판 '선물 대량 매수'처럼 보이는 차이는 실제 매매가 아니라 소스 정정이다.
- 08:45~09:05 구간은 소스가 0만 줘서 계속 확인 불가(위 후속 참고).
- 5.116(NQ 동조도) 장중 화면 동작은 아직 미검증.

---

### Phase 5.116 — 코스피·나스닥 선물 장중 동조도 카드 (2026-11-23 사용자 요청)

**배경**: 2026-11-23 코스피는 일본 휴장일에 장중 NQ(나스닥100 선물)와 같은 시각에 같이 빠지고(11:00~11:45 NQ 25,825→25,662, 코스피 4,700→4,602) 같이 반등했다(→12:30 NQ 25,892, 코스피 4,695). NQ는 일요일 트럼프 Truth Social 글 이후 08:00 개장 직후 +2.2% 갭. 사용자 질문은 "오늘 움직임이 한국 고유 요인인가, 글로벌 요인인가"였다. 이를 매일 숫자로 보여 주는 카드를 만든다. §5.107: 정규장 5분 수익률 기준 대형주–NQ 동시 상관 0.29~0.60, 시차 상관은 0에 가까움(선행 아님). NQ 소스(yfinance)는 약 10분 지연.

**정의(실측 확정, 2026-11-23)**
- 정렬: NQ 5분봉(`intraday_sample`, resolution 300, yfinance)의 타임스탬프는 *봉 시작* 시각이고 `nq_futures`는 15분 압축 대상이 아니다(`intraday_compaction`은 resolution 0만 처리) — 해상도 혼재 없음, 2026-08-27~ 전 구간 5분. 코스피 1분봉은 5분 버킷(분//5×5)의 마지막 종가를 쓰며, 버킷 T의 마지막 종가와 NQ 라벨 T 봉 종가가 같은 순간(T+5분)이다. 15:30~15:35 종가 봉은 마지막 버킷(15:25)에 합친다. 기준점(시가): 코스피 첫 1분봉 시가, NQ는 08:55 봉 종가(= 09:00 시점). 코스피 1분봉 일부 분이 비어 있어(382~384행/일) 5분 버킷으로 묶어 쓴다.
- 오늘 09:00~(코스피·NQ 둘 다 있는 마지막 5분)의 5분 수익률(%) 쌍 → `corr`, `beta`(= cov/var, 코스피 = beta × NQ), `r2`(= corr²). 쌍 12개 미만이면 판정 없음.
- 등락 분해: 코스피 시가 대비 등락(%) = beta × NQ 같은 구간 등락 + 한국 고유(잔차). 밤사이 갭: 전 거래일 15:30 NQ(15:25 봉 종가) → 오늘 09:00 NQ 변화 vs 코스피 시가/전일 종가 갭.
- 과거 기준: 오늘 이전 거래일 중 코스피·NQ 쌍이 12개 이상인 날의 정규장 전체 일별 corr 분포(10분 메모리 캐시). 라벨은 분포의 1/3·2/3 분위수에서 계산(하드코딩 임계값 없음): 상위 1/3 동조 강함, 하위 1/3 동조 약함, 나머지 보통, 과거 일수 10 미만이면 라벨 없음. 장중에는 일부 구간 corr을 하루 전체 분포와 비교하므로 어긋날 수 있다.

**표시**: 참고용(매매 신호 아님). 라벨·상관은 중립색, 등락 수치의 ▲▼만 방향색. 설명 토글에 정의, NQ 약 10분 지연, "상관은 인과·예측이 아님"을 적는다.

**구현 결과(2026-11-23)**
- 백엔드: `quant/nq_comovement.py`(순수 함수: 리샘플·수익률 쌍·regression·decompose·overnight_gap·history_summary·label_corr), `routers/comovement.py` `GET /api/markets/nq-comovement`(DB만 읽음, 외부 호출 없음, 과거 분포 10분 캐시), `main.py` 라우터 등록. 신호·자동매매·킬스위치·positioning_snapshot은 건드리지 않았다.
- 프런트: `api.js` `fetchNqComovement`(정적 배포는 null), `components/dashboard/NqComovementCard.jsx`, `DashboardPage.jsx`(기존 1분 티어 합류, 외인 매도 일관성 카드 아래), `index.css` `.nc-*`. 라벨·상관은 중립(굵기), ▲▼만 방향색, 주황 없음. 설명 토글에 정의·과거 분포·NQ 약 10분 지연·"상관은 인과·예측이 아님, 참고용 — 매매 신호 아님".
- 실측(2026-11-23 정규장 78버킷, 쌍 78개, 장 마감 기준): corr 0.714, beta 2.10, R² 51%. 코스피 시가 대비 −0.56%(4,734.9 → 4,708.54) = 나스닥 설명 −0.09%(NQ 같은 구간 −0.04% × beta) + 한국 고유 −0.47%. 밤사이 NQ −1.69%(11-20 15:30 → 09:00), 코스피 시가 갭 −2.77%. 11:00 4,694.68→11:45 4,598.21 / NQ 25,825→25,662 등 사용자 관찰과 일치. 과거 일별 corr 분포 57거래일: 중앙값 0.65, 1/3 경계 0.61, 2/3 경계 0.68, 오늘은 74백분위 → "동조 강함". 분포가 좁아(0.61~0.68) 라벨 경계 사이 간격이 작다.
- 검증: `test_nq_comovement.py` 9건 + `test_nq_comovement_router.py` 1건(2099년 가짜 날짜 행) 통과. 라이트/다크 × 390/1280px 스크린샷 확인, 가로 오버플로 없음. `oxlint` 신규 오류 없음. backend 재시작.
- **미검증**: 장중 실시간 동작(NQ 약 10분 지연으로 as_of가 코스피보다 뒤처지는 모습, 장 초반 쌍 12개 미만 구간)은 장 마감 후라 확인하지 못했다.
- **한계**: 베타 2.10은 NQ 5분 변동이 코스피보다 작은 구간이 많아 커지며 해석에 주의(R² 51%). 과거 57거래일은 NQ 적재(2026-08-27~)와 코스피 1분봉이 겹치는 날만 쓴다(NQ 75일 중 쌍 부족·누락일 제외). 장중 corr은 일부 구간이라 하루 전체 분포와 단순 비교는 거칠다. 상관은 인과·예측이 아니다.

---

### Phase 5.117 — 수급 상위 투자자·방향 선택 + 이상 거래 카드 (2026-11-24 사용자 요청)

**배경**: 2026-11-24 알테오젠(196170)은 −5.16%, 거래대금 1,722억(거래대금 상위 30위), 거래량 105만주(전일 36만주의 2.9배), 기관 −551억, 외국인 +1.8억(장중 잠정), 공매도 231억(전일 69억의 3.3배)이었다. 그런데 대시보드 어디에도 노출되지 않았다. 원인: (1) "수급 상위" 카드는 `flow_rank`의 **외국인 순매수(buy)만** 보여 준다. 기관이나 순매도 순위는 데이터(`investor` foreign/institution × `side` buy/sell, 각 40위)가 있어도 화면에 없다. (2) 거래대금 상위·실시간 관심은 상위 5개라 30위는 안 보인다. (3) "거래량 급증 + 대량 순매도 + 공매도 급증"처럼 나쁜 쪽 이상 신호를 모아 보여 주는 카드가 없다. 별개로 `flow_rank`가 11-19에서 멈춘 문제는 §5.115 후속에 기록(11-24 저녁 자동 복구 예정).

**A. 수급 상위 카드 선택**: 투자자(외국인/기관) × 방향(순매수/순매도) 토글. 기존 `GET /api/markets/flow-rank?investor=&side=&days=` 그대로 사용. 선택값은 로컬 상태(기본 외국인·순매수 유지). 확정 기준일 표시(`StaleDate`) 유지.

**B. 이상 거래 카드**(참고용, 매매 신호 아님): 당일(장중이면 잠정) 종목별로 세 조건을 본다.
- 거래대금 급증: 오늘 거래대금 ÷ 직전 20거래일 평균 거래대금 ≥ 2.0
- 외인+기관 대량 순매도(또는 순매수): |외국인+기관계 순매수| ≥ 오늘 거래대금의 10% 그리고 ≥ 50억
- 공매도 급증: 오늘 공매도 거래대금 ÷ 직전 20거래일 평균 ≥ 2.0 (오늘 값이 없으면 판정 제외)
- 두 조건 이상 충족 종목을 "매도 쏠림"(수급 음수)과 "매수 쏠림"(수급 양수)으로 나눠 보여 준다. 기본 탭은 매도 쏠림. 정렬은 |순매수| ÷ 거래대금 내림차순.
- 데이터: 오늘 거래대금은 `value-rank/live` 캐시(장중)·`value_rank`(마감 후), 수급은 `stock_flow`(장중 10분 스캔 잠정치, 거래대금 상위 약 155종목만 — 범위 한계 표시), 공매도는 `short_selling_stock`. 직전 20일 평균은 `stock_ohlcv`(close×volume) 또는 `value_rank` 이력. 외부 호출 추가 없음. 임계값은 첫 배정값(검증 안 됨)이며 이름 붙은 상수로 둔다.
- 2026-11-24 알테오젠이 매도 쏠림에 잡혀야 한다(검증 기준).

**제약**: 신호·자동매매 연결 없음. worker 재시작 금지(20:00 스크리너·21:30 flow_rank 보호, §5.115 후속). DESIGN.md 색 규칙 준수.

**구현 결과 (2026-11-24)**:
- 구현: (A) `DashboardPage.jsx` 수급 상위 카드에 투자자(외국인/기관) × 방향(순매수/순매도) `.toggle-chip` 토글(기본 외국인·순매수, 변경 시 `fetchFlowRank` 재조회, 순매도는 `▼`+파랑·순매수는 `▲`+빨강, `StaleDate` 유지). API는 기존 그대로. (B) `quant/flow_anomaly.py`(순수 함수, 상수 `VALUE_SURGE_MULT`/`FLOW_SHARE_MIN`/`FLOW_ABS_MIN_MILLION`/`SHORT_SURGE_MULT`/`MIN_CONDITIONS`), `routers/anomaly.py` `GET /api/markets/flow-anomaly`(60초 캐시, 외부 호출 없음), `FlowAnomalyCard.jsx`(매도 쏠림 기본/매수 쏠림 탭, 행 클릭 시 종목 모달, 설명 토글), `api.js fetchFlowAnomaly`(정적 배포 null), 대시보드 Top5 그리드 아래 1분 티어 합류. 오늘 거래대금은 `flow_rank._value_rank_live_cache`를 읽기만 하고(`_warm_value_rank_live`는 캐시 미스 때 네이버를 호출하므로 쓰지 않음) 캐시가 비었거나 DB `value_rank`가 더 최신이면 `value_rank` 최신일로 폴백한다. 20일 평균은 `stock_ohlcv` close×volume/1e6(500종목 이상 적재된 직전 거래일 최대 20일, 10일 미만이면 종목 제외), 공매도 평균은 5일 이상일 때만 판정(미만·오늘 값 없음은 "공매도 제외"로 표시).
- 검증: `test_flow_anomaly.py` 7건·`test_flow_anomaly_router.py` 1건(2099년 가짜 행, 캐시 주입) 통과. 11-24 장중 실응답에서 알테오젠(196170)이 매도 쏠림에 포착(거래대금 1,725억, 기관+외국인 −549억, 비중 32%, 공매도 2.5배; 거래대금 배수는 1.8배라 거래대금 급증은 미충족, 수급·공매도 두 조건). 판정 150종목, 매도 쏠림 1·매수 쏠림 8. 라이트/다크 × 390/1280px 스크린샷(수급 상위 토글 조합, 이상 거래 두 탭), 가로 오버플로 0, `oxlint` 신규 경고 없음.
- **미검증**: 장중 갱신 동작(잠정치→마감 후 확정 전환), 설명 토글 문구 화면 확인, 임계값의 타당성(첫 배정값, 과거 검증 없음). 수급 상위 데이터가 11-19에서 멈춘 건 별건(저녁 배치 복구 예정).
- **한계**: 수급은 거래대금 상위 약 155종목만 장중 스캔하므로 그 밖의 종목은 판정하지 않는다. 공매도 데이터가 약 28개 관찰 종목에만 있어 대부분 종목은 거래대금·수급 두 조건만으로 후보가 된다. backend 프로세스의 value-rank/live 캐시는 대시보드 폴링이 채우므로 아무도 열지 않았으면 `value_rank` 폴백(전 거래일)이다.

### Phase 5.118 — 수동 매수 시 사용자 청산 조건 (2026-11-25 사용자 요청)

**경위**: 처음엔 "조건 알림(알림 전용)"으로 만들었으나 사용자의 의도는 수동 매수 때 고른 조건으로 엔진이 **실제 매도 주문**을 내는 것이었다. 알림 전용 기능(ExitRulesCard·감시 루프·알림 API·exit_rule/exit_bookmark 테이블·kt00018 보유조회 추가분)은 모두 제거하고 수동 매수 조건으로 흡수했다. 사용자가 이 실거래 규칙 변경을 명시적으로 요청했다(수동 진입 포지션의 청산 판정에 한정).

**규칙(자동 진입은 불변)**:
- 자동 진입(엔진 신호): 기존 고정 규칙 그대로(손절 -1.5%/경보 -0.8%, +1% 트레일 전환, 고점 -0.5%, 15:20 강제청산, 외인 수급 반전). `quant/auto_trade_rules.py`·킬스위치는 수정하지 않았다. `entry_source`가 NULL이면 기존 코드 경로를 그대로 탄다.
- 수동 진입(`POST /api/auto-trade/manual-buy`에 `rules`를 준 경우): 사용자 조건(익절 %, 손절 %, 고점 대비 하락 % [선택: 진입가 +X% 도달 후부터], 목표가, 손절가; 여러 개 동시, 먼저 닿는 조건으로 청산) + **15:20 장마감 강제청산·외인 수급 반전은 그대로 적용**. 기본 손절(-1.5%)·위험경보 손절(-0.8%)·+1% 트레일 전환은 적용하지 않는다. 손절 조건이 없으면 UI가 주황 경고와 confirm 문구로 명시한다(차단은 하지 않음). 종목·수량은 0167A0 1주(5만원 주문 캡) 그대로.
- `rules`를 생략한 manual-buy는 기존처럼 엔진 고정 규칙으로 관리된다.

**구현**:
- DB(마이그레이션 `d9a4f2b6c1e8`를 이번 설계로 고침: downgrade→수정→upgrade): `auto_trade_state.entry_source`(NULL/'manual'), `manual_exit_rules`(JSON 텍스트 `{"rules","original","modified_at"}`; 수정해도 원래 조건 보존), `exit_preset`(조합 프리셋, 시드 2개). 다른 테이블 변경 없음. `idle` 복귀 시(`_execute_sell`·30초 감시 매도·/sync) 다른 entry_* 필드와 함께 리셋. 조건 JSON이 깨졌으면 안전 측으로 엔진 고정 규칙으로 폴백.
- `quant/exit_rules.py` 순수 함수: `validate_rules`(pct 0<v≤50, 가격>0, 목표가>현재가, 손절가<현재가, 종류별 1개), `decide_manual_exit`(경계 포함, 동시 충족 시 손절→익절→트레일 순 사유; peak는 기존 `peak_price`, 초기값=진입가), `trigger_price`.
- `collectors/auto_trader.py`: 60초 경로 `_handle_position`(분기) → `_handle_manual_position`(사용자 조건 판정 후 고점 갱신, 이어서 `_check_forced_exits`로 강제청산·외인반전), 30초 실시간 호가 경로 `watch_stop_loss`(분기) → `_watch_manual_position`(조건 판정만). 매도는 둘 다 기존 `_execute_sell` 재사용(새 주문 경로 없음, `_position_lock` 안). 새 event_type `exit_manual_rule`(성과 집계·거래 보기에 포함), reason에 조건·값·진입가 대비 % 기록.
- `routers/auto_trade.py`: manual-buy body 검증(주문 전 400), manual_entry 로그 reason에 청산 조건 기록; `PUT /api/auto-trade/manual-exit-rules`(수동 진입 보유 중에만, 주문 없음, `manual_rules_update` 로그); `GET/POST/DELETE /api/auto-trade/exit-presets`; `GET /state`에 `entry_source`·`manual_exit_rules`(조건별 발동가 원·트레일 활성 여부·원래 조건·수정 시각)·`engine_rules`(엔진 상수)·대기 중 `reference_price`(최근 1분봉 종가, 미리보기용) 추가. CORS에 PUT/DELETE 추가.
- 프론트: `components/ManualTradePanel.jsx`(+`exitRules.js`). 매수 전: 청산 조건 접기/펼치기(기본 접힘, 접힘 시 선택 조건 요약 한 줄 + 매수 버튼, 손절 없으면 주황; 펼치면 프리셋 select + 숫자 input + 조합 프리셋 칩/저장 + 선택 목록 발동가 미리보기), `aria-expanded`/`aria-controls`, 접힘 상태 localStorage. confirm에 조건 요약, 매수 직후 결과 메시지에 적용 조건. 보유 중 수동 진입: 상단 "매수 시 조건"(진입 시각·진입가·조건별 발동가, '수정됨 hh:mm'과 원래 조건) + "이 포지션은 사용자 조건 + 장마감·외인반전으로 청산" 표 + 접이식 조건 수정. 자동 진입이면 `/state`의 `engine_rules`로 만든 고정 규칙 표(하드코딩 제거). 조건 알림 영역 삭제. 매매일지에 '수동 조건 청산/수정' 라벨.

**테스트**: `tests/test_exit_rules.py` 55건(판정 경계값·트레일 활성화·검증·manual vs auto 분기·손절 없는 manual은 기본 손절 미적용·강제청산/외인반전 manual에도 적용·30초 경로·`_execute_sell` 경유·리셋·manual-buy body 검증·PUT). 실 `AutoTradeState`/킬스위치에 닿지 않는 가짜 세션 기반. 전체 pytest: 4 failed(기존 `test_basis_live_router` 1, `test_market_minute_bars` 1, `test_markets_positioning_hitrate_router` 2)·92 errors(실제 킬스위치 ON 가드로 `test_auto_trader_collector`·`test_auto_trade_router` 거부, 정상). 거부된 기존 테스트의 회귀 확인은 **임시 별도 DB**(`stock_scratch118`, alembic upgrade 후 실행·삭제)에서 해당 5개 파일 155건 전부 통과로 대신했다(실 DB·킬스위치는 건드리지 않음).

**검증**: 프론트 빌드, Playwright(route mock; POST/PUT/DELETE 차단, confirm dismiss) 라이트/다크 × 390/1280px × 대기·수동보유·수정됨·자동보유 × 접힘/펼침 스크린샷 확인, 접힘 토글 aria-expanded·localStorage 확인, 가로 넘침 없음. worker는 `idle` 상태에서 재시작해 반영.

**미검증(정직하게)**: 실제 수동 매수→조건 도달→실제 매도 주문 end-to-end(실거래라 실행하지 않음; `_execute_sell`은 기존 경로이고 단위 테스트는 가짜 키움). 실시간 장중에서 30초 경로의 호가 기반 판정 지연·1분봉 종가 기반 60초 경로와의 판정 차이, 호가 단위 보정(발동가는 순수 계산값), 15:20 이후 manual 포지션의 EOD 판정이 `status='holding'` 고정(수동은 trailing 전환 없음)이라 "트레일링이면 오버나잇 허용" 조건이 수동에는 해당하지 않는 점의 실제 영향, 수동 포지션 재시작 후 복원(DB에 저장되므로 이론상 유지, 실측 안 함).

#### Phase 5.118 후속 — 조건 가이드·검증 (2026-11-25 사용자 요청: "조건을 잘못 쓰거나 이해 못하고 쓸 수 있으니 guide와 validate")

**원칙**: 검증은 백엔드 단일 소스(`quant/exit_rules.analyze_rules`). 프론트는 표시·입력 힌트만 하고 판정은 서버가 한다. `validate_rules`는 analyze의 errors만 쓰는 래퍼(`(rules, errors 목록)`)로 정리. 판정 로직(`decide_manual_exit`)은 손대지 않았고 시나리오도 그 함수를 그대로 호출한다. 킬스위치·`auto_trade_rules.py`·자동 진입 규칙 불변.

**API**: `POST /api/auto-trade/manual-exit-rules/analyze`(rules, 선택 entry_price/peak; 주문·상태 변경 없음, 기준가=`/state`의 reference_price와 같은 1분봉 종가, 보유 중이면 현재 포지션 진입가·고점) -> `{rules, errors, warnings, infos, scenarios, reference_price, entry_price}`. manual-buy·PUT: errors면 400 `{message, errors[]}`, warnings가 있는데 `acknowledge_warnings`가 true가 아니면 409 `{needs_acknowledge, warnings[]}`(주문·저장 없음). 프리셋 저장도 errors 있는 조합은 400.

**차단(errors) 규칙**
| 규칙 | 기준 |
|---|---|
| 조건 개수·중복 | 최대 5개, 같은 종류 중복 불가 |
| 익절 % + 목표가 / 손절 % + 손절가 | 동시 불가(하나만) |
| 범위 | 익절·손절 0.2~30%, 고점 대비 0.1~10%, 도달 후 0.1~30% (경계 포함), 가격>0, activate는 고점 대비에만 |
| 트레일 무력화 | 익절(또는 목표가 환산 %) <= 도달 후 값 |
| 노이즈 청산 | 고점 대비 하락폭(현재가 x %) < 호가단위 2틱(ETF 5원 x 2 = 10원) |
| 즉시 발동 | 목표가 <= 기준가, 손절가 >= 기준가 (보유 중 수정이면 기준가=현재가) |
| 모순 | 손절가(또는 환산)가 익절가 이상 (가격끼리는 기준가 없이도 비교) |

**주의(warnings, 확인 후 진행)**: 손절 조건 없음(도달 후 없는 트레일만 있으면 "사실상 손절 역할" 문구로 대체) / 도달 후 없는 고점 대비(진입 직후 작동, +0.3% 후 -X% 예시 손실률) / 하락폭 > 도달 후(트레일 청산가가 진입가 아래, 최악 %) / 손익비 < 1 / 익절 < 0.3% / 손절 < 0.3%(일중 변동 통계 있으면 "최근 N일 평균 일중 변동 X%" 포함) / 익절이 최근 20일 일중 최대 상승폭(일봉 (고가/시가-1) 최대)보다 큼(거의 닿지 않음). 통계는 `stock_ohlcv` 최근 20거래일(5일 미만이면 문구 생략).
**안내(infos, 확인 요구 안 함)**: 약 30초 감시라 급변 시 불리하게 체결 가능 — 확인창을 매번 강제하지 않으려고 warnings가 아니라 별도 `infos`로 둠.
**시나리오**: 기준가에서 4개 경로(곧장 상승 / 중간까지 올랐다 꺾임 / 오르지 않고 하락 / 소폭 상승 후 15:20)를 0.05% 간격으로 `decide_manual_exit`에 흘려 "어느 조건으로 약 몇 원(±%)에 청산"을 문장화. 가상 경로이며 예측이 아님을 화면에 표기.

**프론트**: `ManualTradePanel.jsx` — 조건 변경 300ms 디바운스로 analyze 호출(접힌 상태에서도, 버튼 비활성에 필요). 오류=주황 채움+아이콘(빨강 미사용), 주의=주황 윤곽 점선, 안내·시나리오=회색. 접힌 줄에 "오류 N · 주의 N" 배지, errors 있으면 매수/수정 버튼 비활성+이유. 종류별 허용 범위 힌트, 고점 대비 선택 시 "도달 후 %" 기본 1%(비우면 즉시 작동+주의). '조건 가이드' 접이식(기본 접힘, localStorage): 종류별 설명+기준가 예시, OR 규칙, 익절/고점 대비 관계, 수동 추가 규칙, 추천 조합 3개 버튼(① 고정 익절형 +1/-1, ② 추세 추종형 +1% 도달 후 고점 -0.5%·손절 -1%, ③ ②+익절 +3%). 매수/수정 confirm은 클릭 시 최신 analyze 결과의 warnings를 포함하고 확인 후 `acknowledge_warnings: true`로 요청. '수정됨 hh:mm' 배지는 회색(`badge-neutral`).
**프리셋 교체**: 모순 조합(익절 + 도달 후 없는 트레일)이던 시드를 추천 3개로 교체(마이그레이션 `d9a4f2b6c1e8` 시드 수정 + 실 DB의 시드 2행 UPDATE·1행 INSERT; 사용자 생성 프리셋은 없었고 건드리지 않음).

**테스트**: `tests/test_exit_rules.py` 96건(analyze 각 error/warning 경계값, 시나리오 결과가 decide_manual_exit와 일치, 라우터 400/409/확인 후 진행·analyze 무부작용·프리셋 저장 거부; 주문은 가짜 클라이언트). 전체 pytest: 4 failed(기존 동일 4건)·92 errors(킬스위치 가드, 정상); 가드 거부 파일은 임시 DB `stock_scratch118`(삭제함)에서 188건 통과. **검증**: 프론트 빌드, Playwright(POST는 analyze 외 차단, confirm dismiss) 라이트/다크 x 390/1280 x 가이드 펼침·오류·주의·추천 조합 적용 스크린샷 확인, 가로 넘침 없음.
**미검증(정직하게)**: 보유 중(`ManualPosition`) 수정 UI의 analyze(entry/peak 전달)는 단위 테스트(API)만 하고 화면은 스크린샷 확인 안 함. 확인창(window.confirm) 실제 문구는 dismiss만 해서 매수/수정 성공 경로를 브라우저로 끝까지 타지 않음. 호가단위는 ETF 5원 고정 상수(코드에 호가단위 함수가 없었음; 다른 종목 확장 시 가격대별 규칙 필요). 일중 변동 통계는 일봉 기반 근사. 실제 체결 슬리피지·30초 지연은 시나리오에 반영되지 않음.

---

### Phase 5.119 — NXT 마감(20:00) 후 개별 종목 EOD 재수집 + 마감 후 거래대금 라이브 우선 (2026-11-25 사용자 지적)

**경위**: "장 마감인데 히트맵이 오늘자 정보가 아닌 것 같다". 18:00 본배치의 개별 종목 시세 의존 잡(value_rank, stock_ohlcv_watchlist, volume_profile_daily)은 NXT 애프터마켓이 20:00까지 거래 중인 18:05 시점 값이라 확정 종가가 아니었다(실측: SK하이닉스 value_rank 18:05 -11.74%, 마감 후 -12.44%). 프런트는 NXT 마감 후 `market_closed:true`가 되면 18:05 EOD 스냅샷으로 되돌아가 19:59까지 보이던 최신 값이 뒤로 가는 현상이 있었다.

| 항목 | 상태 |
|---|---|
| `scheduler.py` `_run_post_nxt_close_job`(평일 20:05 KST, id=`post_nxt_close_recollect`): value_rank -> stock_ohlcv_watchlist -> volume_profile_daily 순차 run_job, KRX 휴장일 skip, 재실행 안전(upsert) | 완료 |
| 18:00 본배치는 그대로 유지(당일 값 조기 확보, 20:05에 덮어씀). 잘못된 "18:00은 NXT 마감 후" 전제 docstring 정정 | 완료 |
| 프런트 `shouldUseValueRankLive`(liveFallback.js): 장중=라이브, 마감 후엔 라이브 date가 EOD date보다 최신일 때만 라이브(배치 지연/실패 대비). Dashboard `effectiveValueRank`·`fetchValueRankAuto` 적용 | 완료 |
| 테스트: 새 잡 등록/순서/휴장일 skip 3건 추가(frontend엔 테스트 러너 없음, 빌드·lint로 확인) | 완료 |
| `stock_ohlcv_watchlist.collect(refresh_target=True)`: 18:05에 이미 당일 행이 생긴 종목은 기존 로직(`existing_max >= target_date` 조기 반환)이 건너뛰어 재수집이 2행만 덮어썼다 → 20:05 잡에서만 당일 하루치를 강제 재조회(테스트로 플래그 전달 확인) | 완료 |
| 2026-11-25 당일분 수동 재수집으로 DB 정정 — value_rank 000660 -11.74%→-12.44%, stock_ohlcv 000660 close 1,022,000→1,014,000(네이버 NXT 최종가 1,014,000·-12.44%와 일치) | 완료 |

**남은 것 / 한계**:
- 20:00~20:05 사이엔 여전히 18:05 값이 표시된다.
- ETF 순유입(etf_stats)·개인 방향성은 소스(referenceDate)가 T+1이라 범위 밖.
- 수급 상위(flow_rank)는 소스 지연으로 21:30 catch-up까지 전일 확정치(라벨 있음).
- 과거 날짜의 stock_ohlcv(예: 11-24 이전)는 18:05 값 그대로다 — 이번엔 당일분만 정정했다.
- value-rank/live 마지막 캐시(19:56, -13.3%)는 NXT 마감 직전 중간값이라 확정값과 다를 수 있다(20:05 재수집이 기준).

---

## 7. 리스크 / 미확정 사항

| 항목 | 내용 | 대응 |
|---|---|---|
| 키움 rate limit | 공식 수치 미공개 (1~20건/초 관측치 상충) | 초기에 실측, 클라이언트에 보수적 rate limiter 내장 |
| 선물 수급 소스 | KIS `FHPTJ04030000`의 선물 시장코드 지원 여부 미검증 | Phase 4에서 실호출 검증, 실패 시 KRX/네이버 파싱 |
| pykrx 안정성 | 2026-02 개편 후 **data.krx.co.kr 무료 회원 로그인 필수**(KRX_ID/PW 없으면 HTTP 400 전면 차단 — 구현 중 실확인). 무인증 크롤링 시대는 끝남 | 무료 가입으로 당장은 사용 가능하나, KIS `FHPTJ04040000` **또는 키움 `ka10051`**(2026-07-19 실호출 확정, §1 참고 — 종합 행 1개로 시장 전체 13분류 순매수, 과거 일자 조회 가능)로의 1차 소스 교체를 권장 |
| yfinance 429 | 2024~2025 rate limit 사태 반복 | 하루 1회 배치 + FRED 백업 자동 전환 |
| KOFIA freesis 파싱 | 비공식 통계 화면 POST 파싱 — 사이트 개편 시 장애 가능 | collect_log 실패 감지, 일별 T+1 지표라 하루 지연 허용 가능 |
| ka20001 등락 종목수 | REST 응답에 구 opt20001의 상승/하락 종목수 필드가 있는지 미확정 | 1.5-1 probe로 실측 확정, 없으면 pykrx 카운트(일별)/네이버 파싱(장중) 대안 |
| 두바이유 일별 | 무료 공식 API 없음 | WTI/브렌트만 우선, 두바이는 월별 or 오피넷 파싱 |
| 수급 데이터 시점 | 확정치는 장마감 후 | 장중에는 잠정치(`ka10063`)임을 UI에 명시 |
| 지수 시세 소스 | KRX Open API(`idx/kospi_dd_trd` 등)가 **403 Forbidden**(서비스 이용 승인 미비, 2026-07 확인)이라 `/api/markets/{market}/series`가 라이브 500을 반환. `index_ohlcv`를 배치로 채워 라우터는 DB만 읽도록 전환(collectors/ohlcv.py) — 코스피/코스닥은 yfinance(`^KS11`/`^KQ11`) 1차 + 네이버 fchart(`fchart.stock.naver.com/siseJson.naver`, 비공식) 폴백, 코스피200선물(k200_futures)은 yfinance에 심볼이 없어 네이버 fchart(symbol=FUT)만 사용. 두 소스 모두 거래대금(원화 금액)을 제공하지 않아 `index_ohlcv.value`는 당분간 NULL(거래대금 차트는 0으로 표시) | 임시 조치 — 추후 키움 차트 TR(OHLCV+거래대금)로 교체 예정. KRX Open API 승인이 나면 되돌릴 수 있도록 `krx_client.py`/`services.get_index_series`·`get_futures_series`는 그대로 보존 |

### Phase 5.120 — 과거 데이터 정정 + 반복 회귀 원인 분석·재발방지 계획 (2026-11-25 사용자 요청)

**경위**: 5.119 후속으로 사용자 요청 — "과거분도 바로잡고, 왜 버그가 회귀하는지 확인하고 재발방지 대책을 세워라. 테스트 코드도 의미가 없어 보인다."

#### A. 과거 데이터 정정 (완료)

| 항목 | 상태 |
|---|---|
| stock_ohlcv NXT 중간값 잔존 여부 — 표본 60종목 5,853행 대조 결과 **0건**. 증분 수집이 다음 날 직전 행을 다시 받아 덮어써 자동 복구되고 있었다(당일 20:05 재수집은 5.119로 해결) | 확인 |
| **별개 버그 발견: 수정주가 미반영** — 액면분할(×2)·병합(×0.2)·ETF 분배금(×1.00x) 후 소스는 과거를 소급 조정하지만 DB는 옛 가격 그대로. 전 종목 1,073개 전체 이력 대조 → **71개 종목** 전체 재적재 | 완료 |
| `services.fetch_and_upsert_stock_ohlcv`: 증분 조회를 14일 겹치게 받아 확정 구간(직전 행 제외) 종가가 DB와 다르면 그 종목 최초일부터 전체 재적재. 온디맨드(routers/stocks.py)·배치 공용 | 완료 |
| `volume_profile_daily` 과거 스냅샷: `_snapshot_stock`이 target_date를 무시하고 최신 N봉을 쓰던 잠복 버그 수정(`get_stock_series_from_db(as_of=)`). 영향 71종목 5,026건 + 나머지 전 종목 과거 스냅샷 재계산 | 완료 |
| `value_rank` 과거분(18:05 중간값) — 소스가 날짜 조회를 지원하지 않아 **복구 불가**. 영향: 회전율 이력·시가총액 이력(routers/stocks.py)·관심종목 편입(watchlist_sync)에 소폭 오차. 11-25부터는 20:05 재수집으로 확정값 | 한계 |
| 테스트 4건 추가 — 전부 **수정 전 코드로 되돌려 실패하는 것을 확인**한 뒤 넣음(당일 덮어쓰기, 분할 전체 재적재, 과재적재 방지 가드, 스냅샷 as_of) | 완료 |

#### B. 왜 같은 종류 버그가 반복되는가 (근거)

PLAN.md 127개 Phase 중 "시간대별 데이터 신선도"(장 마감 후 낡은 값·EOD/라이브 전환·배치 시각) 계열 사용자 지적/수정이 최소 12회: 5.4, 5.6, 5.9, 5.21, 5.22, 5.43, 5.53, 5.59(전면 재점검), 5.62, 5.104~5.105, 5.115, 5.119. "전면 재점검"(5.59) 이후에도 재발했다.

1. **시간 규칙이 한곳에 없다.** 소스마다 확정 시각이 다르다(KRX 15:30, NXT 20:00, 선물 15:45→16:15, 본배치 18:00, flow_rank 21:30, ETF/예탁금 T+1, 미국장 07:30). 이걸 각 라우터·수집기·프런트 카드가 따로 판단한다(`valueRankLiveActive`, `closedLiveIndexRowOf`, `pickClosedBasis`, `pickClosedFuturesFlow`, `fetchValueRankAuto`, `required_confirm_kst` …). 새 기능은 그중 하나를 복사하거나 새로 만들고, 놓친 시간대가 다음 버그가 된다.
2. **틀린 전제가 문서로 굳는다.** "18:00 = NXT까지 마감"(stock_ohlcv_watchlist docstring)처럼 한 번 쓴 가정이 이후 작업의 사실처럼 인용된다. 데이터에 "언제 수집했는지"(collected_at)가 없어 가정을 데이터로 검증할 방법도 없다.
3. **테스트가 구현을 따라 쓰인다.** 고정 시각 + mock으로 "작성자가 생각한 경로"만 검증한다. 실례(이번 세션): 5.119 첫 구현의 테스트는 REGISTRY를 `object()`로 바꿔 호출 순서만 확인해 통과했지만, 실제 재수집은 조기 반환으로 2행만 덮어쓰고 있었다 — 행 수를 직접 보기 전까지 아무 테스트도 잡지 못했다. 버그 수정 테스트가 "수정 전 코드에서 실패하는지" 확인된 적이 없다. 프런트에는 테스트 러너 자체가 없다.
   또 테스트가 운영 데이터가 든 같은 Postgres를 공유해 실데이터 상태에 따라 깨진다 — 2026-11-25 전체 실행 시 변경과 무관하게 기존 실패 3건(`test_markets_positioning_hitrate_router` 2건: 실데이터 행이 있어 "빈 결과" 기대가 깨짐, `test_basis_live_router` 1건: 이벤트 루프 혼용). 항상 빨간 테스트가 있으니 새 실패도 무시되기 쉽다.
4. **시간대에 따라 다른 동작을 그 시간대에 확인하지 않는다.** 검증은 작업하는 시각에만 이뤄진다. "실화면으로 검증하지 못했다/확인하지 못했다"가 PLAN에 반복 기록되지만 후속 확인이 없다(5.104, 5.105 등). 사용자가 마감 후 화면을 볼 때 처음 발견된다.
5. **위임 단위가 기능 단위라 교차 점검이 없다.** 서브에이전트는 자기 기능의 스펙만 보고 "완료"를 보고한다. 다른 카드·배치와의 시간 상호작용은 아무도 책임지지 않는다.

#### C. 재발방지 계획 (제안 — 사용자 승인 후 진행)

| # | 대책 | 막는 원인 | 크기 |
|---|---|---|---|
| C1 | **데이터 신선도 레지스트리** `backend/app/freshness.py` — 데이터셋별 (시간 기준: KRX/NXT/선물/T+1/US, 확정 시각, 기대 최신 날짜 함수)를 한 표로 선언. 프런트의 라이브/EOD 선택 함수도 이 표를 따르는 한 모듈(`liveFallback.js`)로 모은다. 새 데이터셋은 여기 등록하지 않으면 테스트가 실패 | 1, 5 | 중 |
| C2 (완료) | **신선도 감시 잡** — 평일 15:35/16:20/18:10/20:10/21:35/08:05에 레지스트리 기대값과 DB 실제 최신 날짜·수집 시각을 대조해 어긋나면 collect_log `stale` 기록 + 화면 배너(개발용). 사용자 대신 "그 시간대"에 자동 확인 | 4 | 중 |
| C3 | **타임라인 테스트** — 가짜 시계로 하루(08:00, 09:30, 15:35, 18:10, 20:03, 20:10, 23:00, 주말, 휴장일)를 돌며 불변식 검사: ① 표시 날짜 ≥ 기대 날짜 ② 시간이 흐를 때 표시값이 과거로 되돌아가지 않음 ③ 확정 시각 이후 수집분만 "확정" 라벨. 백엔드 pytest + 프런트 vitest 도입 | 1, 3 | 중 |
| C4 (완료) | **수집 시각 기록** — 스냅샷 테이블(value_rank, stock_ohlcv, group_snapshot 등)에 `collected_at` 컬럼. C2가 "확정 시각 전에 수집된 EOD"를 데이터로 잡아낸다 | 2 | 소 |
| C5 | **테스트 규칙** (CLAUDE.md에 추가): 버그 수정은 수정 전 코드에서 실패하는 재현 테스트를 먼저 쓰고 실패 출력을 보고에 첨부. 검증 대상(수집기·선택 함수) 자체를 mock 금지 — 외부 소스만 가짜로. 수집기는 실제 Postgres에 행을 심고 결과 행을 검증 | 3 | 소 |
| C5b | **테스트 격리** — 테스트 전용 DB(스키마 분리 또는 별도 DB)로 옮기고 기존 빨간 테스트 3건 정리. 전체 스위트가 "킬스위치 가드 거부 외 0 실패"인 상태를 기준선으로 | 3 | 중 |
| C6 | **위임 결과 검수 규칙**: 서브에이전트 완료 보고를 받으면 메인이 ① 실데이터(행 수·값) ② 재현 테스트 실패→통과 ③ 시간대 영향(C1 표에서 관련 데이터셋)을 직접 확인한 뒤에만 사용자에게 완료 보고 | 5 | 소 |
| C7 | "확인하지 못함" 항목은 C2 감시 항목 또는 날짜 지정 후속 작업으로 등록(PLAN 메모로 끝내지 않음) | 4 | 소 |

권장 순서: C5·C6(즉시, 규칙) → C4+C2(감시, 실제 재발을 사용자보다 먼저 발견) → C1+C3(구조 정리, 한 번에).

**C4·C2 구현 메모 (2026-11-25)**: C4 — alembic `a7c3e9d15b42`: `value_rank`·`stock_ohlcv`에 `collected_at timestamptz NULL server_default now()`(과거 행은 NULL=모름 유지, 기본값 없이 추가 후 default만 설정). upsert `set_`에 `collected_at=func.now()`(`value_rank._upsert_market_rows`, `services.upsert_stock_ohlcv_rows`). 다른 잡은 `collect_log.ran_at` 사용. C2 — `backend/app/freshness.py`: `DATASETS` 레지스트리(10개: 지수·수급·등락종목수·프로그램매매(macro_series prog_*, program_trade 아님)·업종테마·value_rank/stock_ohlcv(final 20:00)·매물대·flow_rank(21:35)·etf_stats(lag 1)), 순수 `expected_date`/`judge`, `check_freshness(session, now)`(as_of=now 날짜 상한으로 과거 시점 재현). 감시 잡 `_run_freshness_check_job`(평일 08:05/18:15/20:15/21:40, REGISTRY 미등록)이 collect_log `freshness_check`(ok/stale, rows=문제 수)에 기록. API `GET /api/health/freshness`, 대시보드 `FreshnessBanner`(문제 있을 때만 주황, 5분 폴링). 테스트 `tests/test_freshness.py`(타임라인·판정·11-24 20:15 value_rank early 실사고 재현·collected_at 갱신). 첫 실행에서 flow_rank가 실제로 stale(11-25분 stock_flow 256종목 < 80% 가드로 건너뜀)로 잡혔다. 한계: 휴장일 목록은 krx_calendar 의존, 미국장·뉴스·short_selling은 미등록.

**감시 첫 실행 결과(2026-11-25 22:41)**: `수급 상위 종목 stale(최신 11-24 < 기대 11-25)`를 실제로 잡았다. 원인은 이 작업 중 worker를 20:57 이후 여러 번 재시작해 20:00 `accumulation_screener`(전 종목 stock_flow 적재, 70~90분)가 기록 없이 중단됐고, 21:30 `flow_rank`가 "stock_flow 256종목 < 80%"로 건너뛴 것. run_job은 완료 시에만 collect_log를 남겨 중단된 잡은 흔적이 없다 — 감시가 하류 데이터로 잡아낸 첫 사례. 같은 날 수동 재실행으로 복구. CLAUDE.md "컨테이너·환경"에 재시작 금지 시간대 규칙 추가.
### Phase 5.121 — 매매 탭 UI 재구성: 모드 명확화·요약/펼치기·포지션 대시보드 (2026-11-26 사용자 요청)

**배경**: '자동매매' 탭에 수동 매수(65건)·자동 진입(56건)·후보·성과·일지가 섞여 있고, 모드(누가 이 포지션을 열었나)·진입 근거·청산까지 거리·대기 중 "왜 안 사나"가 화면에 없다. 2,800px 넘게 전부 펼쳐져 있다. 2026-11-26 사용자가 "자동 매수 안 하나?"를 직접 물어야 했다.

**원칙**: 포지션 슬롯은 하나, 모드는 토글이 아니라 상태에서 파생된다 — `정지`(킬스위치 OFF) / `자동 감시 중`(ON+idle) / `자동 진입 보유`(entry_source≠manual) / `수동 진입 보유`(entry_source=manual). 공통(대상·엔진 ON/OFF·포지션·손익·즉시매도·동기화·안전청산[장마감·외인반전]·기록)과 모드별(진입 계기·기본 청산 규칙 출처)을 분리한다. 킬스위치·`auto_trade_rules.py`·판정 로직은 바꾸지 않는다(조회용 노출만).

**구성**:
1. 탭 이름 `자동매매` → `매매`. 탭 안 자동 부분 명칭은 `자동 진입 엔진`.
2. ① 상태 바(항상): 모드 배지 + 종목·수량 + 엔진 ON/OFF 스위치 + `실주문` 배지(맨 위 긴 주황 배너 대체).
3. ② 보유 중 → 포지션 카드: 평가손익(핵심 숫자 하나), 가격 사다리(손절─진입─현재─트레일 전환/익절), 1분봉 미니차트(진입가·손절선), 보유 시간·장마감 강제청산까지 남은 시간, 진입 근거 한 줄, 청산 조건(기본 청산 + 공통 안전 청산, 접힘), [지금 매도]. 수동 포지션이면 조건 수정 가능.
   대기 중 → 진입 대기 카드: 왼쪽 엔진 감시 현황(골든크로스/거래량 급증 충족 여부, 차단 요인, 마지막 평가 시각), 오른쪽 수동 매수(펼치면 조건 편집기). 보유 중엔 수동 매수 영역 자체를 숨긴다.
4. ③ 오늘: 거래 수·실현손익·차단 수 한 줄 + 펼치면 오늘 일지.
5. ④ 기록·설정(접힘): 성과(자동/수동), 전체 일지(날짜·페이지), 엔진 규칙 상세, 후보 종목(현행 기능 그대로 — 매수 대상과 연결은 미정), 실계좌 동기화.
6. 대시보드 탭: 보유 중일 때만 한 줄 타일(`보유 중: 종목 손익 · 모드`) → 매매 탭 이동.

**백엔드(조회 전용)**: `/api/auto-trade/state`에 `mode`, `entry_reason`(최근 entry/manual_entry 로그의 시각·reason·signal_snapshot 파싱), `last_eval`(60초 루프 마지막 평가 결과를 프로세스 메모리에 보관: at, action, golden_recent, spike_recent, current_price, 차단 사유; 서버 재시작 직후·NXT 마감 시간대엔 null), `exit_levels`(현재 포지션 기준 손절가·트레일 전환가·익절가 등 발동가)를 추가.
**시간대 영향**: last_eval은 is_nxt_closed(20:00~08:00)엔 갱신 안 됨 → 화면에 "마지막 평가 HH:MM" 그대로, 장 전·장후엔 '엔진 평가 시간 아님' 표기. 09:00~09:10·15:20~15:30 진입 제한 시간은 차단 요인으로 표기.

**구현 노트 (2026-11-26)**: 백엔드는 조회 전용 추가만 했다 — `auto_trader.LAST_EVAL`/`build_last_eval`/`record_last_eval`(live_refresh가 run_auto_trade 결과를 넘김, enabled일 때만 갱신), run_auto_trade 결과에 `status`·`golden_recent`·`spike_recent`·`current_price` 추가(분기·판정 불변), `/state`에 `mode`·`entry_reason`·`exit_levels`(exit_rules.trigger_price·엔진 상수 재사용)·`last_eval`·`engine_rules.entry_block_windows`. 프런트는 `tradeView.js`(표시용 순수 함수), `components/TradePanels.jsx`(상태 바·포지션 카드·대기 카드·오늘), `HoldingTile.jsx`(대시보드 보유 타일), `devMock.js`(dev 서버 전용 `?mock=auto|manual|stopped` 화면 확인용). 탭 이름 `매매`(key는 auto-trade 유지). 오늘 실현손익은 오늘 로그의 진입·청산가 짝으로 계산(전일 진입분 청산은 제외 표기). 테스트 `backend/tests/test_auto_trade_state_view.py`(DB 미사용). 한계: last_eval은 프로세스 메모리라 재시작 직후 null, 보유 포지션 화면은 mock으로만 확인.

**후속 (2026-11-26 사용자 요청)**: 수동 매수 > 조합 프리셋 저장 이름 기본값 — 현재 조건이 가이드 추천 조합과 같으면 `조합 이름: 조건 요약`, 아니면 `조건 요약`을 placeholder로 보여주고, 이름을 비운 채 저장하면 그 이름으로 저장(60자 컷). 직접 입력한 이름이 우선. 프론트 반영은 장중에 먼저(backend 재시작 없음), 백엔드는 15:30 이후 반영(보유 포지션 손절 감시 중단 방지).

### Phase 5.122 — 자동매매 수량: 1주 고정 → 5만원 한도 내 최대 수량 (2026-11-26 사용자 명시 요청)

**요청**: "현재 1주로 되어 있는걸 5만원 한도내 총액 다 쓰는거로 수정"(분할 매도는 스캘핑과 맞지 않아 보류). 실거래 규칙 변경 — 사용자 명시 요청으로 진행.

**수량 산식**: `qty = floor(min(MAX_ORDER_NOTIONAL_KRW=50,000, AUTO_TRADE_TOTAL_BUDGET_KRW, 계좌 주문가능금액) / 지정가)`. 지정가는 기존대로 매도 1호가. qty<1이면 주문 없이 `budget_blocked` 로그. `AUTO_TRADE_TOTAL_BUDGET_KRW` 25,000 → 50,000. 계좌 주문가능금액은 kt00001(`qry_tp=3`, 읽기전용) `100stk_ord_alow_amt`를 쓰고, 조회 실패 시 보수적으로 진입 보류. 수동 매수도 같은 산식.
**실측(2026-11-26 11:5x)**: 예수금 23,908원, 주문가능 12,620원(미결제 반영)·D+2 23,683원 → 지금 계좌로는 약 2주가 상한. 5만원을 다 쓰려면 추가 입금 필요.

**1주 전제로 숨어 있던 위험(같이 고친다)**:
1. 부분 체결 — 매수 N주 중 일부만 체결되면 현재는 "미확인→취소→idle"이 돼 **실보유 주식이 손절 감시 밖**에 남는다. → 주문 후 실보유수량을 읽어 `0 < 실보유 < N`이면 잔량 취소 후 실보유수량으로 holding 전환.
2. 매도 부분 체결 — 현재는 entry_qty가 그대로 남아 다음 매도가 수량 초과로 계속 거부된다. → 실보유수량으로 entry_qty를 줄이고 holding 유지, 다음 폴링에서 잔량 매도.
3. 매도 notional 캡 — `place_sell_order`에도 5만원 캡이 있어 4주 보유 중 가격이 +17%면 청산 주문이 막힌다. → 매도 캡은 매수 캡의 2배(100,000원)로 완화(매도는 노출을 줄이는 방향). 매수 캡 5만원은 그대로.
4. 동기화(`/sync`) 기대수량 — `TARGET_QTY` 대신 `state.entry_qty`.
**화면**: '1주' 고정 표기를 실제 수량(보유 시 entry_qty, 대기 시 "최대 N주 · 5만원 한도")으로.
**검증**: 키움 클라이언트만 가짜로 두고(체결 수량 시나리오: 전량/부분/0) 상태·로그를 실제 값으로 확인하는 테스트. 수정 전 코드에서 부분 체결 테스트가 실패해야 한다. 반영은 15:30 이후(backend 재시작 = 손절 감시 일시 중단).

**구현 노트 (2026-11-26)**
- `quant/auto_trade_rules.py`: 순수 함수 `compute_order_qty`(수량 산식), `classify_buy_fill`/`classify_sell_fill`(full/partial/unconfirmed 분류) 추가. `TARGET_QTY`는 더 이상 진입 수량이 아니며 entry_qty 없음 폴백·import 호환용으로만 남김.
- `clients/kiwoom.py`: `get_orderable_cash()`(kt00001 `qry_tp=3`, `100stk_ord_alow_amt`, 읽기전용), `get_deposit_detail`에 `qry_tp` 추가, `SELL_MAX_ORDER_NOTIONAL_KRW=100,000`(매도 캡 2배, 매수 캡 불변).
- `collectors/auto_trader.py`: `AUTO_TRADE_TOTAL_BUDGET_KRW` 50,000. 매수(`_handle_idle`)·수동 매수(router)는 매도1호가→주문가능금액→수량 산출, 0주면 주문 없이 `budget_blocked`(error 로그). 정산 헬퍼 `_settle_buy_fill`/`_settle_sell_fill`: 부분 체결이면 잔량 취소 후 1회 재조회로 확정 → 매수는 실보유수량으로 holding(로그에 "부분 체결 N/M주"), 매도는 `entry_qty`=잔량·status 유지·`sell_unconfirmed` 이벤트(+action `sell_partial`)로 기록, 0주/조회불가는 기존 동작. 매도 수량은 `entry_qty`(`_execute_sell`·`watch_stop_loss` 두 곳).
- 로그 `signal_snapshot.qty`에 체결 수량 기록(entry/manual_entry/exit_*), 프런트 `summarizeToday`는 이 값으로 실현손익 계산(없으면 기존 가정). **한계**: 부분 매도(`sell_unconfirmed`)는 EXIT_TYPES가 아니라 오늘 실현손익 합계에 반영되지 않고, `/performance`는 수익률(%) 기반이라 수량 영향 없음.
- `/sync`: 보유 상태 기대수량 = `entry_qty`. 보유 중 불일치(실보유>0, ≠entry_qty)는 기존대로 409(사람 확인) 유지.
- `/state`: `target.qty`는 보유 시 entry_qty, 대기 시 None + `max_order_notional`·`total_budget` 노출.
- 테스트: `tests/test_auto_trade_qty_sizing.py`(신규, 45건). 킬스위치 가드 DB 테스트(collector/router)는 가드로 실행 불가라 가짜 키움에 `get_orderable_cash`를 추가하고 예산 초과 케이스 2건을 호가 기반으로 수정만 함(실행 미검증).
- 미확인: 라이트/다크×390/1280 스크린샷, 실계좌 kt00001 응답 재확인, 반영(재시작)은 15:30 이후.
**검수 보완 (2026-11-26, 메인 검수)**: "미체결로 보고 전량 취소" 경로(매수·매도 모두)에 조회~취소 사이 체결 경쟁이 남아 있었다 — 취소 후 실보유수량을 1회 재확인해 매수는 그 수량으로 holding, 매도는 잔량으로 반영(테스트 3건 추가, 수정 전 fedeb0f에서 3 failed → 수정 후 관련 304 passed). 대기 중 화면의 "최대 N주(예상)"는 계좌 주문가능금액을 반영하지 않은 추정치(15초 폴링마다 계좌 TR을 부르지 않기 위함) — 실제 수량은 주문 시점에 현금으로 다시 줄어든다. 가드된 기존 테스트(test_auto_trader_collector·test_auto_trade_router)는 킬스위치 ON 상태라 실행 불가(미검증).

### Phase 5.123 — 프로그램매매: NXT 마감 후 재수집 + 장중 잠정치 표시 (2026-11-26 사용자 지적)

**증상**: 대시보드 '외인 매도 일관성' 카드의 `비차익 프로그램 (11-25 확정)` — 장중인데 어제 날짜, 그리고 그 '확정' 값도 실제 확정이 아니었다.
**원인**: ka90010(mrkt_tp `P001_AL01`/`P101_AL02` = KRX+NXT 통합)을 18:00 배치에서 받는데 NXT는 20:00까지 거래 → 18:00 값은 잠정. 다음 날 배치가 과거 일자를 덮어써서 그때야 맞아진다(5.119 value_rank와 같은 부류). 실측: 11-25 코스피 비차익 DB −1,373,422 vs 원천 −1,291,563, 코스닥 −16,988 vs +3,341(부호 반대). 11-17~11-24는 일치. 2026-11-26 12:3x `program_flow` 11-25 수동 재실행으로 정정 완료.
**대책**:
1. `program_flow`를 `_POST_NXT_CLOSE_JOBS`(20:05 재수집)에 추가. freshness 레지스트리의 program_flow를 value_rank처럼 "20:00 이후 확정"으로.
2. `/api/markets/flow/consistency`의 `program`: DB 최신일 < 오늘이고 장중(NXT 08:00~20:00)이면 ka90010 오늘 행(장중 잠정)을 60초 캐시로 조회해 `{date: 오늘, provisional: true}`로 반환. 조회 실패 시 기존 DB 값(provisional 없음) 폴백. 20:05 재수집 이후엔 DB 오늘 값(확정).
3. 카드 문구: `비차익 프로그램 (MM-DD 장중 잠정)` / `(MM-DD 확정)`.
**시간대**: 장 전(08:00 이전)=전일 확정 / 08:00~20:00=오늘 잠정 / 18:00~20:05=DB에 18:00 잠정값 → 이 구간은 원천 조회가 우선(잠정 표기) / 20:05 이후=오늘 확정.

**구현 노트 (2026-11-26)**:
- `scheduler._POST_NXT_CLOSE_JOBS`에 `program_flow` 추가(value_rank 다음). `freshness` program_flow에 `final_after=FINAL_NXT`(20:00 이후 확정, collect_log.ran_at로 early 판정).
- `markets._consistency_program`: KRX 거래일(`is_krx_closed` 아님) 08:00 <= now < 20:05 KST에 `program_flow._fetch_page`(ka90010 읽기 전용) 첫 행이 오늘이면 `{date, non_arb, arb, provisional: True}`. 시장별 60초 모듈 캐시(`_program_live_cache`, 실패는 캐시하지 않음). 예외·오늘 행 없음·구간 밖은 `_program_from_db`(provisional False). 단위는 DB와 동일(백만원).
- 카드: `비차익 프로그램 (MM-DD 장중 잠정|확정)`. 테스트: `tests/test_flow_consistency_program_live.py`(가짜 키움+시계, 12:00/21:00/20:04·20:05/휴일/실패/캐시).
- 미확인: 실제 ka90010 장중 호출(오늘 행이 장중에 실제로 오는지)은 운영 서버 호출 없이 검증하지 못함 — 다음 장중에 카드 라벨로 확인 필요. 화면 스크린샷 미확인.

### Phase 5.124 — 투자자별 수급(현물) + 외인 매도 일관성 통합: 값은 한 곳, 해석은 접기 (2026-11-26 사용자 요청)

**문제**: '투자자별 수급 요약 (현물)' 외국인 +513억(코스피+코스닥 합계)과 바로 아래 '외인 매도 일관성' 코스피 +1,057억/코스닥 −544억(시장별)이 같은 원천(intraday_sample)을 다른 단위로 잘라 위아래로 보여줘 다른 값처럼 읽힘. 합계/시장별 표기 없음. 누적은 +인데 10:26 고점(+3,207억) 이후 2시간 넘게 매도 중인 흐름이 '혼조' 한 단어로만 보임.
**원칙**: 값(얼마)은 수급 타일 한 곳 / 해석(어떻게)은 그 아래 접는 영역. 기준 시각은 섹션 제목에 한 번.
**구성**:
1. 섹션 제목 `투자자별 수급 (현물)` + 장중 잠정 기준 시각 1회. 타일(개인·외국인·기관계): 값은 '합계' 명시 + 코스피/코스닥 한 줄씩. 외국인·기관계 타일에 판정 배지(혼조/일관 매도/일관 매수 — 일관 매도만 주황, 나머지 중립). 타일 클릭 모달은 그대로.
2. 기존 '외인 매도 일관성' 섹션 제거 → 섹션 안 접기 `외국인 장중 흐름 해석`(접힌 줄에 "코스피 혼조 · 코스닥 혼조", 일관 매도 시 주황). 펼치면 시장별: 판정(핵심), 고점 시각·값 → 현재, 고점 대비, 10분 단위 매도 비율, 과거 대비 백분위, 다음 거래일 통계, `참고: 비차익 프로그램 (MM-DD 장중 잠정|확정)`. 큰 누적값(+1,057억)은 해석 영역에서 제거(타일과 중복).
3. 백엔드(조회 필드 추가만): `flow_consistency.analyze_curve` 결과에 `peak`·`peak_time`·`trough`·`trough_time`(10분 격자 기준, 시각 HH:MM) 추가.

**구현 노트 (2026-11-26)**: 백엔드 `analyze_curve`에 `peak/peak_time/trough/trough_time` 추가(10분 격자 값, 시각=버킷 시작 HH:MM, 동률은 먼저 나온 버킷; 테스트 3개 추가 — 수정 전 코드에서 KeyError로 실패 확인). 프런트: `FlowConsistencyCard.jsx` 삭제 -> `InvestorFlowSection.jsx`(타일 + 접는 `외국인 장중 흐름 해석`, 접힘 상태 localStorage `stock.dashboard.flowInterpOpen`, 기본 접힘). 타일은 합계(기존 값) + 코스피/코스닥 줄, 외국인·기관계 판정 칩(장중 라이브일 때만; 두 시장 판정이 같으면 "코스피·코스닥 X"로 합침, 일관 매도만 badge-warn). 장중 잠정 시각은 flow/live `cached_at`(KST). 확정/마감 후 타일은 기존처럼 "합계 · 확정 · 날짜". `MetricTile`에 `extra` 슬롯 추가. 미검증: 일관 매도(주황) 상태의 실화면(당일 데이터가 혼조/일관 매수뿐), 마감 후·EOD 폴백 화면. 알려진 한계: 타일(flow/live, 1분 TTL)과 해석(intraday_sample)의 시장별 값이 수 억 어긋날 수 있음(표본 시각 차).

### Phase 5.125 — 매매 탭 포지션 차트를 캔들로 통일 (2026-11-26 사용자 지적)

**문제**: 매매 탭 포지션 카드의 미니차트만 SVG 종가 선 차트라 다른 화면(종목 상세·지수 모달의 `CandleChart` 캔들+거래량)과 일관성이 없었다.
**변경**: 미니차트를 `CandleChart`(분봉 모드, `/api/stocks/{code}/intraday?interval=1`, 60초 갱신)로 교체. `CandleChart`에 `markLines` prop 추가 — `[{price, label, tone}]`, 진입가=중립(--text-secondary) 실선, 손절가=경고(--warn-text) 점선, 가격 방향색 미사용. 손절선이 당일 범위 밖이어도 보이도록 `autoscaleInfoProvider`로 세로축을 기준선까지 넓힌다. 기존 SVG 전용 CSS 제거.
**검증(2026-11-26 13:34, 실제 수동 보유 포지션)**: 라이트/다크 × 390/1280 오류·가로 밀림 없음, 진입 11,010 기준선 표시. 손절선·진입 근거는 백엔드(5.121 exit_levels/entry_reason) 반영 후 표시 — 15:37 반영 대상.
**후속(같은 날 사용자 요청)**: 포지션 카드의 가로형 가격 사다리(PriceLadder) 제거 — 같은 정보를 캔들 기준선으로 일원화. 기준선은 `exit_levels`에 있는 발동가만 그린다(목표가·익절 조건이 없으면 목표선 없음): 진입=중립 실선, 손절·트레일 청산=경고 점선, 익절·목표가·트레일 전환=목표(--series-value) 점선. "손절까지 −x% / 익절까지 +x%" 한 줄은 유지. 검증: dev `?mock=auto|manual` 라이트/다크 × 390/1280 기준선 3종 표시·오류 없음, 실제 보유(13:4x)는 백엔드 미반영이라 진입선만.
**후속(2026-11-26 13:5x)**: 수동 보유인데 '진입 근거: 기록 없음'으로 표시 — 백엔드 `entry_reason` 미반영(또는 진입 로그 조회 실패) 시 빈 값. → 수동 매수는 상태(entry_source·entry_at·manual_exit_rules.summary)만으로 `HH:MM 수동 매수 · 청산 조건: …`을 만들고, 자동은 로그가 없으면 `HH:MM 자동 진입 (신호 상세 기록 없음)`. 실제 수동 보유(13:03 진입)에서 `13:03 수동 매수 · 청산 조건: 진입가 +1% 도달 후 고점 대비 -0.5% / 손절 -1% / 익절 +3%` 확인(13:54 외인 수급 반전 조기청산 직전).

### Phase 5.126 — 코스피–나스닥 선물 동조도 카드 개편: "코스피 등락 분해" (2026-11-26 사용자 요청)

**문제**: 의미·활용처를 알기 어렵고 설명이 헷갈림 — 숫자 9개(상관·백분위·베타·R²·등락 4·밤사이 2)가 같은 무게로 나열, 핵심(선물 몫 vs 한국 몫)이 아래에 묻힘, '나스닥'과 '나스닥 선물' 표기 혼용. 데이터는 원래부터 `NQ=F`(CME E-mini 나스닥100 선물 최근월 연속물, yfinance 5분봉, 약 10분 지연)이며 변경 없음.
**변경(프론트만)**: 제목 `코스피 등락 분해 (나스닥100 선물 기준)`. 핵심 = 오늘 코스피 시가 대비 등락 + 두 몫 막대(`나스닥100 선물 영향` / `한국 요인`, 중립색 막대·▲▼만 방향색) + 한 문장("선물 움직임만 보면 X였을 텐데, 한국 요인이 Y%p 만큼 끌어내렸/끌어올렸습니다"). 동조 라벨은 "과거 N거래일 대비 하위/상위 k%"로, '동조 약함'이면 "분해는 참고 정도" 안내. 상관·베타·R²·선물 같은 구간 등락·밤사이 갭은 '자세히'로 접기. 설명은 무엇을 보나/어떻게 읽나/주의(선행 아님, 10분 지연, 동조 약한 날 부정확, 계산식) 3단.
**검증(2026-11-26 14:0x 장중)**: 코스피 +0.57% = 선물 영향 +1.80% + 한국 요인 −1.23%, 동조 약함(하위 22%). 라이트/다크 × 390/1280 오류·가로 밀림 없음, 막대 열 정렬 확인.

### Phase 5.127 — 투자자별 수급: 현물·선물 함께 읽기 + 읽는 법 (2026-11-26 사용자 요청)

**배경**: 현물만 보면 오해 — 11-26 14:33 외국인 코스피 현물 +42억(관망처럼 보임)인데 코스피200 선물 +2,514억, 기관 현물 +8,406억(금융투자 +5,068억)인데 선물 −2,727억(헤지 성격). 선물 수급은 아래 '외인 양손 · 현선물'에 따로 있어 두 곳을 오가야 했다.
**변경(프론트만)**: 외국인·기관계 타일에 `선물`(코스피200 선물 순매수) 한 줄, 기관계에 `금융투자` 한 줄. 관계 배지 — 코스피 현물 vs 코스피200 선물(현물 합계 아님): 같은 방향 / 반대 · 헤지/차익 가능성 / 선물 위주 / 현물 위주(한쪽이 다른 쪽의 `ONE_SIDED_RATIO`=0.2 미만, 첫 배정값·미검증). 선물 값은 현물과 **같은 날짜일 때만** 붙인다(장중=futures-flow/live, 마감 후=라이브 date 일치 시, 그 외=EOD futures flows 같은 날짜 행). 섹션 제목 옆 `읽는 법`(접기, localStorage 기억): 관계 4종 해석 + 점검 순서(외국인 현선물 관계 → 금융투자 비중 → 흐름 해석 → 베이시스 → 코스피 등락 분해 한국 요인).
**검증(14:46 장중 실데이터)**: 외국인 코스피 −132억/선물 +2,969억 → '선물 위주', 기관 코스피 +8,855억/선물 −3,091억 → '반대 · 헤지/차익 가능성', 금융투자 +6,570억. 후속: 금융투자 줄이 코스닥 하위처럼 보인다는 지적 → "그중 금융투자"(모바일은 "금융투자")로 바꾸고 코스피·코스닥 아래 구분선으로 분리해 기관계 합계(코스피+코스닥)의 일부임을 표시, 선물 줄도 구분선으로 분리. 라이트/다크 × 390/1280 오류·가로 밀림 없음(390에서 라벨 축약 '선물'·'금융투자', 의미는 툴팁·읽는 법). 프론트 테스트 도구가 없어 판정 함수는 화면 실데이터로만 확인.

### Phase 5.128 — 대시보드 정리: 유입 우세·프리마켓·변동성 레짐을 '시장' 탭으로 (2026-11-26 사용자 요청)

**요청**: 프리마켓 예상 시작점·오늘 변동성 레짐("딱히 중요한 정보가 아닌 것 같아 대시보드엔 없어도 됨"), 이어서 지금 유입 우세도 시장 탭으로.
**변경(프론트만)**: 새 `components/MarketOverviewCards.jsx`(세 카드 + 자체 60초 폴링)를 시장 탭 최상단(코스피/코스닥/선물 탭 위 — 세 카드 모두 시장 공통)에 배치. 인라인이던 유입 우세 블록은 `components/dashboard/RegimeCard.jsx`로 분리하고 '코스닥만 보기'(대시보드 종목 랭킹 필터)를 '코스닥 보기'(시장 탭 코스닥 전환)로 바꿨다. 대시보드에서 세 카드 렌더·vol-regime/premarket 조회 제거. regime 조회는 대시보드 수급 집중도 기준치(activity_baseline)에 계속 쓰여 남김.
**검증(15:4x)**: 대시보드 섹션 순서 지수→투자자별 수급(현물)→코스피 등락 분해…, 시장 탭 지금 유입 우세→프리마켓→변동성 레짐→(탭). 라이트/다크 × 390/1280 오류·가로 밀림 없음. 참고: Docker 바인드 마운트에서 vite가 cp로 바뀐 파일을 감지 못해 옛 변환본을 내준 일이 있어 stock-frontend-1 재시작으로 해결(거래 무관).

### Phase 5.129 — 이상 거래 카드도 '시장' 탭으로 (2026-11-27 사용자 요청)

**변경(프론트만)**: 대시보드 맨 아래의 이상 거래 카드(§5.117 `FlowAnomalyCard`)를 `MarketOverviewCards`로 옮겨 변동성 레짐 아래에 둔다(같은 60초 폴링). 종목 행 클릭 → 시장 탭 종목 상세 모달(`onStockClick`). 대시보드에서 flow-anomaly 조회·렌더 제거.
**검증**: 시장 탭에 '이상 거래' 1개·대시보드 0개, 행 클릭 시 종목 상세 모달 열림. 라이트/다크 × 390/1280 스크린샷 이상 없음. vite build 통과.

### Phase 5.130 — 시장 탭 상단 카드 묶음 간격을 디자인 토큰으로 통일 (2026-11-27 사용자 요청)

**문제**: 이상 거래 카드(5.129) 아래에 코스피/코스닥/선물 탭이 0px로 붙어 있었고, 묶음 안 제목 간격도 구형 20/10px(지금 유입 우세)과 토큰 24/12px이 섞여 있었다.
**변경(프론트 CSS만, `.market-overview` 범위)**: 제목 위 24/아래 12(`--sp-5`/`--sp-3`), 묶음 끝 24 → 아래 탭과 24px. 지금 유입 우세 제목을 `.mt-title`로, `.regime-card`는 이 범위에서 `--r-card`·아래 여백 0. 다른 화면의 구형 `.section-title`·`.tabs`(6px/10px)는 그대로.
**검증**: 라이트/다크 × 390/1280에서 실측 간격 제목→카드 12, 카드→다음 제목 24, 마지막 카드→탭 24(이전 0).

### Phase 5.131 — 시장 탭 순위 표를 맨 아래 '종목 순위' 탭 섹션으로 + 상위 10개·더 보기 (2026-11-27 사용자 요청)

**변경(프론트만)**: 거래대금 상위·수급 상위·ETF 경유 수급 상위를 시장 탭 맨 아래(시장 자금·대차 다음) '종목 순위' 한 섹션으로 모으고, 세로로 잇지 않고 `.tab` 탭으로 하나씩 본다. 세 표 모두 상위 10개만 먼저 보이고 나머지는 표 하단 `.btn-ghost` "N개 더 보기/접기"(`components/ShowMore.jsx` 공용 훅). 필터(시장·투자자/방향·유입/유출)를 바꾸면 다시 접힌다. 데이터 조회·폴링은 그대로.
**검증(11-27 장 마감 후 데이터)**: 거래대금 10→200행, 수급 10→40행, ETF 경유 10→30행 펼침·접기 확인. 섹션 순서 …업종·테마 강약 > 시장 자금·대차 > 종목 순위. 라이트/다크 × 390/1280 스크린샷 이상 없음, vite build 통과.

### Phase 5.132 — 시장 탭: TanStack Query 캐시(stale-while-revalidate) + 카드 스켈레톤으로 레이아웃 이동 제거 (2026-11-27 사용자 요청)

**문제(실측 11-27, 390px)**: 페이지 탭 전환 시 페이지가 언마운트돼 매번 API 전부 재호출(시장 28건·대시보드 70건), 첫 화면은 빈 상태에서 시작. 로딩 중 자리를 차지하지 않는 카드(지금 유입 우세: 데이터 전 0px → 도착 후 아래 전체 ~520px 밀림)와 "불러오는 중…" 한 줄 때문에 CLS 시장 탭 0.47~0.69(나쁨 >0.25), 대시보드 첫 로드 0.13.
**방향**: `@tanstack/react-query` 도입 — 전역 QueryClient(staleTime 60s, gcTime 30분, 창 포커스 재조회 끔). 재방문 시 캐시 즉시 표시 + 신선도 지나면 뒤에서 재조회, 기존 setInterval 주기는 refetchInterval로 동일 유지, 갱신 실패 시 직전 값 유지(에러는 데이터가 없을 때만). 카드별 스켈레톤(`.mt-skel` 공용 컴포넌트)이 로딩 중에도 실제 카드와 비슷한 높이를 차지. 1단계 시장 탭(MarketPage·MarketOverviewCards·useValueRankAuto), 2단계 대시보드는 후속.
**목표**: 시장 탭 전환 CLS < 0.1(390/1280), 60초 안 재방문 시 마운트 직후 API 0건, 동작·폴링 주기·정적 배포(STATIC_DATA) 불변.
**구현(1단계 완료)**: `src/queries.js`(쿼리 키 팩토리 + 시장 탭 훅 14종, api.js 함수 그대로 호출), `main.jsx` QueryClientProvider, `components/Skeleton.jsx`(`SkeletonBlock`/`SkeletonRows`, `.sk-*` 높이는 390/1280 실측값으로 640px 경계 분기). MarketPage·MarketOverviewCards·useValueRankAuto(반환 형태 동일, ValueRankFullModal 공용) 이전. 폴링 주기 동일(개요 카드 60초, 거래대금 7분), 나머지는 마운트 1회 조회 → staleTime 60초 지나면 재방문 시 백그라운드 재조회. 등락 종목수 live→일별 폴백 로직 원본과 동일.
**검증(11-27 장 마감 후, 메인 직접)**: 시장 탭 전환 CLS 0.47~0.69 → 0.000(390·1280, 첫 방문·재방문, /api/ 응답 1.2~3초 지연 시에도 0.000). 첫 방문 API 28 → 14(StrictMode 이중 호출 중복 제거), 60초 안 재방문 0건. 390px 기능: 코스닥 탭 분봉, 순위 탭 3종·시장 필터, 행 클릭 모달 정상. vite build 통과.
**남은 것**: ① 대시보드(2단계) — 첫 로드 CLS 0.12~0.15(`mt-row`·`ifs-interp`), API 70건/전환. ② ETF 경유 수급 탭 스켈레톤(404px)이 390px 실제 높이보다 낮아 그 탭을 처음 열 때 한 번 밀림(탭 클릭 직후라 체감 작음). ③ 프리마켓 카드가 장중 '숨김' 구간이면 스켈레톤→빈칸으로 한 번 줄어듦(장중 미검증, 다음 거래일 09:00~15:30 확인). ④ 기존 버그(변경 전 코드에서도 재현): 종목 상세 모달 열고 닫은 뒤 페이지 탭 전환 시 lightweight-charts `Object is disposed` 콘솔 오류(TimeAxisWidget paint) — 화면 영향은 없으나 차트 정리 순서 점검 필요.
**2단계(대시보드) 완료**: DashboardPage의 조회 useEffect ~20개 + HoldingTile·FreshnessBanner를 `queries.js` 훅으로 이전(시장 탭과 같은 엔드포인트는 키 공유 — regime·breadth·market series·flow rank 등). 주기 동일(라이브 60초, 거래대금 라이브 7분, 보유 타일 30초·staleTime 15초, freshness 5분). 갱신 실패 시 null로 리셋하던 쿼리는 `resetOnError`로 기존 동작 유지. 모달 내부 조회·종목 검색·POST(매매)는 미이전. 스켈레톤: 지수/수급 타일 행·외국인 장중 흐름 해석·트리맵·상위 종목 히트맵·업종 자금 흐름·KPI 그리드·랭킹 요약 카드, 장 상태 배너는 응답 전 숨김 자리. 보유 타일은 직전 방문 보유 여부를 localStorage에 기억해 자리를 잡는다. 1단계 잔여 ETF 경유 수급 스켈레톤은 `variant="flowpath"`로 실측 높이. `main.jsx` `refetchOnWindowFocus: true`(백그라운드 탭에선 refetchInterval이 멈추므로 돌아왔을 때 60초 지난 쿼리만 즉시 재조회 — 가짜 시계로 60초 안 0건/숨김 중 0건/120초 후 복귀 35건 확인).
**검증(메인 직접, 11-27 마감 후)**: 대시보드 첫 로드 API 70 → 35, 60초 안 재방문 0건, 시장↔대시보드 전환 CLS 0.000(390·1280). 첫 로드 CLS 새로고침 0.003~0.008 / 저장소 빈 첫 방문 390 0.20·1280 0.04(보유 타일 자리 미확정 1회). vite build 통과.
**후속(다음 거래일 09:00~15:30 확인)**: 장중 실데이터로 코스피 등락 분해 카드(로딩 53px vs 장중 실제 높이)·라이브 타일·Top5 카드 높이 재측정. lightweight-charts `Object is disposed`(기존 버그) 별도 점검.

### Phase 5.133 — CandleChart 언마운트 시 'Object is disposed' 콘솔 오류 수정 (2026-11-27 사용자 요청)

**원인(호출 스택 실측)**: 종목 상세 모달을 닫으면 CandleChart가 언마운트되는데, React는 effect 정리를 선언 순서대로 실행해 차트 생성 effect의 `chart.remove()`가 먼저 돈다. 이어서 지지/저항선(levels)·선물 순매매 레벨(flowLevels)·보유 기준선(markLines) effect 정리가 이미 제거된 차트에 `removePriceLine`을 호출 → ChartModel invalidate → requestAnimationFrame 예약 → 다음 프레임 TimeAxisWidget paint가 dispose된 캔버스 바인딩을 읽어 throw. 라이브러리 5.3.0도 destroy 코드 동일이라 업그레이드로는 해결 안 됨.
**수정**: 세 정리 함수에서 `candleSeriesRef.current !== candleSeries`(생성 effect 정리가 ref를 null로 만듦)면 건너뛴다. 마운트 중 levels 변경 시에는 ref가 같아 기존처럼 선을 지운다.
**검증**: 재현(시장 탭 → 순위 행 클릭 → 모달 Esc 닫기) 수정 전 3/3 실패 → 수정 후 3/3 오류 없음. 390px 전체 흐름·매매 탭 왕복 오류 0. 재현 스크립트: 세션 스크래치(`disp2.mjs`) — 프론트 테스트 러너 부재로 저장소 미포함.

### Phase 5.134 — 동시호가 구간 매도 미체결 반복 수정: 강제청산 판단 15:10으로 + 동시호가 중 주문 유지 (2026-11-27 사용자 요청·승인, 실거래 규칙 변경)

**실측(auto_trade_log 08-21~11-27)**: `sell_unconfirmed` 206건(실제 청산 ~126건보다 많음) 중 158건이 15:20~15:30(장 마감 동시호가, 18일), 43건이 09:00 이전(장 시작 동시호가, 손절 감시), 정규장 5건. 전부 "체결 미확인"(부분 체결 0). 동시호가는 15:30/09:00에 단일가로 한 번에 체결되는데, 엔진은 주문 후 수 초 안에 실보유 0을 못 보면 취소하고 1분마다 재주문·재취소 → 마지막 취소가 15:29라 체결 시점에 주문이 없음. 결과: §5.55-2 EOD 강제청산이 체결 확인 도입(8/19) 이후 사실상 한 번도 체결되지 않았고(18일 전부 다음 날로 이월 후 손절·수급반전 등으로 청산), 11-27도 0167A0 2주(진입 11,435원)가 주말 보유로 넘어감.
**변경(사용자 승인 C안)**:
- A. 규칙: `EOD_FORCED_EXIT_START` 15:20 → 15:10(판정 구간 15:10~15:30), `ENTRY_BLOCK_CLOSE_START` 15:20 → 15:10(진입 직후 강제청산 방지). 판정 조건(리스크 경보·평가손익·trailing·코스닥 외인 연속성)은 그대로.
- B. 실행: KRX 동시호가 구간(08:30~09:00, 15:20~15:30)에서 매도 주문은 즉시 체결 확인·취소를 하지 않고 **주문을 유지**한다. 주문가는 매수1호가 대비 약 −2%(호가 단위 맞춤) — 단일가 체결이라 실제 체결가는 단일가. 대기 주문(주문번호·수량·사유·이벤트 종류·시각)을 `AutoTradeState`에 저장(마이그레이션)해 대기 중엔 60초·30초 잡 모두 재주문하지 않고, 동시호가가 끝난 뒤(15:30/09:00 이후) 첫 폴링에서 실보유로 정산(전량→원래 청산 이벤트로 기록·idle / 일부→잔량 갱신·잔여 취소 / 미체결→`sell_unconfirmed` 기록·포지션 유지).
**구현**: `auto_trade_rules.py` — `EOD_FORCED_EXIT_START`·`ENTRY_BLOCK_CLOSE_START` 15:10, `is_auction_window`(08:30≤t<09:00, 15:20≤t<15:30), `is_auction_settle_wait`(체결 후 1분 유예: <09:01, <15:31), `krx_tick_size`(ETF 5원), `auction_sell_price`(매수1호가×0.98 호가 내림). `auto_trader.py` — 동시호가 중 모든 매도 경로(손절·트레일·EOD·수급반전·수동규칙·수동 매도 라우터·30초 손절 감시)가 `_place_auction_sell`로 주문 유지 + `sell_pending_auction` 기록, 대기 중엔 60초·30초 잡 재주문 없음, 유예 후 `_settle_pending_sell`(락 안)로 실보유 정산(0주=원래 이벤트·idle / 일부=잔량·잔여 취소 / 그대로=취소·sell_unconfirmed / 조회 불가=대기 유지). 동시호가 중 호가가 비면 판정 현재가 기준. 정산은 킬스위치 OFF여도 수행(이미 낸 주문 정리만). 마이그레이션 `b5e1c7a93d20`(pending_sell_* 6컬럼, 실DB 적용 — 상태 행 전후 동일: holding/0167A0/11435/2주/enabled). `/api/auto-trade/state`에 `pending_sell`, 매매 탭 라벨·설명 문구 15:10 반영(`exit_rules.py` 미리보기 포함).
**검증**: 재현 테스트(스크래치 DB, 실DB 킬스위치 ON이라 그대로 둠) 수정 전 11건 실패 → 수정 후 통과. 메인 검토 중 발견: 15:30:00 직후 첫 폴링에서 바로 정산하면 단일가 체결이 잔고에 반영되기 전이라 '미체결' 오판 가능 → 1분 유예 추가, 재현 테스트 2건(15:30:10·09:00:30에 대기 유지) 수정 전 실패 확인 후 통과. auto_trade/exit_rules 관련 401 통과·1 실패(`test_get_state_default_is_disabled_idle` — target의 qty/total_budget 기대값이 예전 것, 이번 변경 전부터 실패, 별도). 백엔드 핫리로드(라이브 잡은 backend에서만 실행), worker 재시작 없음.
**후속(2026-11-30 월 확인)**: ① 08:30~09:00·15:10~15:31 실제 키움 동작 — ka10004 동시호가 중 매수1호가 값, 동시호가 주문 유지·단일가 체결, kt00018 반영 지연(1분 유예 충분한지) — auto_trade_log의 `sell_pending_auction`→정산 이벤트 쌍으로 확인. ② 현재 0167A0 2주 주말 보유(11-27 강제청산 미체결분) — 월요일 장중 손절·청산 감시 정상 작동 확인. ③ 11-19 15:20:11 `exit_eod_forced` 1건이 동시호가 중 성공으로 기록된 이유 미확인.

### Phase 5.135 — 동시호가 이상징후 모니터링 (2026-11-30 사용자 요청, 표시·증거 수집 전용)

**배경**: 2026-11-30 MSCI 정기변경 종가에 코스피 종가 동시호가가 15:20 대비 +1.28%(단일가 거래량 49,998 = 14:00~15:19 분당 평균의 약 109배, 데이터셋 최대 |변동|; 직전 최대 06-23 −0.77%)로 튀었다. 이런 동시호가 이상이 얼마나 잦고 이후 흐름이 어땠는지 근거를 쌓기 위한 모니터. 매매 입력 아님·신규 수집기 없음(기존 `index_intraday_bar`·`market_flow`·`index_ohlcv` 읽기).
**지표**(`quant/auction_anomaly.py`, 순수 함수): 종가 변동 `c1530/c1520−1`, 종가 거래량 배수 `v1530 ÷ 1400~1519 분봉 평균`, 시가 갭 `0900 시가 ÷ 직전 거래일 1530 종가−1`(없으면 일봉 종가). 이상 판정 = 직전 60거래일(당일 제외) |값|의 95퍼센타일 이상, 이력 20일 미만이면 판정 안 함(null). 지표별 개별 판정·"상위 N%". 맥락: 외국인 현물(코스피·코스닥)·k200 선물 순매수(백만원, 표시 때 억/조) + 태그(옵션만기=둘째 목요일, 월말, MSCI 정기변경(추정)=2·5·8·11월 마지막 거래일 — 추정 표기). 이상일의 후속: 익일 시가 갭·익일 종가·3거래일 뒤 종가(해당일 종가 대비, 없으면 null).
**API**: `GET /api/markets/auction-anomaly?days=60`(`routers/auction_anomaly.py`, 60초 캐시) → `{asof_date, latest, flagged[≤20, 최신순], today_open, thresholds}`. 시간: 오늘 종가 동시호가는 now_kst ≥ 15:41(15:40 분봉 확정 실행 이후)에만 사용, 그 전 `latest`는 직전 확정일, 오늘 시가 갭은 09:01 이후 `today_open`으로 별도 제공. 신선도 레지스트리에 `index_intraday_bar`(ready_after 15:41) 등록.
**UI**: 시장 탭 `AuctionAnomalyCard`(이상 거래 카드 뒤) — 지수별 3지표 + 주황 "이상" 배지·상위 %, 외국인 현물/선물 한 줄, 태그, "최근 이상 동시호가" 5건(더 보기)·후속 수익률. 로딩 스켈레톤으로 높이 확보.
**검증**: 순수 함수 12건 + 라우터 5건(임시 DB `stock_scratch_auction`, 시계만 가짜: 15:30=오늘 미사용 / 15:45=사용 / 09:01 전 / 토요일 / 빈 데이터) 통과, 15:41 경계를 0:00으로 바꾸면 15:30 테스트 실패 확인. 실데이터 11-30: 코스피 종가 +1.28%(상위 1%)·거래량 108.6배(상위 1%)·시가 갭 +1.98%(평소 범위), 코스닥 +0.21%(상위 2%, 이상)·11.0배.
**결정**: 종목별 동시호가 스크린은 이 모니터에서 같은 이상이 자주 나타남이 확인될 때까지 보류. 한계: 이상 기준이 지표 3x지수 2라 평소에도 60일 중 약 14일이 걸린다(전체의 약 1/4) — 과표시라 메인 검토에서 목록(`flagged_any`) 기준을 종가 변동·거래량 배수로 좁혔다(`LIST_METRICS`, 시가 갭은 뉴스성 갭이 많아 카드 표시만 유지; 재현 테스트 `test_open_gap_only_day_not_in_flagged_list` 수정 전 실패→수정 후 통과). 옵션만기는 공휴일 이동을 반영하지 않은 둘째 목요일 근사.
**후속(2026-12-31 이후)**: 이상일 후속 수익률(익일 시가·종가·3일) 누적을 검토해 종목별 스크린 도입 여부와 표시 기준 조정을 판단한다.

### Phase 5.136 — 자동매매 신규 진입을 정규장 09:10~15:10으로 제한 (2026-11-30 사용자 승인)
**배경**: 11-30 오전 09:01 외인 수급 반전 청산으로 idle이 되자, 15:31~19:55 약 5분마다 0167A0 매수 주문이 나가 키움이 "장종료"로 47건 거절했다(체결 없음). 진입 시간 가드가 09:00~09:10·15:10~15:30 두 구간만 막고 있었고, 그동안은 강제청산 미체결로 늘 보유 중이라 드러나지 않았다. 그대로면 08:30~09:00 시초 동시호가에서 매수가 접수·시가 체결될 위험이 있었다.
**변경**: `is_entry_blocked_by_time` = 09:10 초과 ~ 15:10 미만이 아니면 True(장 시작 전·동시호가·장 마감 후 모두 신규 진입 금지). 손절/청산 경로는 이 함수를 거치지 않으므로 영향 없음. 표시용 `entry_block_windows`는 [00:00~09:10], [15:10~23:59], 매매 탭 문구 갱신.
**검증**: 재현 테스트(순수 함수 08:30·08:59·15:31·20:00 등 + 수집기 가짜 시계 08:45·15:35·19:55에서 주문 시도 없음) 수정 전 4건 실패 → 수정 후 통과. 임시 DB `stock_t5136`(삭제함)에서 자동매매 관련 414건 통과, 실패 2건(`test_get_state_default_is_disabled_idle`, `test_basis_live_router::..._market_closed_no_cache_...`)은 변경 전에도 실패하던 기존 건. 실DB 상태(enabled=true, idle) 그대로, backend 핫리로드로 반영.
**후속**: 2026-12-01 장 시작 전·동시호가(08:00~09:10)와 15:31 이후 auto_trade_log에 매수 시도(error/buy_*)가 없고 entry_blocked_time만 남는지 확인.

### Phase 5.137 — 외국인 지금 흐름 카드 (2026-12-01 사용자 요청, 표시 전용)
**배경**: 외국인 누적 순매수 선 차트로는 "지금 사는지 파는지, 얼마나 가파른지"를 읽기 어렵다는 요청. 누적선 대신 최근 기울기를 숫자와 5분 증감 막대로 보여 준다. 매매 입력 아님·신규 수집 없음(기존 `intraday_sample`의 `flow_kospi_외국인`·`flow_kosdaq_외국인`·`futures_외국인` 읽기).
**지표**(`quant/foreign_momentum.py`, 순수 함수): `since_open`=마지막−첫 표본(09:00 시가 동시호가 제외), `delta_10m`/`delta_30m`=마지막−(마지막 시각−N분) 이전 최근 표본(그런 표본이 없으면 None, 대신 `delta_since_first` 제공), 5분 버킷(09:00 정렬, (시작,끝] 구간, 첫 버킷 시작값은 첫 표본, 마지막은 `partial`), `per_min`=30분÷30. 상태 = 30분 증감 ≥ +100억 매수 중 / ≤ −100억 매도 중 / 그 외 관망 / None이면 데이터 부족. `NEUTRAL_BAND_MILLION=10000`은 첫 값(미검증).
**API**: `GET /api/markets/foreign-momentum`(`routers/foreign_momentum.py`, 30초 캐시) → `{date,is_today,as_of,series:{kospi,kosdaq,futures},thresholds}`. 09:00 KST 이전 표본은 세 시리즈 모두 무시(선물 포함), 현재 시각 이후 표본은 없는 것으로 봄. 오늘 표본이 없으면(09:00 전·휴장·주말) 표본 있는 가장 최근 날짜, `is_today=false`. 표본 없는 시리즈는 null.
**UI**: 시장 탭 `ForeignMomentumCard`(RegimeCard 바로 뒤) — 시리즈별 상태 칩, 최근 10분/30분(없으면 장 시작 후) 금액, 5분 막대(매수=--up 위, 매도=--down 아래, 진행 중 막대 옅게), 누적·시가 동시호가 포함 시작값, 각주. 주황 미사용. 로딩 스켈레톤.
**검증**: 순수 함수 7건 + 라우터 4건(임시 DB `stock_scratch_fmom`, 시계만 가짜: 08:30=전일 / 09:21=오늘 장중 / 16:00=오늘 전체 / 토요일=금요일) 통과. 실데이터 12-01 09:37 기준 3시리즈 모두 "매수 중".
**후속**: 2026-12-22경 관망 기준 ±100억의 적정성(장중 분포 대비 너무 민감/둔감한지) 검토.

### Phase 5.138 — 자동매매 매수 한도 5만원 → 100만원 (2026-12-01 사용자 요청, 실거래 규칙 변경)
**요청**: "투자금 100만원으로 늘렸어" / "한도내에서 다 매수 해". 계좌 예수금 1,001,658원, 주문가능금액(kt00001 `100stk_ord_alow_amt`) 985,983원 확인(조회 전용).
**변경**: `clients/kiwoom.py` `MAX_ORDER_NOTIONAL_KRW` 50,000 → 1,000,000(매도 캡 `SELL_MAX_ORDER_NOTIONAL_KRW`는 2배 규칙 그대로 2,000,000), `collectors/auto_trader.py` `AUTO_TRADE_TOTAL_BUDGET_KRW` 50,000 → 1,000,000. 수량 산식(`compute_order_qty` = floor(min(주문캡, 누적예산, 주문가능금액)/지정가))·진입/청산 규칙은 그대로 — 실제 수량은 주문가능금액이 상한(예: 13,290원이면 74주 ≈ 98.3만원). 자동·수동 매수 모두 적용. 즉시 매수는 하지 않았다(다음 진입 신호부터 적용).
**테스트**: `test_auto_trade_qty_sizing.py` — 수량·캡 로직 테스트는 한도를 5만원으로 고정(monkeypatch)해 산식만 검증, 실제 설정값은 `test_real_caps_are_1m`로 확인. 임시 DB `stock_t5138`(삭제함)에서 자동매매 관련 259건 통과, 실패 1건 `test_get_state_default_is_disabled_idle`은 변경 전에도 실패(기존).
**위험**: 손절 −1.5% 1회 ≈ 1.5만원(기존 약 750원). 진입 신호는 63일 재계산상 누적 −10.8%(비용 0.1% 포함 −19.6%)로 엣지 미확인 상태.

### Phase 5.139 — 이상 거래 카드 장 시작 전 빈 화면 수정 (2026-12-01 발견·사용자 요청, 버그 수정)
**증상**: 08:00 무렵부터 장 시작 전까지 카드가 비었다(`evaluated 0`). 네이버 거래대금 순위가 새 날 기준으로 초기화돼 200행 거래대금이 전부 0인데 날짜는 직전 거래일(11-30)로 왔고, `_today_values`가 캐시 날짜 ≥ DB 날짜라 이 캐시를 '장중 최신'으로 써 전 종목이 판정 불가가 됐다. DB 확정값으로 계산하면 11-30은 163종목 판정·매도 3/매수 8.
**수정**: `routers/anomaly.py` `_today_values` — 거래대금이 하나라도 양수인 라이브 캐시만 쓰고, 아니면 DB value_rank로 폴백.
**검증**: 재현 테스트 `test_premarket_zeroed_live_cache_falls_back_to_db`(임시 DB `stock_t5139`, 삭제함) 수정 전 실패(`source == 'live'`) → 수정 후 통과, 관련 9건 통과. 실서버: 장중(13:34) 라이브 캐시 정상 사용(12-01, 157종목 판정) 확인. 영향 시간대: 평일 08:00~09:00(라이브 캐시 초기화 구간). **후속**: 2026-12-02 08:10~09:00에 카드가 12-01 확정값(source value_rank)으로 채워지는지 확인.

### Phase 5.140 — 자동매매 성과·진입 신호 점검 + 결정 기록 (조사/결정 기록, 2026-11-30 ~ 12-02)

**코드 변경 없음(조사·결정 기록).** 11-30~12-02 대화에서 확인한 사실과 결정을 한곳에 남긴다. 재계산 스크립트는 세션 스크래치(`open_entry/run.py`, `lookback/run.py`)라 저장소 미포함 — 방법은 아래에 적는다.

**(1) 키움 문자(소수점·예약주문 REST API 신설) — 적용 안 함.** 소수점 주문은 실시간 체결이 아니라 정해진 시각에 모아서 체결돼 손절·트레일 감시와 맞지 않는다. 예약주문(장 시작 전 접수 → 시가 체결)은 5.136(진입 09:10~15:10 제한)과 정면으로 어긋난다.

**(2) 장 시작 직후·예약 매수 비교(0167A0 1분봉 63일).** 09:00~09:10 진입 차단은 실제로 막는 진입이 0건이다 — 진입 신호에 1분봉 21개(이평 20+1)가 필요해 가장 이른 신호가 약 09:20이다(실거래 최조 진입 09:25). 전일 15:10 이후 신호를 다음 날 시가에 사는 안은 11건, 평균 +0.45%(09:10에 사면 +0.00%)로 표본이 너무 작다. 09:00 시가 → 09:10 종가 평균 +0.128%, 43%가 하락. **결정**: 예약·시가 매수 도입 안 함.

**(3) 실계좌 실현손익(키움 ka10074 일자별실현손익, 조회 전용).** 8/6~11/30 누적은 수수료 차감 후 +3원으로 본전이다. 월별로는 8월 −2,183, 9월 −922, 10월 +390, 11월 +2,718원. 최저점은 10/15 −4,155원이었다. 회복분 대부분은 다음 날로 넘긴 매매에서 나왔다(10/16 이후 매매 로그 가격 기준: 당일 매매 56건 +530원 건당 +0.08%, 넘긴 매매 8건 +2,640원 건당 +2.5%). 11/30 +790원은 11/27 진입을 MSCI 갭상승일에 판 것이다. 진입 152건 중 68건이 수동이라 계좌 손익은 자동·수동 합산이다. **판단**: 넘긴 매매의 이익은 11월 하순 반도체 강세·MSCI 갭이 겹친 운의 비중이 크다.

**(4) 수급 반전 청산의 기준 데이터.** `exit_flow_reversal`은 0167A0이나 구성종목 수급이 아니라 시장 전체(코스피+코스닥 외국인 현물 장중 누적 합산, `get_foreign_position_series`의 spot)의 **부호**만 본다. 오버나잇 판정은 코스닥 외국인 연속성(`confirmed_streak`)이다. ~~0167A0은 삼성전자·SK하이닉스 2종목 ETF~~ **정정(2026-12-03)**: 0167A0은 10종목 ETF다. `etf_holdings` 12-02 기준 SK하이닉스 27.1%, 삼성전자 26.6%, SK스퀘어 15.7%, 삼성전기 13.0%, 이수페타시스 5.8%, 대덕전자 3.8%, 원익IPS 3.2%, 피에스케이 2.3%, 테스 1.4%, 티에스이 1.0%이고, TOP2 합계는 약 54%다. 외부 조언으로 확인한 오류다. **후보**: 구성 10종목 외국인 수급의 비중 가중 합(정규화 강도도 비교)을 시장 전체 기준과 비교 검증한다(미착수, 실거래 규칙 변경이라 사용자 승인 필요).

**(5) 12-01 무진입 원인 + 신호 간격(lookback) 비교.** 12-01 09:00~11:33에 가격이 +4.9% 올랐지만 진입하지 않았다. 골든크로스 5회·거래량 급증 6회가 났으나 3봉 이내에 겹친 적이 없었다(최소 10분 차). 계단식 상승장은 이 신호로 잡히지 않는다. 같은 날 13:28 신호로 3주를 13,115원에 샀고 15:07 −1.6% 손절했다. 이 매매를 시뮬레이션이 시각·가격·사유까지 그대로 재현해 아래 비교의 신뢰 근거로 삼는다.

64거래일(8/24~12/1) 결과. 손절·트레일·진입 시간은 라이브와 같고, 수급 반전·위험 경보는 미반영, 15:10 강제청산 기준:

| 간격(봉) | 매수 횟수 | 승률 | 건당 평균 | 누적 | 비용 0.1% 반영 누적 |
|---|---|---|---|---|---|
| 3 (현행) | 104 | 49% | −0.12% | −12.2% | −20.9% |
| 5 | 129 | 48% | −0.15% | −18.4% | −28.3% |
| 10 | 159 | 47% | −0.17% | −25.2% | −36.2% |
| 15 | 177 | 47% | −0.18% | −27.9% | −39.6% |
| 20 | 192 | 50% | −0.14% | −24.9% | −38.0% |
| 30 | 210 | 50% | −0.13% | −25.0% | −39.2% |

"수익 중이고 트레일 상태면 다음 날로 넘김"으로 단순화해 돌리면, 모든 간격에서 더 나쁘다(3봉 −23.6%, 갭하락 최악 −8.22%).

**결정**: 간격은 3봉을 유지한다. 문제는 간격이 아니라 신호 자체에 엣지가 없다는 점이다. 장중 매매는 본전 이하이고, 오버나잇 이익은 장세 의존이다.

**(6) 현재 상태(12-02).** 매수 한도는 100만원이다(5.138, 사용자 결정). 손절 1회는 약 1.5만원이다. 한도 축소나 일시 중지는 사용자 판단에 맡기고 변경하지 않았다.

**다음 후보(사용자 선택 대기)**
- ① 수급 기반 진입(예: 외국인 30분 증감 "매수 중"(5.137 기준) + 가격 > 20분선)을 같은 64일로 검증한다.
- ② 수급 반전 청산을 구성 10종목 비중 가중 수급 기준으로 바꿔 검증한다((4), 2종목 → 10종목 정정).
- ③ 장 시작 직후 매수를 기록만 하는 섀도 로그(표본 확대용).

**후속 확인**
- 5.139 장 시작 전 화면은 12-02 오전에 확인하지 못함(11:54 확인 시 장중 라이브 정상) → 2026-12-03 08:10~09:00에 `/api/markets/flow-anomaly`의 source=value_rank·evaluated>0 확인.
- ✅ 5.136 확인(12-02 11:54): 12-01 15:20 이후~12-02 오전 `auto_trade_log` 0행 — 장 마감 후·장 시작 전 매수 시도 없음(11-30의 47건 거절 재발 없음).
- 2026-12-02: 5.134 동시호가 대기 매도 실제 동작.

### Phase 5.141 — 모니터 탭: 관심 종목 관찰 + 알림 + 예약(조건부) 매매 (계획, 2026-12-03 사용자 요청)

**요청**: "모니터 탭을 만들고 종목을 관찰하고 알림 기능 만들자 / 알림 내용은 너가 정해 / 종목은 리스트로 / 30초, 15초도 좋다(API 괜찮은 선에서) / 벤치마킹해서 무엇을 알릴지 / 예약 매매도 같이".

**벤치마킹 요약**(2026-12-03 조사)
- 국내 증권앱 공통: 지정가(목표가) 도달, 급등락(±N%), 상·하한가 진입, 상승/하락 VI 발동, 신고가·신저가, 보유 종목 ±5% 변동(한국투자 MTS), 목표 수익률 도달(최초 1회).
- TradingView: 가격 교차(위/아래), N봉 안에 N원/N% 상승·하락(Moving Up/Down %), 지표 교차. 거래량 급증은 내장 조건이 아니라 지표(평균 대비 %·거래량 SMA 교차)로 만든다.
- 해외 알림 앱: 거래량 급증, 가격 목표, 일간 % 변동이 기본 3종.

**알림 종류(1차 확정안)** — 쿨다운(같은 종목·같은 종류 기본 10분)과 하루 1회 옵션으로 소음을 막는다.

| 분류 | 알림 | 기준(기본값, 종목별 수정 가능) | 데이터·주기 |
|---|---|---|---|
| 가격 | 목표가 도달(위/아래 교차) | 사용자 입력 가격 | 시세 15초 |
| 가격 | 급등·급락 | 전일 대비 ±3%·±5% 처음 넘을 때(단계별 1회) | 시세 15초 |
| 가격 | 단기 급변 | 최근 5분 ±1.5% | 시세 15초 링버퍼 |
| 가격 | 상·하한가 근접 | ±27% 이상 | 시세 15초 |
| 가격 | 신고가·신저가 | 52주(일봉 DB) 갱신 | 시세 15초 + 일봉 |
| 거래 | 거래량 급증 | 1분 거래량이 직전 20분 평균의 z≥3(자동매매 volume_spike 재사용) | 1분봉 60초 |
| 추세 | 이평 교차 | 1분봉 5/20 골든·데드크로스(자동매매와 같은 함수) | 1분봉 60초 |
| 이벤트 | VI 발동 | 정적·동적 VI(키움 실시간 또는 시세 필드) | 2단계 |
| 수급 | 외국인·기관 쏠림 | 장중 스캔 대상이면 순매수 급증(5.117 기준 재사용) | 기존 스캔 |
| 보유 | 수익률 도달 | 평균단가 대비 +N%/−N%(계좌 kt00018) | 60초 |

**주기·API 예산**(키움 실측: TR별 독립 버킷, 지속 약 1회/초)
- 시세: **15초 주기**로 시작한다. 여러 종목을 한 번에 주는 관심종목 조회 TR(ka10095 추정, 미확인)을 실호출로 먼저 확인한다. 되면 종목 수와 무관하게 15초에 1호출(4회/분)로, 10초까지 당길 여지가 있다. 안 되면 종목별 ka10001이라 종목 수 × 4회/분이 들어 15초에 약 12종목이 상한이 된다 → 그때는 네이버 실시간 시세(polling, 다종목 1호출) 폴백을 검토한다.
- 1분봉 기반 알림(거래량·이평): ka10080을 종목당 60초 1회. 자동매매(1회/분)·지수 분봉 잡과 같은 버킷을 공유하므로 **관심 종목 1분봉 대상은 20종목 상한**.
- 2단계: 키움 웹소켓 실시간(0B 체결, VI 1h)으로 푸시 전환한다. 폴링이 없어지고 초 단위가 된다. 등록 상한은 약 100종목설(비공식) → 실측으로 확인한다.

**알림 전달 채널(결정 필요)**: 앱 내 알림함(모니터 탭, 항상)에 더해 ① 텔레그램 봇(권장 — 폰 푸시, 브라우저를 닫아도 옴) ② 브라우저 알림(탭이 열려 있을 때만) 중 선택. 알림 기록은 DB에 남긴다(나중에 "알림 이후 흐름" 검증용).

**예약(조건부) 매매 설계**
- 앱 안의 "조건 충족 시 지정가 주문" 방식이다(예: 0000원 이하로 내려오면 N주 매수, 0000원 이상이면 전량 매도, −N% 손절 매도). 감시는 위 15초 시세 루프가 한다. 키움 예약주문 API(장 시작 전 접수 → 시가 체결)는 5.136 방침과 맞지 않아 1차에서 제외한다.
- 안전장치(실거래):
  - 예약 전용 킬스위치를 자동매매와 별개로 둔다(기본 꺼짐).
  - 1건 한도와 하루 총 한도를 두고, 계좌 주문가능금액으로도 자른다.
  - 1회성(체결 후 자동 해제)이고 당일 만료가 기본이다.
  - 정규장 09:00~15:20만 동작한다(동시호가는 5.134 규칙).
  - 생성·발동·체결·실패를 모두 `auto_trade_log` 수준으로 기록하고 알림을 보낸다.
  - **0167A0(자동매매 대상) 예약은 차단한다** — 자동매매가 실보유 수량으로 체결을 확인하므로 섞이면 오판한다.
- 체결 확인은 기존 kt00018 실보유 확인·부분 체결 로직(5.122)을 재사용한다.

**화면(모니터 탭)**: ① 관심 종목 리스트(추가/삭제/순서, 현재가·등락·5분 변화·거래량 배수·마지막 알림) ② 종목별 알림 규칙 편집(기본 세트 + 목표가) ③ 알림함(최근 순, 종류 필터, 읽음) ④ 예약 주문 목록(대기/발동/체결/만료, 킬스위치). light/dark × 390/1280 확인.

**단계**
1. 1단계(표시·알림만, 실거래 없음): 관심 종목 테이블·API, 15초 시세 루프(TR 실측 포함), 알림 엔진(순수 함수 + 쿨다운), 알림함 UI, 전달 채널 1개.
2. 2단계: 1분봉 알림(거래량·이평)과 보유 수익률 알림.
3. 3단계(실거래, 별도 승인): 예약(조건부) 주문 — 킬스위치·한도·0167A0 차단·재현 테스트(가짜 시계·가짜 키움)를 갖춘다.
4. 4단계: 웹소켓 실시간 전환, VI 알림.

**테스트 원칙**: 알림 판정은 순수 함수로 경계값(교차·쿨다운·단계 1회)을 테스트한다. 루프는 가짜 시계·가짜 시세 소스로 장 전/장중/동시호가/장 마감 후를 테스트한다. 시세 루프는 `freshness.py`에 등록한다. 예약 주문은 임시 DB와 가짜 키움으로 발동→체결/부분/미체결/만료를 테스트한다.

**사용자 결정(2026-12-03)**: ① 알림 채널 = 앱 내 알림함 + 텔레그램 봇 + 브라우저 알림 둘 다 ② 관심 종목 최대 20개 ③ 예약 매매 1건 30만원·하루 100만원(자동매매 100만원과 별도 계산, 주문가능금액으로도 제한) ④ 1단계 바로 시작.

#### 1단계 구현 (2026-12-03, 표시·알림만 — 주문 없음)

- **시세 TR**: 키움 `ka10095`(관심종목정보요청, `/api/dostk/stkinfo`)로 확정. 20종목 한 번에 0.44초 실측, TR 독립 버킷(약 1회/초)이라 **10초 주기 = 6회/분**으로 안전하다(계획의 15초보다 당겼다). `clients/kiwoom.py`에 `TR_RESOURCE_URL["ka10095"]`, 읽기 전용 `get_watch_quotes(codes)`, 순수 파서 `parse_watch_quotes`(가격 부호 제거, 등락률 부호 유지, 빈 문자열 None).
- **DB**: `watch_item`(관심 종목·목표가·정렬), `alert_event`(알림 기록, ts 인덱스) — 마이그레이션 `e5141a0c7b21`. 알림 `detail`(JSON)에 쿨다운 키·하루 1회 플래그를 넣어 재시작 복원에 쓴다.
- **알림 엔진** `quant/watch_alerts.py`(순수 함수): 목표가 교차(위/아래, 그날 첫 관측은 교차 아님), 급등·급락(±3%, ±5% 단계별 하루 1회, 5%로 바로 건너뛰면 3% 단계도 소진), 5분 급변(±1.5%, 링버퍼 약 6분, 5분 창은 300초 경계 포함), 상·하한가 근접(97%/103%, 방향별 하루 1회), 52주 신고가·신저가(일봉 120거래일 미만이면 건너뜀). 쿨다운 `COOLDOWN_MIN=10`은 종목+알림 키 단위이고 키에 단계를 넣어(`surge:3`/`surge:5`) 3% 직후 5% 돌파를 놓치지 않는다.
- **루프** `collectors/watch_monitor.py`: `live_refresh.py`의 스케줄러(자동매매 30초 감시와 같은 프로세스)에 10초 잡 등록. 거래일 09:00:00~15:30:59 KST에만 키움 호출(동시호가 15:30 단일가 반영 위해 :59까지), 오류는 경고 로그 후 틱 건너뜀. 시세는 인메모리 캐시(`fetched_at` 포함)로 API가 읽고, 프로세스 재시작 시 오늘의 `alert_event`로 하루 1회 플래그·쿨다운을 복원한다. 52주 고저는 `stock_ohlcv`(오늘 제외 365일)에서 하루 1회 계산 — **관심 종목 수집 대상(`watchlist`)이 아닌 종목은 일봉이 없어 신고가·신저가 알림이 비활성**이다(후속: 모니터 종목 일봉 수집 연결).
- **텔레그램** `notify/telegram.py`: `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`(없으면 no-op), 타임아웃 5초, 백그라운드 전송. httpx INFO 로그가 요청 URL(=토큰)을 남기는 것을 테스트로 확인해 httpx 로거를 WARNING으로 올렸다. `.env.example`에 빈 키 추가(`.env`는 건드리지 않음 — 설정 후 컨테이너 재생성 필요).
- **freshness**: `freshness.py`에 `LIVE_LOOPS`(장중 라이브 루프 등록, `watch_monitor` 10초/세션 09:00~15:30:59/stale 35초)와 순수 `judge_live`. 모니터 API의 `stale` 판정이 이 레지스트리를 쓴다(워커가 아니라 backend 인메모리 캐시라 DB 기반 `check_freshness`와 분리).
- **API** `routers/monitor.py`: `GET/POST /api/monitor/watchlist`, `PATCH/DELETE /api/monitor/watchlist/{code}`(PATCH는 보낸 필드만 반영, null=해제), `GET /api/monitor/alerts?since_id=&limit=`, `POST /api/monitor/alerts/read`. 종목 검색은 기존 `/api/stocks/search` 재사용. 최대 20개, 중복·초과 409, 마스터에 없는 코드 404.
- **화면** `MonitorPage.jsx`('모니터' 탭, 정적 배포에서는 숨김): 관심 종목 목록(현재가·등락률·5분·거래대금·체결강도·목표가 인라인 편집·삭제, 이름 클릭 시 종목 상세 모달), 알림함(중립 회색 칩, 방향 종류만 ▲▼ 색, 읽지 않음 점, 모두 읽음), 브라우저 알림 토글(페이지 로드 이전 알림은 보내지 않음), 규칙 각주. 시세·알림 모두 10초 폴링. 모바일(<860px)은 카드형 행.
- **테스트**(scratch DB, 가짜는 키움·텔레그램·시계뿐): `test_watch_alerts.py`(경계값·쿨다운 9:59/10:00·날짜 전환·52주 결측·freshness 등록), `test_watch_parser.py`, `test_watch_monitor_collector.py`(08:59:59 무호출/09:00:00/15:30:30 호출/15:31:10·토·휴장일 무호출, 알림 저장, 재시작 무재발화, 키움 예외, 52주 120일 경계), `test_monitor_router.py`, `test_watch_telegram.py`.
- **남은 것**: 장중 실제 알림 발생 후 알림함·텔레그램·브라우저 알림 실물 확인(알림 조건이 맞아야 발생), 2단계(1분봉 거래량·이평, 보유 수익률), 3단계 예약 매매(별도 승인).
**메인 검증(2026-12-03)**: 임시 DB에서 신규 55건 + 관련 키움·자동매매 테스트 140건 통과. `test_freshness.py`의 value_rank 사고 재현 2건 실패는 이번 변경 전 freshness.py로도 똑같이 실패해 기존 실패로 본다. 5.138 때 놓친 `test_kiwoom_client.py` 캡 테스트 3건은 캡을 5만원으로 고정(`caps_50k` 픽스처)해 고쳤다. 실서버: 10초 루프로 005930·000660 시세가 갱신되고, 목표가를 현재가 ±100원으로 걸자 11:41:11에 `target_down` 알림이 실제로 생성됐다. 확인 후 목표가는 지웠고, 이때 생긴 알림 1건은 그대로 남아 있다. light/dark × 390/1280에서 가로 넘침·스크립트 오류 없음. **텔레그램**: 2026-12-03 봇 토큰·chat id 설정 후 backend 재생성, 테스트 메시지 수신을 사용자가 확인함. **실제로 못 본 것**: 브라우저 알림 팝업, 장중 실제 조건 알림의 텔레그램 수신.

#### 2단계 구현 (2026-12-03, 1분봉 알림 + 보유 수익률 알림 — 주문 없음)

- **1분봉 알림** `quant/watch_alerts.py::evaluate_bars`(순수): 자동매매와 같은 함수 `signals.volume_spike`(20봉, **모니터 기준 z>=3.0** `MONITOR_SPIKE_Z` — 메인 검토에서 변경, 아래)·`moving_average_cross(bars)`(5/20)를 **오늘 날짜의 완성된 1분봉**에 적용. 종류 `volume_spike`(배수·z·봉 시각 포함), `ma_golden`, `ma_dead`, 쿨다운 10분(종목+종류, 시세 알림과 같은 상태). 완성 봉 21개 미만이면 판정하지 않는다(장 시작 약 09:21부터). 종목별 `bar_last`(마지막 판정 봉 시각)보다 새 봉만 판정해 같은 봉은 두 번 알리지 않고, 폴링 지연으로 놓친 봉은 최대 3개까지 오래된 순으로 소급 판정한다(첫 판정은 최신 봉 하나).
  - **완성 봉 기준**: ka10080의 `time`(HHMM)은 봉 **시작** 분이다(12:03:03에 마지막 봉 '1203', 거래량이 직전 봉의 3% — 실측). `time < 기준 HHMM`만 완성으로 본다. 기준은 현재 시각이 아니라 **데이터를 받은 시각(`cached_at`)** — `_warm_stock_intraday` 캐시(60초)의 옛 데이터에 있던 진행 중 봉을 분이 바뀌었다고 완성으로 오판해 부분 거래량으로 `bar_last`를 잠그는 것을 막는다.
  - 날짜가 오늘이 아닌 봉(휴장일·장 전 조회)은 무시(자동매매 `stale_data` 가드와 같은 취지).
- **API 예산(ka10080)**: 자동매매(1회/분)·지수 분봉 잡과 버킷 공유. `collectors/watch_monitor._run_bars`는 틱(10초)당 최대 `BARS_PER_TICK=4`종목, 마지막 실호출이 오래된 종목부터 라운드로빈(20종목 5틱=50초에 한 바퀴), 같은 종목은 실호출 간격 최소 55초(`BAR_MIN_GAP_SEC`) → 정상 상태 약 60초에 한 바퀴, **분당 최대 24회**(자동매매 1회 포함 약 25회/분, 키움 지속 한도 약 60회/분 이내). 소스는 `_warm_stock_intraday(code, 1)`(60초 캐시)라 캐시 적중은 API 비용이 없고, payload `cached_at`이 이전과 같으면 적중으로 보고 간격을 갱신하지 않아 다음 틱에 다시 시도한다. 종목별 오류는 그 종목만 건너뛰고(간격은 둠) 나머지는 계속한다.
- **보유 수익률 알림**: `KiwoomClient.get_account_holdings()`(kt00018, 읽기 전용, 요청 body는 `get_account_holdings_qty`와 동일) + 순수 파서 `parse_account_holdings`(`stk_cd`의 "A" 접두 제거, 앞자리 0·부호 문자열 처리, 수량 0 행 제외, `prft_rt`가 비면 매입가·현재가로 계산). 60초마다 1회(`HOLDINGS_POLL_SEC`, 스케줄러 지터 2초 허용), 같은 10초 틱 안에서 시세·1분봉과 독립적으로 수행(시세 실패해도 진행, 관심 종목 0개여도 진행). `holding_profit`(+3/+5/+10%)·`holding_loss`(−3/−5%) 단계(`HOLD_UP_STEPS`, `HOLD_DOWN_STEPS`), 경계 포함, 종목·단계마다 하루 1회, 높은 단계로 건너뛰면 낮은 단계 소진, 재시작 시 오늘의 `alert_event`로 플래그 복원. 보유 종목은 관심 목록에 없어도, 0167A0(자동매매 대상)도 알린다(표시 전용 — 주문 경로 무관).
- **API**: `GET /api/monitor/holdings`(마지막 조회 캐시 + `fetched_at`, `poll_sec`, `stale`), `GET /api/monitor/watchlist` 각 항목에 `bars_1m`(`bar_time`·`vol_ratio`·`zscore`·`n_bars`·`evaluated_at`, 판정 전이면 null) 추가(기존 필드 유지).
- **freshness**: `LIVE_LOOPS`에 `watch_holdings`(60초, 09:00~15:30:59, stale 200초) 등록, `/holdings`의 `stale`이 `judge_live`를 쓴다. 1분봉은 별도 항목 없이 `watch_monitor` 루프 안에서 도는 보조 단계라 시세 루프 등록으로 갈음.
- **화면**: 관심 종목 행에 "1분봉"(마지막 판정 봉 시각 · 거래량 배수) 열, 알림함 위에 "보유 종목" 섹션(종목·수량·평균단가·현재가·수익률 ▲▼ 방향색, 비면 "보유 종목 없음"), 새 알림 종류 칩 라벨(거래량 급증·골든/데드크로스 1분·보유 수익률), 각주 규칙 문구 갱신. 데스크톱 표 열 폭 재조정(1분봉 열 추가분).
- **kt00018 필드명**: 2026-12-03 실호출은 보유 0건(`acnt_evlt_remn_indv_tot` 빈 배열, 최상위 키 `tot_pur_amt`·`tot_evlt_amt`·`tot_evlt_pl`·`tot_prft_rt` 등)이라 **행 필드는 이번에 재확인하지 못했다**. 행 필드명(`stk_cd`, `stk_nm`, `rmnd_qty`, `pur_pric`(1주 매입가), `cur_prc`, `prft_rt`(% 문자열), `evltv_prft`, `evlt_amt`, `pur_amt`)은 2026-08-27 실보유 상태 실호출 응답을 고정한 기존 테스트(`test_kiwoom_client.py::test_get_account_holdings_qty_matches_real_captured_response`) 기준이다. 실제 보유가 생기면 `/api/monitor/holdings` 값을 증권사 화면과 대조할 것(후속 확인).
- **테스트**(scratch DB, 가짜는 키움 1분봉 소스·kt00018·시세·텔레그램·시계뿐): `test_watch_stage2_alerts.py`(같은 봉 재발화 없음·쿨다운 9:59/10:00·21봉 미만·진행 중 봉 제외·캐시된 옛 진행 봉·어제 봉 무시·날짜 전환·소급 판정·골든/데드 교차·보유 단계 정확 경계 3.00%·하루 1회·날짜 전환·재시작 복원·freshness 등록), `test_watch_parser2.py`(kt00018 실응답·A 접두·부호 문자열), `test_watch_stage2_collector.py`(틱당 4종목 이하·5틱에 20종목·정상 상태 종목당 55초 간격·분당 24회 이하·캐시 적중·한 종목 오류 격리·보유 60초 1회·관심 종목 없는 보유 알림·재시작 복원·세션 밖 무호출 08:59:59/15:31:10/토/휴장일·세션 경계 09:00:00/15:30:59), `test_monitor_router.py`(/holdings 형태, watchlist `bars_1m`). 신규·관련 107건 + `test_kiwoom_client.py` 통과(`test_freshness.py` value_rank 2건은 1단계 때와 같은 기존 실패).
- **메인 확인 못 한 것·한계**: 실제 보유 행 필드(위), 보유 수익률 알림의 실발생(보유 없음), 1분봉 알림은 실서버에서 실제로 발생·저장 확인(12:04 거래량 급증, 12:09 골든크로스). **메인 검토(12-03)**: 처음엔 자동매매 기본값 z>=2.0을 썼으나 오늘 09:00~12:10 실측 결과가 소음이 컸다. 005930·000660·196170·0167A0 기준으로 10분 쿨다운 뒤 종목당 6~8건(하루 약 14건, 20종목이면 약 280건)이었고, z>=3이면 2~5건이었다. 그래서 계획표대로 모니터 전용 `MONITOR_SPIKE_Z = 3.0`으로 분리했다(자동매매 진입 기준 2.0은 그대로). 재현 테스트 `test_volume_spike_uses_monitor_threshold_z3`는 변경 전 실패(ImportError)·변경 후 통과했고, z 2~3 구간에서는 알림이 없다. 관련 218건 통과(`test_freshness` value_rank 2건 실패는 기존 실패). 1분봉 판정은 약 60~70초 지연될 수 있다(55초 간격 + 60초 캐시).
**1분봉 알림 거래대금 조건(2026-12-03 사용자 지적 "소액으로 움직이는데 감지돼 불필요한 알림")**: 오늘 09:00~12:10 실측 결과 이평 교차는 대부분 평소 이하 거래량(0.2~1.0배)·20MA 이격 0.1% 안팎에서 났다. 거래량 급증도 1분봉 거래대금이 작은 종목(알테오젠 중앙값 1억)에서 2~4억짜리로 반복됐다. 그래서 `watch_alerts.py`에 조건을 더했다.
- 급증: z≥3이면서 봉 거래대금(종가×거래량) ≥ 5억(`BAR_VALUE_MIN_KRW`), 그리고 오늘 완성 1분봉 거래대금 중앙값의 3배 이상(`SPIKE_MEDIAN_X`).
- 교차: 교차 봉 포함 3봉 안에 확인 봉이 나와야 알린다. 확인 봉은 거래량 ≥ 직전 20봉 평균×1.5, 거래대금 ≥ 5억, 종가가 20MA에서 교차 방향으로 0.2% 이상 벌어진 봉이다. 교차마다 1회만 알리고(`cross_alerted`), 재시작 시 알림 기록의 `cross_time`으로 복원한다.

같은 데이터(4종목)로 재계산하면 알림 후보가 63건에서 9건으로 준다. 재현 테스트 4건(소액 급증, 중앙값 3배 미달, 거래량 없는 교차, 확인 후 1회)은 수정 전 실패·수정 후 통과했고, 재시작 재알림 방지 테스트도 추가했다. 기존 테스트는 종가 기본값을 100만원으로 바꿔 거래대금 조건을 넘게 했다. 임시 DB에서 관련 197건 통과.

### Phase 5.142 — 매매 탭 재구성: 자동매매(0167A0) + 직접 매매(모니터 종목) (계획, 2026-12-03 사용자 합의)

**배경**: 5.141 3단계 "예약 매매"를 모니터 탭에 두려던 안을 사용자가 바로잡았다. 사용자 의도는 이렇다.
- 모니터 탭은 보기·알림만 하고, 주문은 매매 탭에서만 한다.
- 매매 탭에서 모니터 관심 종목을 골라 수량을 정해 사고 싶다.
- 지금 매매 탭은 0167A0 자동매매뿐이고, 수동 매수도 0167A0 고정·수량 자동이라 조정할 수 없다.

**구조**
- ① **자동매매(0167A0)**: 엔진은 그대로 둔다. 1회 매수 금액을 화면에서 조정한다(최대 = 코드 캡 100만원).
- ② **직접 매매(모니터 종목)**: 모니터 관심 종목에서 고른다. "지금 사기"(지정가, 수량·금액 입력)와 "가격 오면 사기(예약)"를 둔다. 손절·익절 규칙은 기존 수동 청산 규칙(exit presets)을 재사용한다. 포지션은 종목별로 따로 관리한다.
- 모니터 탭에는 종목 줄마다 "매매 탭에서 주문" 버튼만 둔다(누르면 ②로 이동하고 종목이 미리 선택됨). 모니터에서는 주문하지 않는다.

**충돌 방지 규칙**
1. 0167A0은 ① 전용이다. ②에서는 선택할 수 없다(자동매매가 계좌 실보유 수량으로 체결을 확인하므로).
2. 예산을 분리한다. ①이 설정 금액만큼 주문가능금액을 비워 두고, ②는 그 나머지 안에서 1건 30만원·하루 100만원까지 쓴다(5.141 사용자 결정).
3. 포지션 기록을 분리한다(① AutoTradeState 1행, ② 종목별 새 테이블).
4. ②의 청산 감시는 모니터 10초 시세 루프(ka10095)를 같이 써서 조회 증가가 없다.

**단계**
1. ① 1회 매수 금액 화면 조정.
2. ② 지금 사기 + 종목별 포지션 + 손절·익절 감시.
3. ② 예약(가격 도달 매수·목표가·손절). 5.141에서 정리한 안전장치(별도 스위치 기본 꺼짐, 모의 실행 먼저, 30초 미체결 취소, 09:00:30~15:19:30, 당일 만료 기본, 1회성)를 적용한다.

2·3단계는 실주문 경로라 단계마다 재현 테스트(가짜 키움·가짜 시계·임시 DB)를 갖추고, 소액 1건 실확인 뒤 연다.

#### 1단계 구현 (2026-12-03) — 1회 매수 금액 화면 조정
- **컬럼**: `auto_trade_state.order_amount_krw`(Integer, NULL 허용). NULL = 기존 동작(`AUTO_TRADE_TOTAL_BUDGET_KRW` 100만원). 마이그레이션 `a5142c3d9e10`(스키마만, 실DB 적용 완료, 기존 행 값 불변).
- **산식**: `effective_order_amount(setting)`(`collectors/auto_trader.py`) = None이면 100만원, 아니면 [10,000, 1,000,000]로 보정. 자동 진입(`_handle_idle`)과 `/manual-buy` 모두 `qty = floor(min(주문캡 100만원, 설정, 주문가능금액) / 매도1호가)`이고 `check_entry_budget`에도 같은 값을 넘긴다(수량이 floor라 "넘지 않음" 의미 유지). 하드 캡 `MAX_ORDER_NOTIONAL_KRW`·`auto_trade_rules.py`·킬스위치는 변경하지 않았다.
- **엔드포인트**: `PUT /api/auto-trade/order-amount {amount:int|null}`. 범위 밖이면 400(한국어), null이면 기본값 복귀. `enabled`/`status`/포지션 필드는 건드리지 않고 보유 중에도 허용(응답 `applies:"next_entry"`). `auto_trade_log`에 `settings_change`로 "1회 매수 금액 변경: A원 → B원" 기록. `/state`의 `target`에 `order_amount`·`order_amount_effective`·`order_amount_min`·`order_amount_max` 추가.
- **화면**: 매매 탭 `OrderAmountPanel`(현재 유효 금액·예상 수량, 10/30/50/100만 프리셋, 직접 입력, 저장 전 확인창, 400 메시지 표시). 기존 "최대 N만원 한도" 문구는 설정값 기준으로 교체. 자동매매 라이브 잡(`_run_live_refresh`·`_run_auto_trade_watch`)은 backend 컨테이너에서만 돌아 핫리로드로 즉시 반영된다(메인 확인: 로그 재적재, 컨테이너 안 `effective_order_amount` 존재). worker 재시작 불필요.
- **메인 검증(12-03)**: 임시 DB에서 신규 10건이 변경 전 코드로는 8건 실패하고 변경 후 통과했다. 자동매매·키움·모니터 관련 436건 통과, 1건 실패는 기존 `test_get_state_default_is_disabled_idle`. 화면은 light/dark × 390/1280에서 오류·가로 넘침 없음. 저장 흐름은 PUT을 가로챈 가짜 응답으로 30만 프리셋 → 확인창 "다음 매수부터 300,000원 한도로 삽니다" → 요청 `{"amount":300000}`까지 확인했다. 실제 설정값은 바꾸지 않았다(null = 100만원, `settings_change` 로그 0건).
- **테스트**: `backend/tests/test_auto_trade_order_amount.py`(임시 DB 10건). 수정 전 실패 확인: 설정 30만원·가격 13,000·현금 985,983에서 자동/수동 모두 기대 23주인데 실제 75주(설정 무시), 순수 함수 테스트는 `effective_order_amount` 없음으로 실패(3 failed). 구현 후 10 passed, `auto_trade or auto_trader or order_amount` 전체 269 passed·1 failed(기존 `test_get_state_default_is_disabled_idle`).

#### 2단계 구현 (2026-12-03) — 직접 매매 "지금 사기" + 종목별 포지션 + 손절·익절 감시 (실주문 경로)
- **테이블**(마이그레이션 `b5142d4e1f20`, 스키마만·실DB 적용 완료, 시드 없음): `direct_trade_state`(id=1 스위치 `enabled`, 기본 꺼짐 — 행이 없으면 꺼짐으로 본다, 코드가 자동으로 켜지 않음), `direct_position`(id·code·name·qty·avg_price·entry_at·entry_order_no·rules JSON·peak_price·status·exit_at·exit_price·exit_reason·pnl), `direct_trade_log`(ts·code·event_type·qty·price·reason·order_response). `auto_trade_log`에는 쓰지 않는다. status는 승인안(open/closing/closed/failed)에 `opening`(매수 주문 진행 중)을 더했다 — 주문 후 프로세스가 죽어도 흔적과 중복 매수 차단·한도 반영이 남게 하려는 것.
- **코드**: `collectors/direct_trader.py`(서비스·청산 감시), `routers/direct_trade.py`(`/api/direct-trade`), 모니터 10초 틱(`collectors/watch_monitor.py`)에서 청산 감시 호출, 프런트 `components/DirectTradePanel.jsx`.
- **규칙(승인안 그대로)**: 모니터 관심 종목만 매수, 0167A0 매수·매도 거부, 주문 시간 09:00:30 이상 15:19:30 미만 거래일(밖은 409), 1건 30만원·하루 매수 100만원(체결 로그 buy_filled 합 + opening 금액), 쓸 수 있는 돈 = max(0, 주문가능금액 − `effective_order_amount`(자동매매 1회 매수 금액)), 같은 종목 열린 직접 포지션 또는 계좌 보유(kt00018) 있으면 거부, 수량/금액 중 하나, 가격 best(`_best_fill_price` 매도1호가) 또는 limit(현재가 ±10%·`krx_tick_size` 호가 단위 정렬), 키움 하드 캡은 `place_buy_order`가 그대로 적용. 스위치 꺼짐이면 매수 409·청산 감시 무동작. 장 마감 후에도 포지션 유지(강제 청산 없음).
- **체결 처리**: 주문 후 실보유 수량(kt00018)을 최대 30초(3초 간격 11회, sleep 주입 가능) 폴링 → `_settle_buy_fill`/`_settle_sell_fill`(5.122 `classify_*`)로 잔량 취소·정산. 전량/부분은 체결 수량으로 open, 0주는 failed(포지션 없음). 매도는 매수1호가 지정가, 전량이면 closed(+추정 손익), 부분이면 잔량으로 open 유지, 미체결이면 open 유지 + 60초 뒤에야 자동 재시도(`SELL_RETRY_GAP_SEC`). 잠금은 이 모듈 전용(전체 매수 1개 + 종목별) — 자동매매 `_position_lock`은 쓰지 않고 `AutoTradeState`는 읽기만 한다(자동매매 몫 계산). 킬스위치·`auto_trade_rules.py`·자동 진입/청산 로직 무변경.
- **청산 감시**: 보유 직접 종목 코드를 모니터 ka10095 호출에 포함(관심 종목 아니어도, 20종목씩 나눠 보내 호출은 보통 1회; 별도 `_EXTRA_QUOTES` 캐시), 기존 `decide_manual_exit`(손절·익절·고점대비·목표가·손절가) 재사용, 닿으면 `open → closing` 원자 전환 후 백그라운드 태스크로 전량 매도(틱을 막지 않음). 주문 시간 밖(09:00:00~09:00:29, 15:19:30~15:30:59 틱)에는 팔지 않고 종목·날짜당 1회 "장 시간이 아님, 다음 장에서 판단" 알림. 고점은 틱마다 저장. 멈춘 `opening/closing`(재시작·오류, 120초 초과·프로세스 내 진행 아님)은 `reconcile_stuck`가 계좌 보유와 대조해 정리(주문 없음: 0주면 closed(체결가·손익 미확인)/failed, 보유 있으면 open 복구).
- **기록·알림**: 모든 시도·응답·오류는 `direct_trade_log`, 결과는 `AlertEvent`(`direct_buy`/`direct_sell`/`direct_fail`, 한국어)로 모니터 알림함·텔레그램에 전달(칩 라벨 추가). 직접 청산 조건 분석은 기존 `analyze_rules`를 쓰되 자동매매 엔진 전용 문구(15:10 강제청산·외인 반전·30초)와 시나리오를 직접 매매용으로 바꿨다.
- **API**: `GET /state`, `POST /toggle`, `POST /buy`(acknowledge 없으면 주문 없이 `{"preview"}`), `POST /sell`(같은 패턴; 스위치와 무관하게 허용 — 팔기는 막지 않음, 주문 시간은 지킴), `PUT /positions/{id}/rules`, `POST /rules/analyze`(시세 캐시만 사용, 키움 미호출). 주문가능금액은 `/state`에서 30초 캐시.
- **화면**: 매매 탭에 "① 자동매매(0167A0)" / "② 직접 매매(모니터 종목)" 제목, ②는 스위치(켤 때 확인창), 한도·쓸 수 있는 돈 줄, 관심 종목 선택·수량/금액·가격 방식·청산 조건 편집기(기존 `RuleEditor` 재사용, 직접 매매용 안내문), 미리보기→확인창→주문, 보유 포지션(현재가·수익률·조건 수정·지금 팔기 미리보기+확인), 최근 기록. 모니터 종목 줄에 "매매 탭에서 주문"(localStorage로 종목 전달 후 탭 이동, 0167A0 줄 제외).
- **테스트**(scratch DB, 가짜는 키움·시계·sleep·텔레그램뿐): `tests/test_direct_trade.py` 65건 — 전량·부분·0주·지연 체결, 미리보기 무주문, 거부 사유 전부(스위치·0167A0·관심 종목 아님·시간대 09:00:10/15:19:40/토/휴장·1건 한도 경계·하루 한도 경계/어제 제외·현금−자동매매 몫 0·부분 부족·자동매매 설정 연동·중복·계좌 보유·지정가 ±10%/호가 단위), 청산 감시(손절 1회 매도@매수1호가·연속 틱 중복 없음·60초 재시도 간격·부분 매도·스위치 꺼짐·시간대 밖 알림 1회·관심 종목 아닌 보유 종목이 호출 1회에 포함·트레일 고점 저장), 재시작 안전(closing 진행 중/최근은 재매도 없음·멈춘 closing/opening 계좌 대조), 수동 매도·규칙 수정·상태·토글, `AutoTradeState`·`auto_trade_log`·`_position_lock` 불변. 변이 점검: 계좌 보유 중복 검사 제거·스위치 검사 제거·재시도 간격 제거·자동매매 몫 제외 제거 시 각각 해당 테스트 실패 확인.
- **실제로 검증하지 못한 것**: 실제 체결(키움 kt10000/kt10001·kt00018 반영 지연·부분 체결 모양), 지정가 미체결 취소의 실동작, 실제 알림 텔레그램 수신. 이 단계는 실주문을 한 번도 내지 않았고 스위치는 꺼진 채다. **후속**: 사용자와 함께 1주 실매수+실매도를 같이 확인한 뒤에 스위치를 켠다(미확인 항목은 그때 확인). 평균 단가는 지정가 주문가 기준(실제 체결 평균 아님).
- **메인 검증(2026-12-03)**: 임시 DB에서 관련 520건 통과(실패 1건은 기존 `test_get_state_default_is_disabled_idle`). 주문 전 검증 순서를 코드로 확인했다(스위치 → 0167A0 → 관심 종목 → 시간 → 중복 포지션·계좌 보유 → 주문가능금액−자동매매 몫 → 1건·하루 한도). 실행 경로는 잠금 안에서 같은 검증을 다시 하고, 주문 직전에 시간대를 재확인한다. 실서버는 직접 매매 꺼짐, 자동매매 정상. 화면은 직접 매매 변경 요청을 차단한 채 light/dark × 390/1280에서 오류·넘침 없음. **미확인 → 사용자와 1주 실매수·매도로 확인 예정**: 실체결, 미체결 취소, kt00018 반영 지연. 사전 준비로 자동매매 1회 금액을 줄여야 직접 매매 가용 현금이 생긴다(현재 11,298원).

### Phase 5.143 — 텔레그램 알림 종류별 이모지 (2026-12-03 사용자 요청)
메시지가 비슷해 구분이 어렵다는 요청에 따라 `watch_alerts.telegram_text(kind, message, source)`를 만들었다. 첫 줄은 "이모지 종류 · 출처(모니터/직접매매)", 둘째 줄은 메시지다. 모니터·직접 매매 텔레그램이 모두 이 함수를 쓴다. 이모지 세트는 사용자가 지정했다.
- 긍정: 🚀 급등, 🌟 52주 신고가, 🔥 골든크로스, 🎉 보유 이익, 👍 직접 매수 체결.
- 부정: 💥 급락, 💀 52주 신저가, ⚠️ 데드크로스, 🚨 보유 손실.
- 중립: ⬆️⬇️ 목표가, ⚡ 5분 급변, 📢 상·하한가 근접, 📊 거래량 급증, 💵 직접 매도 체결, ❌ 실패. 모르는 종류는 🔔.

종류별 중복 금지 테스트(`test_alert_telegram_text.py`)는 수정 전 실패하고 수정 후 통과한다. 모니터·직접 매매 180건 통과, 예시 메시지 실전송 확인. 앱 알림함 문구(`AlertEvent.message`)는 그대로다.

### Phase 5.144 — 모니터 알림함 압축 (2026-12-03 사용자 요청 "알림함이 너무 길어진다")
`MonitorPage.jsx` `AlertInbox`(화면만 변경, 서버 변경 없음):
- 줄마다 한 줄 요약(시각 · 텔레그램과 같은 이모지 · 종류 칩 · 메시지 말줄임)으로 줄였다. 줄을 누르면 메시지 전체가 펼쳐진다.
- 처음엔 8줄만 보여 주고, "더 보기"로 20줄씩 늘리거나 "접기"로 되돌린다.
- 분류 필터(전체·긍정·부정·중립·직접 매매, 건수 표시)와 "읽지 않음만" 토글을 두었다. 분류는 5.143 이모지 세트 기준이다.
- 390px에서는 종류 칩을 숨기고 이모지만 남긴다.

검증: 알림 20건 기준으로 알림함 높이가 약 1,400px(20줄 × 약 70px)에서 약 280px로 줄었다. light/dark × 390/1280에서 오류·가로 넘침 없음, vite build 통과.

### Phase 5.145 — 모니터 알림 재설계: 오늘 기준 추세 전환 + 같은 시점 묶음 (2026-12-03 사용자 합의)
Phase 5.144(알림함 압축, `AlertInbox`)와 함께 출고한다.

**배경(사용자 지적)**: 1분봉 알림이 건건이 단순하고 따로 와서 소음이 컸다. "메시지가 너무 단순하고 따로따로 온다", "같은 분에 일어난 일은 한 통으로(거래량 급증 & 상승 & …)", "방향이 안 바뀌었으면 다시 보내지 마라", "오늘 데이터를 기준으로 최근 10분·자기 이동평균으로 보라".

**로직(`quant/watch_alerts.py`, 12-03 실데이터 프로토타입을 그대로 이식)** — 종목별로 오늘 완성된 1분봉 전체를 봉 단위로 훑는다(`analyze_trend`, 순수·상태 없음).
- 봉 인덱스 ≥ 12부터: `p10 = 종가/10봉 전 종가 − 1`, `ma10`(최근 10봉 종가 평균)·`ma10_prev`(3봉 전 기준 10봉 평균). 적응형 임계값 `thr = max(TREND_MIN_PCT 0.3, TREND_K 1.5 × 오늘 |p10| 중앙값)`(이력 10개 이상부터, 그 전엔 0.3).
- raw = 상승(`p10 ≥ thr` and `ma10 > ma10_prev`) / 하락(대칭) / 보합. 새 raw가 `TREND_CONFIRM` 2봉 연속이면 상태 확정.
- **알림은 새 확정 상태가 상승/하락이고 마지막으로 알린 방향과 다를 때만**. 보합 전환·같은 방향 재진입은 조용하다.
- 구간(직전 알림 이후) 카운터: 거래량 급증(`signals.volume_spike` z≥3 + 봉 거래대금 5억), 5/20 교차(마지막 것), 고가/저가 묶음 갱신 횟수(09:30 이후 알리지 않은 것). 문구는 4줄(머리글·10분/시가/VWAP·거래 배수+구간 카운터·교차+직전 구간 변화).
- 오늘 고가/저가(종가 기준 갱신): 09:30 이후, 같은 쪽 갱신이 직전 `DAY_HL_SILENCE_MIN` 30분에 없을 때만 `day_high`/`day_low` 알림. 사이 갱신은 다음 추세 알림의 "구간 중 고가 N번 갱신"으로 센다. (연속 상승 중에는 고가 알림이 거의 없다 — 의도.)
- 화면용 `trend` 스냅샷(상태·마지막 알린 방향·p10·thr·VWAP 대비·시가 대비·거래 배수·상태 시작 시각)을 `/api/monitor/watchlist`의 항목별 `trend`로 내려준다(13봉 미만이면 null).
- **재시작 안전**: 추세 상태가 없는 첫 평가(재시작·신규·날짜 전환)는 오늘 봉 전체를 조용히 리플레이해 '마지막 알린 방향'만 복원하고 알림을 내지 않는다. AlertEvent로 복원한 값(`trend_alerted`)이 있으면 그것이 우선한다. 이후 `bar_last`보다 새 봉만 판정한다. 재시작 공백 동안 지나간 전환은 알리지 않는다(알려진 한계).

**같은 시점 묶음(`bundle_alerts`, `watch_monitor.run_watch_tick`)**: 한 틱의 같은 종목 알림(시세·1분봉·보유)은 AlertEvent 1행·텔레그램 1통. 대표 종류(`kind`) 우선순위: 보유 > 목표가 > 추세 전환 > 급등/급락 > 오늘 고가/저가 > 52주 > 상·하한가 근접(내 돈·내가 정한 선이 먼저). 머리글 "이모지 종목 · 항목1 & 항목2", 이어서 대표 항목 본문과 나머지 항목(이모지 접두). 한 건짜리 시세·보유 알림은 기존 형식 그대로. `detail`은 `{"headline": true, "items": [항목별 detail+kind]}`이고 `rebuild_state_from_events`가 항목마다 하루 1회 플래그·쿨다운·추세 방향·고가/저가 시각을 복원한다. 텔레그램은 `telegram_text(..., headline=True)`로 첫 줄에만 "· 모니터"를 붙인다(직접 매매는 기존 형식).

**폐지**: `volume_spike`·`ma_golden`·`ma_dead`·`fast_move`는 더 발생하지 않는다(라벨·이모지는 과거 행 표시용 `RETIRED_KINDS`로 유지). 5분 열(`change_5m_pct`)은 화면용으로 계속 계산한다.

**이모지(활성 종류끼리 서로 다름)**: 🚀 상승 전환 · 🔥 급등 · 🌟 오늘 고가 · 🎉 보유 이익 · 👍 직접 매수 · 🏆 52주 신고가 / 💥 하락 전환 · 🚨 급락 · 💀 오늘 저가 · ⚠️ 보유 손실 · ☠️ 52주 신저가 / 중립 ⬆️⬇️ 목표가 · 📢 상·하한가 근접 · 💵 직접 매도 · ❌ 실패. 폐지 종류: 📊 ✨ 🌧️ ⚡.

**화면(`MonitorPage.jsx`)**: 알림함은 접힌 줄에 머리글(첫 줄)만, 펼치면 전체 줄(`white-space: pre-line`). 관심 종목의 "1분봉" 열을 "추세"로 바꿔 "상승 13:29~ · 10분 +0.55%"(방향색은 상승/하락 글자만) + 회색 "VWAP +1.2% · 거래 1.3배"를 보인다. 390px 카드에서는 추세 칸이 한 줄 전체를 쓴다. 하단 규칙 문구를 새 규칙으로 다시 썼다.

**프로토타입 건수(12-03 09:00~14:30)**: 삼성전자 9·SK하이닉스 11·알테오젠 5건(고가 30분 묶음 적용 전). 구현 후 15:00까지 실제 봉을 새 코드 경로로 재생하면 삼성전자 9건(추세 6+고가 3)·SK하이닉스 9건(추세 6+고가 3)·알테오젠 5건(추세 5). 기존 방식은 같은 종목에서 거래량 급증·교차가 수십 건이었다.

**테스트(scratch DB, 가짜는 키움·시계·텔레그램뿐)**: `test_watch_trend.py` 25건(2봉 확인, 보합 거친 같은 방향 재진입 침묵·반대 방향 알림, 변동성 큰 시계열에서 적응형 임계값이 고정 0.3%보다 적게 울림, 고가 30분 침묵·경계·구간 카운터가 다음 추세 문구에 등장, 완성 봉·오늘 봉 가드, 콜드스타트 리플레이 무폭주, 이벤트 복원 우선, 문구 필드, 폐지 종류 미발생, 묶음 우선순위·줄 구성·항목별 복원), `test_watch_bundle.py`(재현: 같은 종목·같은 틱 목표가+급등 → 수정 전 2행·2통으로 실패, 수정 후 1행·1통 / 다른 종목은 분리), `test_watch_stage2_collector.py`(추세 알림 저장·재시작 후 무알림, 시세+1분봉 묶음, 묶음 행 재시작 복원, 어제 봉·13봉 미만, 라운드로빈·틱당 ka10080 ≤4종목 불변), `test_alert_telegram_text.py`(활성 종류 이모지 중복 없음), `test_monitor_router.py`(trend 필드).
**라이브 확인(15:00 KST)**: 리로드 후 틱 오류 없음, `/api/monitor/watchlist`에 세 종목 추세 스냅샷 표시, 리로드 후 8분간 새 AlertEvent 0건(폭주 없음).
- **메인 검증(2026-12-03 15:10)**: 임시 DB에서 관련 567건 통과(실패 1건은 기존 `test_get_state_default_is_disabled_idle`). 실서버 tick 오류 없음, 세 종목 모두 `trend` 스냅샷이 나왔고, 리로드 후 알림이 몰려나오지 않았다. 화면에서는 추세 칸이 넓어져 데스크톱 목록의 목표가·삭제 버튼이 잘린 문제를 발견했다(목록 내용 폭 888px < 열 최소 합 954px). 열 폭(`minmax(100px,1fr) 80 64 60 60 56 minmax(140,176) 200 56`)과 목표가 입력 70px로 맞춰 1280·1024에서 버튼 오른쪽 여백 17px로 잘림이 없어졌다. light/dark × 390/1280에서 오류·가로 넘침 없음. 장중 실제 신규 추세 알림·텔레그램 묶음 전송은 아직 관찰 못 함 → 2026-12-04 장중 확인.


### Phase 5.146 — 외부 조언 검토 반영 + 검증 기간 1주 고정 매매 (2026-12-03 사용자 결정)

**외부 조언 요약과 판단**: 사용자가 5.140 브리핑을 외부에 보내 받은 조언을 메인이 검토했다.
- 데이터로 확인한 사실
  - 0167A0은 10종목 ETF다(TOP2 약 54%). 브리핑의 "2종목 ETF"는 오류였고, 5.140 (4)를 정정했다.
  - 백테스트는 신호 봉 종가 체결을 가정하고, 비용 0.1%를 왕복 1회로만 뺐다(호가 스프레드는 별도 반영 안 함) → 낙관적이다.
- 수용
  - 주문 금액과 손절 폭이 맞지 않는다. 100만원 × −1.5%는 1회 1.5만원 손실이다. 계좌 0.5% 위험 기준이면 약 33만원이 적정하다.
  - 당일 매매와 오버나잇을 별도 전략으로 나누고, 오버나잇은 갭 기준 한도를 둔다.
  - 백테스트 엔진에 다음 시점 매도1호가 체결, 스프레드, 기대값·MAE/MFE·장세별 집계를 더한다.
  - 수급 반전 청산은 시장 전체 부호 대신 구성종목 가중 수급을 쓰고, 가격 약세와 동시에 날 때만 청산하는 보조 필터로 바꾼다.
  - 하루 신규 매수 2회, 연속 손절 2회면 중단, 일 손실 1% 한도를 둔다.
  - VWAP 눌림목·돌파 진입을 비교군으로 둔다.
- 유보
  - 64거래일이라 50/25/25 분할 검증은 표본이 부족하다 → 069500 1분봉 교차 검증으로 보완한다.
  - 같은 시간대 상대 거래량과 iNAV 괴리는 데이터가 필요해 후순위로 둔다.
  - 조건을 한꺼번에 추가하지 않는다(과최적화).

**사용자 결정**: 검증하는 동안 자동매매를 1주 고정으로 운용하고, 검증을 마친 뒤 100만원 한도를 적용한다. 1주 고정 모드(`order_fixed_qty`) 구현은 아래에 기록한다.

**검증 순서(계획)**
1. 오버나잇 v1 분석: 15:20 매수 → 익일 시가/09:30/15:10 청산을 비교하고, 종가 위치·VWAP 조건별 집계, 갭 하락 빈도, MAE를 본다.
2. 백테스트 엔진 보강.
3. 당일 매매 v2 비교(현행 / VWAP 눌림목 / VWAP 돌파, 069500 교차).
4. 위험 관리 장치 반영.
5. 구성종목 가중 수급 데이터 커버리지를 확인한다.

**1주 고정 모드 구현(5.146)**: `AutoTradeState.order_fixed_qty`(nullable, Alembic `c5146e7a1b30`)를 추가했다.
- NULL이면 기존 금액 모드(5.142)이고, 1~1000이면 금액 설정을 무시하고 N주만 산다.
- 수량은 순수 함수 `size_auto_order`가 정하고, 자동 진입과 `/manual-buy`가 같이 쓴다. 고정 모드 수량은 min(고정 주수, 주문캡·누적예산·주문가능금액으로 산출한 수량)이라 현금과 하드 캡이 그대로 적용되고, 1주 값이 모자라면 0주로 차단된다.
- `PUT /api/auto-trade/order-amount`가 `fixed_qty`를 받는다. 키가 없으면 유지, null이면 금액 모드로 복귀, 범위 밖이면 400이다. 모드 변경은 `settings_change`로 기록하고, 킬스위치·status·포지션은 건드리지 않는다. `/state` target에 `order_fixed_qty`·`order_mode`를 추가했다.
- 직접 매매의 자동매매 예약금은 고정 모드에서 "고정 주수 × 0167A0 최근 종가"다.
- UI `OrderAmountPanel`에 모드 표시, "1주 고정"·"금액 모드로(100만원)" 버튼과 확인창을 넣었다.
- 테스트 `test_auto_trade_fixed_qty.py`는 구현 전 7건 실패(75주 주문)를 확인한 뒤 15건 통과했다. 관련 545건 통과(기존 실패 1건 제외).

**실설정 적용**: 2026-12-03 15:39 사용자 요청으로 `fixed_qty=1`을 적용했다(로그 "금액 1,000,000원 → 1주 고정"). 킬스위치는 켜짐·idle 그대로다. 직접 매매 가용 현금은 988,428원(자동매매 예약금 13,700원)이 됐다. **되돌리기**: 검증이 끝나면 매매 탭 "금액 모드로 (100만원)"을 누른다(사용자 결정).

### Phase 5.147 — 오버나잇 v1 분석 (조사 기록, 2026-12-03, 코드 변경 없음)
**방법**: 1분봉으로 "15:19 봉 종가(동시호가 전) 매수 → 익일 시가 / 09:30 / 15:10 청산"을 매일 계산했다. 비용은 왕복 0.1%를 뺐다. 대상은 0167A0 63일(08-24~12-01)과 교차 검증용 069500 112일(06-19~12-02)이다. 스크립트는 세션 스크래치(`overnight/run.py`)라 저장소에 넣지 않았다.

**결과**
- **조건 없이 매일 넘기면 손해다.**
  - 0167A0: 시가 청산 평균 −0.39%(누적 −25%), 09:30 청산 −0.09%, 15:10 청산 −0.51%.
  - 069500: 시가 0.00%, 09:30 +0.01%, 15:10 −0.52%(누적 −51%).
- **갭 위험이 크다.**
  - 0167A0은 63일 중 22일이 −1% 이하, 15일이 −2% 이하로 갭이 났다. 최악은 11-05→11-06 −13.9%였다(같은 날 코스피 −6%, 069500 −8.8%로 데이터 이상이 아닌 실제 급락).
  - 보유 중 최대 역행(MAE)은 평균 −2.6%다.
- **익일 15:10까지 들고 가면 두 ETF 모두 가장 나쁘다.** 오버나잇 수익이 있다면 갭·장 초반 구간에 있다.
- **필터 결과는 두 ETF에서 일관되지 않는다.**
  - "당일 시가 대비 상승"은 0167A0에서 n=29, 09:30 청산 평균 +1.05%·승률 62%였지만, 069500에서는 +0.08%로 약했다.
  - "VWAP 위 마감"은 069500에서 +0.19~0.20%였지만 0167A0에서는 마이너스였다.
  - "고가 −0.5% 이내 + VWAP 위 + 3일 모멘텀"은 0167A0 n=11, 09:30 +0.84%로 표본이 너무 작다.

**판단**
- 독립 오버나잇 전략은 채택하지 않는다(견고한 엣지가 없다). 다중 비교·작은 표본이라 0167A0 "당일 상승" 결과는 우연일 수 있다.
- 지금 엔진의 오버나잇 보유는 갭 위험이 실재하므로, 남긴다면 "익일 09:30까지 청산"과 별도 한도가 필요하다.

**후보(사용자 결정 필요, 실거래 규칙)**
- (a) 검증 기간에는 오버나잇 보유를 끄고 15:10 전량 청산한다.
- (b) 오버나잇 포지션을 익일 09:30에 강제 청산한다.
- (c) "당일 상승 + 15:19 매수 → 익일 09:30 청산"을 주문 없이 섀도 기록으로 전진 검증한다.

**추가 분석(5.147) — 그날 투자자 수급·장세가 오버나잇 결과를 가르는가** (사용자 질문 "상승장/하락장, 전일 개인·기관·외인 수급을 보고 오버나잇 판단")
- **코스피 지수 799일(2023-08~2026-12, 종가 → 익일 시가 갭, 비용 미반영)**
  - 전체 갭 평균 +0.16%(t=3.3)로, 지수 자체에 오버나잇 상승 경향이 있다.
  - 외국인 현물+선물 동반 매수: +0.22%, 갭 −1% 이하 비율 8%, 익일 종가 +0.34%.
  - 동반 매도: +0.09%, 갭 −1% 이하 16%, 익일 종가 −0.17%.
  - 갭 평균 차이는 작지만 **급락 갭 빈도는 절반**이다.
  - 앞 절반 기간(2023~2025 초)에는 차이가 거의 없고(−0.00% vs +0.07%), 뒤 절반에 집중된다 → 최근 장세 의존.
  - 20일선 기준 상승장/하락장 구분은 효과가 없었다.
- **0167A0 58일(15:19 매수 → 익일 시가, 비용 0.1%)**
  - 외국인 현물 순매수 n=20: 갭 +0.77%(승률 60%, 갭 −1% 이하 20%). 순매도 n=38: −0.77%(34%, 42%).
  - 외국인 현물+선물 동반 매수 n=13: +1.30%(77%). 동반 매도 n=15: −1.00%(20%, 갭 −1% 이하 47%).
  - 표본은 작지만 지수와 방향이 같다.
- **실시간 적용 가능성**: 판단 시각(15:10) 장중 값과 확정값의 부호 일치율은 외국인 현물 85/89일(96%), 외국인 선물 61/89일(69%)이다. 현물은 15:10 값으로 쓸 수 있고, 선물은 신뢰도가 낮다.
- **후보(사용자 결정)**: 오버나잇 조건의 "코스닥 외국인 연속 매도 아님"을 "15:10 코스피 외국인 현물 장중 누적 순매수 > 0"으로 바꾸거나 추가한다(실거래 규칙 변경). 섀도 기록으로 먼저 확인하는 것도 가능하다.

### Phase 5.148 — '오늘 무조건 오버나잇' 옵션 + 오버나잇 수급 조건 교체 (2026-12-03 사용자 결정, 실거래 규칙 변경)

**① 오늘 무조건 오버나잇**
- 사용자 요청: "무조건 오버나잇 옵션, 대신 다음날 풀려야".
- `AutoTradeState.overnight_force_date`(Date, Alembic `d5147f2b8a41`)를 추가했다.
- 켜진 날(KST)에는 15:10~15:30 EOD 강제청산과 동시호가 대기매도만 건너뛴다(`_check_forced_exits`, 순수 함수 `force_overnight_active`). 하루 1회 `eod_hold_forced` 로그에 원래 판정을 남긴다.
- 손절(60초·30초 실시간)·트레일·수급반전 청산은 그대로 작동한다.
- 날짜가 지나면 자동으로 비활성화되고, 다음 날 첫 평가에서 NULL로 정리하며 `settings_change`("자동 해제")를 남긴다.
- `PUT /api/auto-trade/overnight-force {enabled}`: KRX 거래일 15:30 전에만 켤 수 있고(그 외 409), 끄기는 언제든 된다. 킬스위치·status·포지션은 건드리지 않는다.
- 매매 탭 토글은 갭 위험 확인창과 주황 배지 "오늘(MM/DD)만 · 내일 자동 해제"를 둔다.
- 테스트 `test_auto_trade_overnight_force.py` 17건은 수정 전 실패하고 수정 후 통과한다.
- 메인 확인: 켜짐/꺼짐 × light/dark × 390/1280 화면(상태 응답 가로채기)에서 오류·가로 넘침 없음.

**② 오버나잇 수급 조건 교체**
- 사용자 결정 "바꿔", 근거는 5.147 추가 분석이다.
- `evaluate_eod_forced_exit`의 조건 c를 "코스닥 외국인 confirmed_streak ≥ 0"에서 "15:10 코스피 외국인 현물 장중 누적 순매수 > 0"(`kospi_foreign_spot_positive`)으로 바꿨다.
- 호출부는 `intraday_snapshot.get_flow_series`의 kospi/외국인 마지막 값을 쓴다. 값이 없거나 조회에 실패하면 False(청산)다. 나머지 조건(평가손익>0, trailing, 리스크 경보 없음)은 그대로다.
- 재현 테스트 3건은 수정 전 실패하고 수정 후 통과한다.
  - 코스닥 연속 매도여도 코스피 외국인이 순매수면 보유한다.
  - 코스닥이 매수 중이어도 코스피 외국인이 순매도면 청산한다.
  - 데이터가 없으면 청산한다.
- 기존 EOD 테스트·규칙 테스트를 새 조건으로 갱신했다. 매매 탭 규칙 설명 문구도 바꿨다.
- 관련 667건 통과(기존 실패 1건 `test_get_state_default_is_disabled_idle` 제외).

**후속**: 다음 거래일부터 15:10 판정 로그에 새 조건 사유가 남는지 확인한다(2026-12-04).

### Phase 5.149 — 매매 탭 재구성: ① 자동매매 / ② 수동매매(+매수 환경 체크리스트) / ③ 기록·성적 (2026-12-04 사용자 요청)

**요청과 비판 검토 결과(사용자 합의)**
- 요청: 자동·수동·모니터 선택 매매가 중복되고 의미 없이 나뉘어 있다. 상단은 자동매매가 무엇을 노리고 감지 중인지만, 나머지는 수동매매로. 기록은 자동/수동이 잘 구분되고 성적이 있어야 한다. 수동매매 전에 지금 사기 좋은지 점수를 보여달라.
- 자동매매 대상 종목 입력은 **보류**(0167A0 고정 유지). 이유: 손절·트레일·수급 반전·15:10 오버나잇 조건이 모두 0167A0 데이터로 맞춰져 있고, 코스닥 종목이면 코스피 외국인 조건과 맞지 않으며, 진입 신호 엣지도 미확인이다. 나중에 백테스트 후보 종목으로만 고르게 하는 방식으로 재검토한다.
- 매수 적기 **총점은 만들지 않음**. 이유: 가중치 근거 없음, 시장 지표들이 함께 움직여 같은 신호를 중복 계산, 높은 점수 = 이미 오른 상태라 추격 매수를 부추김. 대신 항목별 신호등만 보여주고 주문 시점 값을 저장해 나중에 검증한다.

**① 자동매매** — 스위치·대상(0167A0)·진입 조건 감시·포지션·매도 규칙 한 줄. 수량/금액·오늘 무조건 오버나잇·오늘 요약은 '설정' 접이식으로. 0167A0 수동 매수 박스는 ②로 이동.

**② 수동매매** — 종목 목록 = 모니터 관심 종목 + 자동매매 대상(0167A0).
- 0167A0은 기존 자동매매 수동매수 경로(`POST /api/auto-trade/manual-buy`, 엔진 주문 수량 설정 적용)로 주문하고 포지션은 ①이 관리한다. 엔진 보유·주문 진행 중이면 목록에서 비활성.
- 다른 종목은 기존 직접매매 경로 그대로(스위치·한도·미리보기→주문).
- **매수 환경 체크리스트**(`quant/buy_checklist.py`, `GET /api/trade-checklist/{code}`, `BuyChecklist.jsx`): 시장 분위기(그 종목 시장의 등락 비율 + 외국인·기관 장중 누적·기울기를 한 항목으로) · 지수 흐름(`index_intraday_bar` 코스피 001/코스닥 101) · 종목 오늘 추세 · VWAP 대비(+2% 초과는 추격 주의) · 거래 활발도 · 당일 고가 근처(추격 주의) · 시간대. 🟢/🟡/🔴/회색(확인 불가), "참고용 · 수익 연관성 검증 안 됨". 임계값은 임의값(모듈 상단 상수).
- 장 밖에는 등락 종목수 캐시가 전 거래일 값이라 제외한다(메인 확인 중 발견: 03:20에 전일 732/147 표시. 재현 테스트 `test_market_closed_breadth_is_excluded` 수정 전 실패→후 통과).
- **주문 시점 기록**: `buy_checklist_snapshot`(Alembic `e5149b3c7d10`, source `direct`|`auto_manual`, ref_id, items JSONB). 직접매매 체결(full/partial)·자동매매 수동매수 성공 후 백그라운드로 기록, 실패·타임아웃(8초)은 주문에 영향 없음.

**③ 기록·성적** (`quant/trade_records.py`, `GET /api/trade-records?scope=all|auto|manual`, `TradeRecordsPanel.jsx`, 읽기 전용)
- 자동 = 엔진 auto 진입, 수동 = 엔진 manual 진입 + 직접매매 포지션. 짝짓기는 `summarize_by_entry_source` 재사용(거래 수가 `/api/auto-trade/performance`와 항상 일치).
- 손익은 (매도가 − 매수가) × 수량 추정(수수료·세금 미반영, 키움 실현손익과 다를 수 있음 표기). 20건 미만은 '표본 부족' 배지.
- 운영 DB 대조(2026-12-04): 자동 63건 승률 47.62% 누적 −21,185원 · 수동 66건 46.97% −1,405원 · 합 129건 −22,590원. 손실 대부분은 금액 모드 기간 12-02(75주 −13,125원)·12-03(71주 −8,875원) 두 건.

**후속**
- 2026-12-07(월) 장중: 체크리스트 7개 항목이 실데이터로 판정되는지(장 밖엔 대부분 '확인 불가'), 코스닥 종목 1개 포함 확인.
- 체크리스트 기록이 30건 이상 쌓이면 항목별 신호와 이후 30분 수익률 관계를 비교해 총점화 여부 결정.

### Phase 5.150 — 매매 탭 UI 통일 + 자동/수동 출처 색 + 엔진 규칙을 ①로 (2026-12-04 사용자 지적)
- 지적: 카드 안/밖이 섞여 있고 접기 모양이 세 종류(쉐브론·네이티브 details·회색 헤더). '전략 규칙 상세'가 ④에 묻혀 있고 ①의 매도 규칙과 중복.
- 섹션 = 카드 하나(`TradeSection.jsx` `SectionCard`): ① 자동매매 / ② 수동매매 / ③ 기록·성적 / ④ 엔진 기록·설정. 헤더(제목 + 출처 배지 + 스위치/칩) → 핵심 한 줄 → 구분선 그룹. 카드 밖 문장·카드 안 박스 중첩 제거. 접기는 `Collapsible` 하나(매매 탭 네이티브 details 0개), 접힌 요약은 펼치지 않고 판단에 필요한 것(설정=수량·오버나잇, 규칙=진입·손절·트레일 한 줄, 체크리스트=신호등 개수+주의 항목, 주문 기록=오늘 건수+마지막 건, 거래 내역=최근 1건).
- 출처 색: 자동=보라(`--src-auto-*`), 수동=청록(`--src-manual-*`), 분류 전용(DESIGN.md 색 의미 규칙에 추가). 대비 라이트 5.99/5.26, 다크 6.33/6.77.
- 디자인 시스템 위반 수정: 매수/매도 버튼에 `--up/--down` 배경(`.at-btn-buy/sell`) → btn-primary/secondary, 레버리지·인버스 배지 방향색 → 중립, 영역당 btn-primary 1개, 매매 탭 배지 10px → 12px, 낱개 박스 → 구분선 리스트, 최대 손실에 ▼ 병기.
- 엔진 규칙: 프론트 하드코딩 표(`buildStrategyRules`) 삭제. 백엔드 `engine_rule_rows()`가 `auto_trade_rules.py` 상수로 문구를 만들어 state에 `rule_rows`/`rule_summary`로 내려주고 ①의 '규칙' 접이식 하나로 표시(상수 변경 시 화면 자동 반영, 테스트 2건).
- ①의 '오늘 일지'와 ④ 일지가 같은 요약으로 중복 → ④는 '전체 매매일지(날짜별 조회)'로 역할 구분.
- 확인 못 함: 보유 포지션이 있는 ① 화면(평가손익·지금 매도·수동 진입 청록 배지) — 다음 진입 시 확인(2026-12-07~).

## Phase 5.151 — 수동매매 '최대 매수'·초과 입력 자동 맞춤·사용자 조절 한도 (2026-12-04)

- **요청(명시적 실거래 규칙 변경 승인)**: "남은 예수금 전체로 매수하기는 없나? 금액을 over 하면 알아서 max로 맞춰줬으면. 수동매매 max는 아무리 예수금이 많아도 100만원 이상 안 되게. 맨 아래 설정에서 조절." 대상은 직접 매매(② 수동매매)만. 자동매매(0167A0)·킬스위치·`auto_trade_rules.py`·`auto_trader.py`는 변경 없음.
- **규칙**
  - `DirectTradeState.max_order_krw`/`daily_buy_krw`(NULL이면 기본 30만/100만). 절대 상한 `DIRECT_HARD_CAP_KRW`=100만원은 설정과 별개로 판정마다 다시 적용(DB에 초과값이 있어도 `get_limits`가 깎고, 최종 notional도 재검사 + 키움 하드캡). 1건 하한 1만원, 1건 ≤ 하루 ≤ 100만.
  - `PUT /api/direct-trade/limits`: 검증 실패 400, 성공 시 직접매매 로그(`limits`)에 기록. 스위치·포지션 불변.
  - `/state` limits에 `hard_cap`·`min_order`·`max_buy_krw`=min(쓸 수 있는 돈, 1건, 오늘 남은 한도, 하드캡)(돈 조회 실패 시 null).
  - 매수 `max:true`(qty·amount와 배타): 위 최소값으로 수량 계산. 입력 qty/amount가 한도·쓸 수 있는 돈을 넘으면 거부 대신 허용 최대 수량으로 줄이고 미리보기에 `adjusted{requested_*, qty, notional, limited_by, text}`. 0주가 되는 경우만 400(묶은 한도 이유 표기). 확정 요청은 프론트가 미리보기의 qty를 그대로 보낸다(가격이 바뀌어도 미리보기보다 커지지 않음).
  - 예: 금액 50만원 입력, 1주 1.4만원 → "1건 한도 30만원에 맞춰 21주(294,000원)". 최대: 쓸 수 있는 돈 15만원이면 15주(cash).
- **프론트**: ② 수량/금액 칩 옆 `최대` 칩(입력칸 대신 "최대 약 N원"), 입력 아래 "최대 N원" 보조줄, 확인창 주황 '입력 → 맞춤' 줄. ④ 맨 아래 Collapsible '수동매매 한도'(프리셋 10/30/50/100만 + 직접 입력 + 저장).
- **마이그레이션**: `a5151c0d9e21`(down e5149b3c7d10), 운영 DB 적용·확인함. backend 컨테이너만 재시작(worker는 재시작 안 함: 매수 판정은 backend 경로이고 worker는 청산 감시만 하므로 기존 동작 유지, 다음 재시작 때 새 모델 반영).
- **테스트**: `test_direct_trade.py` 갱신(한도 초과 거부 → 자동 맞춤, 0주 거부·하드캡·중복 보유 거부 유지) + 신규(최대 매수가 묶이는 3경우, qty/amount 맞춤·limited_by, 설정 반영·검증 거부 6종·422, NULL 기본값, 하드캡 이중 방어). 스크래치 DB 전체 스위트 1885 통과, 6 실패는 알려진 기존 실패. 수정 전 코드에서의 실패 출력은 확보하지 못함(신규 기능이라 엔드포인트·컬럼이 없어 당연히 실패하는 구조).
- **확인 못 한 것**: 실제 키움으로 최대 매수 주문을 내 보지 않음(실주문 금지). 확인창 adjusted 안내는 Playwright route로 가짜 응답을 주입해 확인. 장중 실데이터로 `max_buy_krw` 변화는 미확인(스위치 꺼짐·장외).

## Phase 5.152 — 수동매매에서 0167A0도 수량/금액/최대를 정해서 산다 (자동매매 진입만 엔진 설정대로)
사용자 요청(2026-12-04, 명시적 실거래 동작 변경 승인): "수동 매수에 금액 혹은 매수 갯수를 정할 수 있어야 해. 자동만 정해진 대로 가고."

- **백엔드**: `POST /api/auto-trade/manual-buy` 바디에 선택 필드 `qty`·`amount`·`max`(셋 중 하나만, 위반 400)와 `preview` 추가. 아무 필드도 없으면 기존 동작(엔진 1회 매수 금액/수량 고정 설정) 그대로 — 하위호환. 자동 진입(`_handle_idle`)·킬스위치·`auto_trade_rules.py`는 건드리지 않음.
- **한도 맞춤 공용화**: `direct_trader`에서 순수 함수 `validate_size_choice`·`fit_buy_qty`·`zero_qty_message`·`adjusted_view`를 뽑아 직접 매매(`_plan_buy`)와 0167A0 수동이 같은 규칙·문구를 쓴다. 상한 후보: 절대 상한/키움 캡(`hard_cap`), 수동매매 1건 한도(`per_order`), 오늘 남은 수동 하루 한도(`daily`), 주문가능금액(`cash`). 넘으면 거부 대신 허용 최대로 줄이고(`adjusted.limited_by`·text), 0주면 어떤 한도 때문인지 400. **0167A0 수동은 엔진 슬롯 자체를 쓰므로 주문가능금액에서 '자동매매 몫'을 빼지 않는다**(직접 매매는 뺌).
- **오늘 수동 합계**: `used_today` 확장 = 직접 매매(buy_filled + opening) + 오늘 0167A0 `manual_entry` 로그의 `signal_snapshot.qty`(실제 체결 수량) × 주문가. 자동 `entry`는 제외. 직접 `/state`의 `remaining_today`·`max_buy_krw`가 이 합계를 쓰고, 0167A0용 `limits.max_buy_auto_krw`(자동매매 몫 미차감)를 추가.
- **미리보기**: `preview: true`면 주문·상태 변경 없이 `{qty, price(매도1호가), notional, adjusted, limits, remaining_today/after, rules_text, warnings}` 반환(규칙 주의는 409 대신 warnings로). 확정은 미리보기 수량 그대로 `qty`로 보낸다.
- **프론트**: ② 에서 0167A0 선택 시 직접 매매와 같은 수량/금액/최대 칩·입력·"최대 약 N원"·미리보기→확인창→주문. 안내 문구 "자동매매 수량 설정과 별개". 자동매매 엔진이 켜져 있고 보유 중이 아니어야 한다는 기존 조건은 유지하고 버튼 옆에 사유 표시.
- **마이그레이션**: 없음(컬럼·테이블 변경 없음).
- **테스트**: 신규 `tests/test_manual_buy_custom_size.py` 26건(qty/amount/max, 한도별 맞춤·0주 사유, 하드캡·키움 캡, 미리보기 place 호출 0, 하위호환, 두 경로 합계, 부분 체결). 수정 전 코드에서 21건 실패·5건(하위호환 등) 통과 확인. DB·한도·합계는 scratch DB 실제 행, 키움·시계만 가짜(AutoTradeState만 킬스위치 보호로 메모리 객체).
- **확인 못 한 것**: 실제 키움 주문(실주문 금지), 라이트/다크×390/1280 스크린샷(병합 후 확인 필요).

## Phase 5.153 — 자동매매 진입 조건 교체: 상승 전환 + VWAP 위 + 하루 2회 (2026-12-04, 실거래 규칙 변경 — 사용자 명시 승인 "어 수정해")

**요청·배경**
- 2026-12-04 실측: 아침부터 꾸준한 정배열 상승이면 MA20이 계산되는 09:20에 이미 MA5>MA20이라 골든크로스 '사건'이 없어 진입 0회. 모니터 알림('상승 전환')은 감지했는데 엔진은 반응하지 않았다.
- 승인 범위: **진입 판정만 교체**. 킬스위치(`AutoTradeState.enabled`)·청산 규칙(손절 −1.5%·+1% 후 고점 −0.5% 반납·EOD·수급반전)·dead cross 판정·수량(엔진 설정, 현재 1주 고정)·예산 가드·리스크 경보 차단·진입 시간 09:10~15:10은 그대로.

**백테스트 근거**(비용 포함·다음 봉 시가 체결, 평균 거래당 수익률, 0167A0 66일 / 069500·229200 각 114일)

| 진입 조건 | 0167A0 | 069500 | 229200 |
|---|---|---|---|
| A 현행(골든크로스+스파이크 3봉) | −0.24% | −0.22% | −0.36% |
| F+VWAP(모니터 상승 전환 + 종가>VWAP), 하루 2회 | +0.03% | −0.03% | −0.11% |

세 종목 모두 A보다 일관되게 덜 지지만 **엣지는 미확인**(0 근처). 이 교체는 '이기는 규칙'이 아니라 '교차 사건이 없어 반응 못 하던 결함 제거 + 덜 지는 쪽'이다. (백테스트 VWAP은 전형가 가중, 엔진은 `analyze_trend`의 종가 가중 VWAP이라 소수점 차이는 있을 수 있다.)

**새 조건**(`quant/auto_trade_rules.py` `trend_entry_signal`/`decide_trend_entry`, `collectors/auto_trader.py` 배선)
1. 상승 전환: `watch_alerts.analyze_trend`(모니터와 같은 함수, 재구현 없음)를 오늘 **완성 봉**(`completed_bars`, 진행 중 봉 제외)에 적용해 하루를 처음부터 재생한 확정 전환 중 `evaluate_bars`와 같은 '직전 확정 방향과 반대일 때만'(하루 시작 last_dir=None) 규칙의 상승 전환이 최근 `ENTRY_SIGNAL_LOOKBACK_BARS`(3)봉 안에 있으면 참. 무상태(매 평가 전체 재생)라 재시작에도 같은 결과.
2. VWAP 위: 마지막 완성 봉 종가 > 오늘 VWAP(`rows[-1].vwap_gap > 0`).
3. 하루 최대 2회: 오늘(KST) `AutoTradeLog.event_type='entry'`(자동) 건수 < `MAX_AUTO_ENTRIES_PER_DAY`(=2). `manual_entry`·`buy_unconfirmed`는 세지 않음. 막히면 `entry_blocked_limit` 로그를 하루 1회만(DB 기준 dedup). 추가 안전장치: 같은 전환(신호 봉 시각 ≤ 오늘 마지막 자동 진입 시각)으로는 되사지 않음(3봉 창 안에서 진입 직후 청산돼도 같은 신호로 재진입 방지 — 백테스트도 신호당 1회).
4. 진입 로그 reason에 근거 기록: `상승 전환 HH:MM(10분 변화 p10 x% >= 임계 y%) AND 종가 > VWAP(VWAP 대비 +z%), 오늘 자동 진입 n/2`. `signal_snapshot.trend_entry`에 같은 값(`signal_time`·`p10`·`thr`·`vwap_gap_pct`).
5. 골든크로스·스파이크는 진입에 더 안 씀(`golden_cross_recent`/`volume_spike_recent` 스냅샷 키·last_eval 키 삭제). `_golden_cross_in_lookback`/`evaluate_entry`/`decide_idle_action`은 기존 테스트 보존용으로 남기되 진입 경로에서 호출하지 않음. 스냅샷의 `ma_cross`·`volume_spike`는 청산·로깅용으로 유지.
- **화면**: `last_eval`에 `trend_up_recent`·`above_vwap`·`vwap_gap_pct`·`entries_today`·`max_entries_per_day`. EngineWatch = "상승 전환(최근 3분) 충족/미충족 · VWAP 위 충족/미충족(VWAP 대비 %) · 오늘 자동 진입 N/2"(기존 배지 시스템, 이모지 없음). 차단 라벨 `entry_blocked_limit`. 진입 근거 한 줄·일지 문구는 새 신호 반영(옛 로그의 골든크로스 표기도 계속 읽음). 엔진 규칙 요약(상수 기반): `진입 09:10~15:10 상승 전환+VWAP 위(하루 2회) · 손절 −1.5% · +1% 후 고점 −0.5% 반납 청산`.

**실데이터 교차 확인**(운영 DB `stock_intraday_bar` 0167A0, SELECT만): 11-24~12-03 8거래일을 1분씩 재생해(진행 중 봉 제외, 진입창 09:10~15:10) 엔진 신호 시각이 모니터 상승 전환 시각과 일치함을 확인. 예) 12-03 신호 09:17·10:25(첫 진입 09:18경), 12-02 09:13·10:44, 12-01 10:42·13:30, 11-26 09:13·13:38, 11-27 10:13·14:07. 모니터가 알린 전환(예: 12-03 09:17·10:25·11:48·13:29) 중 VWAP 아래(11:48 등)이거나 이미 하루 2회가 찬 시각만 진입에서 빠진다. 오늘(12-04) 데이터는 DB에 아직 없어 대조하지 못함.

**테스트**(스크래치 DB, 키움·호가·시계만 가짜 / 판정·DB 행은 실제)
- 재현: '아침부터 단조 상승 + 09:42 스파이크, MA 교차 사건 없음' 봉 → 신규 `test_steady_rise_day_enters_on_trend_up_old_rule_never_did`. **수정 전 코드에서 `assert 'none' == 'entry'` 실패**(구 규칙은 같은 봉에서 진입 0회), 수정 후 통과.
- 추가: VWAP 아래 미진입 / 하루 2회 후 3번째 차단·로그 1회 / 수동 진입은 안 셈 / 3봉보다 오래된 전환 미진입(09:45 진입·09:46 미진입 경계) / 진행 중 봉 제외(09:46 vs 09:47) / 하락 전환 뒤 상승 전환 재발 시 진입 / 같은 방향 재상승은 새 전환 아님 / 무상태 재생 동일 / 순수 규칙(`decide_trend_entry`) / 같은 전환 재진입 금지. 기존 골든크로스 전제 진입 테스트는 합성 상승 봉(`trend_up_bars`)으로 갱신(시간 가드 테스트는 평가 시각에 맞춘 봉, 의미 유지).
- 영향 시간대: 정규장 09:10~15:10(신호는 판정 최소 13봉이라 09:14 이후), 개장 직후·마감·장외는 기존 시간 가드 테스트(08:45·09:05·09:11·15:25·15:35·19:55).

**후속**
- **2026-12-07(월) 장중 첫 신호 확인**: 실제로 상승 전환 → 진입 로그(`entry`)가 남는지, reason 근거 값이 모니터 알림 시각과 맞는지, 하루 2회 차단 로그(`entry_blocked_limit`)가 1건만 남는지. 라이트/다크×390/1280 스크린샷도 그때(이번엔 Playwright 미설치 환경이라 화면 확인 못 함, 프론트 빌드만 통과).
- 매도 규칙(손절 −1.5%·+1%/−0.5% 트레일)을 새 진입 신호 기준으로 백테스트해 비교(진입만 바꿨고 청산은 그대로라 청산 최적성은 미검증).
- 엣지는 미확인이므로 성과(자동 진입 건수·거래당 수익)를 2주 단위로 재집계, 0에 못 미치면 재검토.
- 주의: worker 컨테이너(`stock-worker-1`)는 핫리로드가 없다. 반영 시 장중·18:00~21:40을 피해 `docker restart stock-worker-1` 후 진행 중 잡 확인(CLAUDE.md).

### Phase 5.154 — 진입·청산·시간대 전략 재설계 연구 (조사 기록, 2026-12-04, 코드 변경 없음)
- 계기: 5.153 적용 첫날 10:58 자동 진입(14,385원) — 전일 대비 +5.0%, 갭 +2.8%, 당일 범위 91% 위치. 사용자 "Room이 없었다", "시간대마다 전략을 바꿔야(오전 빠르게, 10시 이후 되돌림·전고점 재돌파, 오전 하락 후 반등은 시간 무관)".
- 데이터: stock_intraday_bar 1분봉 0167A0 60일·069500 107일·229200 108일(ETF만). 다음 봉 시가 체결, 왕복 0.03%+호가 5원 슬리피지. 워크포워드(앞 60% 설계/뒤 40% 검증, 세 종목 공통 파라미터), 115개 조합.
- **청산 그리드(103조합)**: 세 종목+전후반 모두 현행(−1.5%/+1%·0.5%/15:10)보다 나은 조합 0개. 트레일 제거는 세 종목 모두 악화, 손절 확대도 악화. → 청산 유지.
- **장중 구조**: 고가·저가는 개장 30분과 마감 쪽에 몰림. 일 고가가 10시 이후인 비율 44~57%. 오전 상승 스윙 뒤 38% 되돌림은 80~94%로 거의 항상, 그 뒤 고점 재돌파는 30~57%(종목별 편차). 10:00→15:10 평균은 세 종목 모두 음수.
- **여력 지표**: 고가 거리·상승률/ATR·갭 모두 이후 수익과 일관된 관계 없음(상승률/ATR>1.5 구간은 오히려 +, 단 12일). 여력 필터(7종)는 설계 구간에서만 좋고 검증에서 사라짐.
- **시간대 전략**: S1 오전 빠른 추세·S2 10시 이후 되돌림·S3 전고점 재돌파·S4 V자 반전·S5 시간대 라우터 모두 채택 기준(검증에서 2/3 종목 비용 후 양수+현행보다 나음+20건 이상) 미달. S2는 설계 1위였다가 검증에서 붕괴(과적합). 설계↔검증 성적 상관 음수.
- **결론**: 현행 F+VWAP 2회 유지, 청산 유지, 여력 필터 미도입. 엣지는 여전히 미확인 → 1주 검증 계속.
- **후속**: ① F+VWAP 11:00~13:00 진입만 설계·검증 둘 다 양수(+0.28/+0.32%, 44건, 사후 선택) — 2026-12-31 실거래 로그로 재확인. ② 개별 종목 1분봉 적재 확대(모니터 종목) 검토 — 표본 확대 없이는 추가 규칙 탐색 중단. ③ 실거래 자동 진입마다 진입 시각·여력·결과를 이 틀로 재집계.
- 스크립트: 세션 스크래치패드 wf/ (wf_lib.py, strat.py, stage1/2.py) — 재현 필요 시 PLAN 기준으로 다시 작성.

### Phase 5.155 — 모니터 관심 종목 1분봉 일별 적재 + 과거 소급 스크립트 (2026-12-04)

**배경**: 진입 전략 연구가 1분봉 표본 부족(ETF 3종목·60~108일)으로 막혔다. 모니터 관심 종목(`watch_item`, 최대 20개, 현재 005930·000660·196170)의 1분봉을 매일 `stock_intraday_bar`에 쌓는다.

**대상·방식**: `collectors/watch_minute_bars.py`(REGISTRY `watch_minute_bars`). `watch_item` 전 종목에서 중복 제거 + 기존 잡 담당 코드(0167A0=`stock_intraday_history`, 069500·229200=`market_minute_bars`) 제외. 새 TR 로직 없이 `market_minute_bars._collect_one`(ka10080 + `parse_all_days` + upsert) 재사용 — 한 콜 900행(약 2.4거래일, 하루 382봉 09:00~15:35, KRX 정규장 기준)이라 첫 페이지에 그날 전체가 들어온다. 신규 종목·공백이면 `cont-yn`/`next-key`로 최대 5페이지(약 12거래일) 자동 소급, DB 최신 일자에 닿으면 1페이지로 종료. 종목 간 간격은 `KiwoomClient` TR별 토큰버킷(1 req/s)이 보장. 종목별 try/except + rollback으로 실패 격리, `stocks` 마스터에 없는 코드는 FK 때문에 건너뛰고 경고 로그 + collect_log 메시지. 휴장일(`is_krx_closed`)엔 키움 호출 없이 0행.

**시점·충돌 검토**: 평일 15:50 + 16:20(보정) 전용 크론, `run_job`으로 collect_log 기록, 18:00 본배치 제외(`_EXCLUDED_FROM_DAILY_BATCH`). 15:35 마감 봉 이후이고 `market_minute_bars` 마지막 실행(15:40, 1페이지 4콜) 뒤라 키움 TR 경합이 없다. 18:00~18:15 본배치·20:00~21:40(accumulation_screener·flow_rank)·20:05 nxt_minute_bars와 시간이 겹치지 않는다. 소요는 종목당 1~5콜(1 req/s) — 20종목이어도 1분 안팎(신규 종목 소급 시 최대 ~100초).

**freshness**: `Dataset("watch_minute_bars", ..., ready_after=16:00, job="watch_minute_bars")` 등록(15:50 크론 직후부터 오늘 봉 기대). 테스트 `test_freshness.py::test_watch_minute_bars_ready_after_1550_cron`(장중 9:30·15:55·16:00·18:05·주말).

**과거 소급**: 가능. ka10080 연속조회로 한 페이지(≈2.4거래일)씩 거슬러 올라가며, 069500은 `market_minute_bars` 최초 백필(40페이지 상한)로 2026-06-19(115거래일)까지 실제 도달했다 — 키움의 실제 하한은 이 상한에 막혀 아직 모른다. `scripts/backfill_watch_minute_bars.py`(`--codes`·`--days`(기본 120)·`--dry-run`, 멱등 upsert, 1 req/s). **실행은 하지 않음(장 마감 후 메인이 실행)**; 키움이 더 안 주면 거기서 멈추고 도달 일자를 출력한다.

**저장 규모**: 종목당 하루 ~382행 -> 3종목 약 1,150행/일(연 28만), 최대 20종목 약 7,640행/일(연 190만). 120일 소급 시 종목당 약 4.6만행.

**테스트**(`tests/test_watch_minute_bars.py`, 키움(FakeClient)·시계(target_date)만 가짜, DB는 실제 행): 대상 선정(제외 코드·마스터 없음) / 여러 종목 upsert + 한 종목 실패 격리 + 멱등(값 갱신, 행 수 불변) / 휴장일 0행·키움 미호출 / 신규 종목 연속조회·기존 일자에서 중단 / `backfill_code` 드라이런·since 필터·재실행 멱등·max_pages. 신규 기능이라 수정 전 코드에선 모듈 부재로 ImportError(재현 대상 버그 없음). 전체 스위트: 5 failed(알려진 기존 실패 5건: auto_trade_router default state, basis_live closed, program_live after_2005, freshness value_rank 2) + 2 setup error(간헐), 나머지 1928 통과.

**후속**
- 병합 후 `docker restart stock-worker-1`(장중·18:00~21:40 회피, 진행 중 잡 확인) — 크론 등록은 재시작해야 반영.
- **실행 결과(2026-12-04 15:52, 메인)**: 워커 재시작 후 15:50 크론 첫 실행 ok(신규 종목이라 5페이지 자동 소급, 13,500행). 드라이런에서 개별주는 넥스트레이드 봉(09:00~19:59, 하루 평균 450~468봉)까지 내려와 한 페이지가 약 1.9일분이라 40페이지 상한으로 61~67일에 그침 -> `--days 240`(76페이지)로 실제 소급: 005930·000660 2026-05-04~12-04 146거래일, 196170 2026-04-23~ 152거래일(각 68,400행). 76페이지 상한에 닿아 멈춘 것이라 키움 하한은 여전히 미확인. **분석 시 개별주는 09:00~15:30 정규장 봉만 걸러 써야 한다**(ETF 3종목과 달리 장후 NXT 봉 포함).
- 2026-12-07(월) 16:00 이후 `collect_log.watch_minute_bars` ok + 종목별 정규장 382봉(NXT 포함 시 ~460봉) 확인(freshness 감시 항목 `watch_minute_bars`).
- 표본이 쌓이면(소급 포함) 진입 전략(상승 전환+VWAP) 종목별 백테스트 재실행.

### Phase 5.156 — 개인 순매수 쏠림으로 당일 매매 신호를 찾을 수 있나 (조사 기록, 2026-12-04, 코드 변경 없음)
- 질문: "개인들이 많이 사는 종목·ETF로 당일 매매에 쓸 수 있을까".
- 데이터: stock_flow 179거래일(개인·외국인·기관계), stock_ohlcv 일봉이 있는 약 1,100종목 → 하루 거래대금 상위 300 비ETF. ETF는 stock_flow에 119개뿐이고 주요 ETF(069500·122630·114800 등) 수급 행이 없어 ETF 분석 불가.
- 결과(다음날 시가→종가, 분위 D10−D1): 개인 −0.41%(t −3.3, 역방향)지만 외국인·당일 수익률 통제 시 t −1.5로 독립 신호 아님(외국인 효과의 거울상), 뒤 절반 t −1.0. 외국인 +0.62%(t 5.1)·통제 후에도 유의했으나 앞 절반 t 5.7 → 뒤 절반 t 1.65로 약화. 시장 평균 장중 수익이 −0.37%라 롱 단독은 비용(개별주 왕복 0.21%) 후 0 이하. 개인 2~3일 연속 쏠림은 다음날 갭 −0.25%(유의) 뒤 장중 반등(비유의). 시장 전체 개인 순매수·레버리지 쏠림과 다음날 지수: 관계 없음.
- 결론: 개인 쏠림은 당일 매매 신호로 쓰지 않음. 자동매매 진입 신호에 미반영.
- 장중 경로: 실제 동작 중인 stock_flow_scan(ka10059, 10분, 후보 200, ETF 제외)만 확인됨. ka10063 invsr 코드 매핑·ka10066 장중 갱신 여부는 미실측.
- 후속: ① 주요 ETF 20~30개 수급 수집 범위 확대 검토 ② 평일 장중 ka10066 갱신 여부 1회 실측 ③ 2027-01 말 같은 분석 재실행(외국인 신호 재확인).

### Phase 5.157 — 0167A0 수급 조건 오버나잇 백테스트 (조사 기록, 2026-12-07, 코드 변경 없음)
- 질문: "일 외국인 수급을 보고 종가 부근에 사서 익일 아침에 파는" 규칙이 비용 후에도 남는가 (5.147·5.148 후속).
- 방법: stock_intraday_bar 0167A0 62쌍(08-26~12-03; 0900 봉 없는 날 제외하면 60~62건), 069500 112일, 229200 114일. 15:10 신호 → 15:11 봉 시가 진입(E1), 15:19 시가(E2). 청산 D+1 09:00 시가/09:01 종가/09:05/09:30/10:00. 비용 0.03%+1틱x2(5원). 앞 60%(설계)/뒤 40%(검증). 라이브 신호는 intraday_sample 15:10:00 이전 마지막 표본(97일치).
- 라이브(15:10) vs 일 확정 외국인 현물 부호 일치 87/91(96%).
- 결과(09:00 시가 청산, 비용 후): 무조건 −0.17%(n=60). 외국인 현물>0(확정) +0.72%(n=22, 승64%, t=1.3; 설계 +0.73/검증 +0.71), 15:10 라이브 +0.74%(n=21). 현물&선물 동시 +1.18%(n=15, 설계 +1.74/검증 +0.34(n=6)). 선물 단독 +0.19%(검증 −0.09). 순매도일 −0.69%.
- 청산이 늦을수록 커진다: 09:01종가 +0.88, 09:05 +1.20, 09:30 +1.22, 10:00 +1.35%(순매수일).
- 위험: 순매수일에도 갭 −5.69%·−5.10% 있음. 누적 최대낙폭 −11.3%p, 상위 2건 제외 평균 +0.39%. 갭 −1% 이하 비율 전체 32%/순매수 14%/순매도 42%. 갭 이후 손절 불가. 1주 기준 순매수일 평균 +127원, 최악 −684원.
- 장기 일봉 근사(close→익일 open, 비용 후): 069500 순매수일 +0.68%(283일, 설계 +0.54/검증 +0.91), 순매도 −0.06%. 코스피 지수 순매수 +0.143%(823일; 설계 −0.002/검증 +0.397 → 최근 장세 의존). 0167A0 일봉 +1.56%(178일, 설계 +2.13/검증 +0.75), 삼전·하이닉스 +1.67%/+2.20%(166/134일; 설계≫검증). 229200은 약함. 일봉 근사와 1분봉은 겹치는 60일 평균 −0.071% vs −0.074%로 일치.
- 메인 대조(stock_ohlcv × market_flow 직접 쿼리, 비용 전): 0167A0 순매수일 갭 +1.65%(n=60)/순매도일 −0.30%(n=117); 08-26 이후 +0.98%(n=24)/−0.75%(n=43). 방향·크기 일치. 단 08-26 이후 순매도일에 갭 −13.91%가 일봉엔 있는데 1분봉 62쌍엔 빠져 있다(해당일 1분봉 결측 추정) — '무조건' 기준선은 실제보다 좋게 나왔을 수 있다(순매수 조건 결과엔 영향 없음).
- 순매수 크기 분위: 판단 불가(상위 1/3이 순매수일 전체와 동일, '큰 날' n=7). 069500 일봉에서 크기 필터 이득 없음.
- 한계: 0167A0 표본 60일 단일 장세, 조건·청산 조합 약 60개 다중 비교 미보정, 선물·종목 수급은 15:10 시점값 검증 불가(선물 장중 시계열 없음), 슬리피지 1틱은 가정.
- 판단: 방향은 일관(순매수>순매도)하나 유의성·표본 부족. 신규 규칙 도입 안 함. 5.148 "15:10 외국인 현물 순매수>0이면 보유"와 방향 일치, 보유 규모 확대 근거 없음. 오버나잇 청산 시점(시가 vs 09:30 전후)·한도는 사용자 결정.
- 후속: ① 2027-01-31 이후 재실행(표본 +40일). ② 15:10 판정·익일 시가를 주문 없이 섀도 기록해 전진 검증(사용자 결정 대기). ③ 선물 15:10 수급 시계열 수집 검토.

### Phase 5.158 — ③ 기록·성적이 엔진 자동 청산 뒤 갱신되지 않던 문제 (2026-12-08)
- 계기: 12-07 09:23 수동 매수 7주(12,785원) → 09:45 엔진이 손절(-2.15%)로 매도. 사용자 "③ 기록·성적 어디에도 안 보인다".
- 원인: `TradeRecordsPanel`은 `refreshKey`가 바뀔 때만 다시 불러오는데, `AutoTradePage`는 수동 매수/매도·동기화 버튼에서만 키를 올렸다. 엔진이 스스로 청산(손절·트레일·장마감·수급반전·수동 조건)하면 화면을 새로고침하기 전까지 그 거래가 ③에 나타나지 않았다. API(`/api/trade-records`)와 DB 기록은 정상이었다.
- 수정: `AutoTradePage.jsx` — 15초 폴링으로 받는 엔진 상태(status·entry_at·매도 대기 여부)가 바뀌면 `recKey`를 올린다(첫 로드 제외). 백엔드·매매 규칙 변경 없음.
- 검증: Playwright 재현(상태 응답의 status만 holding→idle로 바꿔 엔진 청산을 흉내, 나머지는 실제 백엔드) — 수정 전 청산 뒤 trade-records 재요청 0회(실패), 수정 후 1회(통과). 라이트/다크 × 390/1280에서 ③ 첫 행에 12-07 7주 거래 표시, 페이지 오류 0건. 프런트 자동 테스트 러너가 없어 재현 스크립트는 저장소에 남기지 않았다.
- 시간대: 장중(엔진이 청산하는 09:00~15:20)에 화면을 열어 둔 경우에만 해당. 장 마감 후·새로고침 시에는 원래도 정상.

### Phase 5.159 — ② 수동매매 모니터링 모드 + ③ 보유 중 행 (2026-12-08, 프런트만)
- 계기: 12-08 09:30 직접 매매로 삼성전자 1주 매수 후 사용자 "모니터링이 안 되는 것 같고 히스토리도 없다", "③이 0167A0 전용처럼 보인다". 실제로는 백엔드가 10초 틱으로 감시 중이었으나 화면에서는 ② 맨 아래 작은 "보유 포지션"뿐이었고, ③은 청산 완료만 보여줬다.
- ② `DirectTradePanel.jsx`: 직접 매매 포지션이 1개 이상이면 hero가 모니터링 블록(수동 보유 배지·평가손익·지금 팔기·평균 단가·현재가·발동가·가까운 발동가까지 거리·감시 상태 문구)으로 바뀌고, 매수 폼은 "추가 매수" 접기(기본 접힘)로 들어간다. 포지션 0개면 기존 화면 그대로. 스위치 꺼짐/주문 시간 외는 경고 문구로 표시.
- 발동가는 프런트 표시용 계산(`exitRules.js` `previewTrigger`, RuleEditor와 동일)이고 실제 판정은 서버(`exit_rules.decide_manual_exit`)가 한다.
- ③ `TradeRecordsPanel.jsx`: `openRows`(자동매매 엔진 보유 + 직접 매매 보유)를 내역 맨 위 "보유 중" 행으로 표시, 손익 칸은 평가손익("평가" 표기), 성적 집계 제외. 범위 칩 적용.
- `AutoTradePage.jsx`: 직접 매매 포지션 id:status 목록이 바뀌면 ③을 다시 불러온다(5.158의 엔진 상태 트리거와 같은 방식).
- 백엔드·매매 규칙·킬스위치 변경 없음(장중 실포지션 감시 중이라 백엔드 리로드를 피함).
- 검증(메인 직접, 실데이터): 삼성전자 1주 보유 상태에서 라이트/다크 × 390/1280 스크린샷 — ② 평가손익·손절가 180,712원·익절가 189,932원 표시, ③ 맨 위 보유 중 2행(0167A0 자동 1주, 005930 수동 직접 1주), 페이지 오류 0건, 가로 넘침 0px. 포지션 0개 화면은 상태 응답의 positions만 비워 확인(기존 매수 폼 그대로). 페이지 로드 시 GET 외 요청은 기존 `rules/analyze`(분석)뿐. lint 신규 경고 없음, 빌드 통과.
- 확인하지 못함: "추가 매수" 펼친 상태의 매수 흐름, 조건 수정 저장, 지금 팔기 확인창(실주문 화면이라 버튼을 누르지 않음), 포지션 2개 이상일 때 모양, 실제 청산 순간 ③ 자동 갱신.
- 후속(장 마감 후): 백엔드 `_position_view`에 시세 기준 시각을 내려 "마지막 확인 시각" 표시 — 2026-12-08 15:30 이후 작업.

### Phase 5.160 — 대시보드 보유 타일에 수동매매(직접 매매) 포지션도 표시 (2026-12-08, 프런트만)
- 계기: 대시보드 상단 "보유 중" 타일이 자동매매 엔진 보유(0167A0)만 보여 주고 ② 수동매매로 산 삼성전자는 안 나왔다.
- `HoldingTile.jsx`: 자동매매 엔진 보유 1줄 + 직접 매매 포지션(`/api/direct-trade/state`의 positions)마다 1줄. 표기는 종목명·수익률(▲▼)·출처(`자동 진입`/`수동 진입`/`수동매매`), 누르면 매매 탭. `queries.js`에 `useDirectTradeState`(30초 폴링, 조회 전용) 추가. 새로고침 자리 잡기(localStorage)는 이름 목록으로 확장(예전 형식 호환).
- 백엔드 변경 없음.
- 검증(메인 직접, 실데이터): 라이트/다크 × 390/1280에서 타일 2줄(SOL AI반도체TOP2플러스 · 자동 진입 / 삼성전자 · 수동매매) 표시, 페이지 오류 0건, 가로 넘침 0px.
- 확인하지 못함: 직접 매매 포지션이 3개 이상일 때 대시보드 상단이 길어지는 정도(현재 실데이터는 1개).

### Phase 5.161 — 직접 매매 기본 청산 조건을 익절 고정 → 트레일링으로 (2026-12-10, 사용자 승인 "좋아 제안대로 가자")

- 계기: 2026-12-10 삼성전자 1주(12-08 진입 184,400원, 손절 -2%/익절 +3%)가 갭상승 시가 190,500원(+3.31%)에서 익절 상한에 걸려 09:00:34에 190,100원에 매도(+5,700원). 이후 191,600원까지 상승 — 매수 때 정한 조건이 그대로 쓰였고 시장 상황으로 다시 판단하는 기능은 없음(설계상).
- 변경: 기본 조건 = `손절 -2% + 진입가 +3% 도달 후 고점 대비 -1.5%`(익절 상한 없음). 서버 `direct_trader.DEFAULT_RULES`, `GET /api/direct-trade/state`에 `default_rules`로 노출. 화면 `DirectTradePanel.DEFAULT_RULES`가 같은 값. 예전 기본값(손절 -2%/익절 +3%)을 저장해 둔 브라우저는 한 번만 새 기본값으로 바꾼다(`direct-trade-rules-default-ver`=2). 사용자가 고른 다른 조합은 그대로 둔다. '익절 +3%' 프리셋은 계속 선택 가능.
- 모니터링: 트레일이 있으면 '보유 중 고점' 표시. '도달 후' 트레일은 고점이 작동가에 닿기 전엔 '트레일 작동가'(위쪽), 닿은 뒤엔 '고점 대비 하락 청산가'(고점 기준)를 보여준다(이전엔 작동 전에도 고점 기준 청산가를 아래 발동가로 표시해 오해 소지).
- 판정 로직(`exit_rules.decide_manual_exit`)·주문 시간·킬스위치·자동매매 엔진 규칙은 변경 없음. 0167A0을 ②에서 수동 매수할 때도 ②의 선택 조건이 쓰이므로 기본값 변경이 그 경로에도 적용된다.
- 트레이드오프: 오늘 경로라면 발동가가 고점 191,600 기준 188,726원 — 그만큼 밀렸다면 기존 매도가(190,100원)보다 낮게 팔림. 오르다 꺾이는 날엔 덜 받고, 크게 오르는 날엔 더 챙긴다.
- 테스트: `tests/test_direct_default_rules.py`(순수 함수, DB 무관) — 수정 전 `ImportError: cannot import name 'DEFAULT_RULES'`로 실패 → 수정 후 5 passed. 기존 기본값이 갭상승 시가에서 즉시 매도됨을 재현, 새 기본값은 갭상승 보유 → 고점 대비 -1.5%에서 매도, 작동 전 트레일 미작동·손절 유지. `test_exit_rules.py` 포함 151 passed.
- 시간대: 판정은 시각 무관. 주문 시간(09:00:30~15:19:30) 밖에서는 기존대로 매도만 미루고 고점은 계속 갱신.
- 화면 확인: 가짜 보유 포지션 주입(작동 전 고점 187,000 / 작동 후 고점 191,600) 라이트·다크 × 1280·390, 오류 0·가로 넘침 없음·쓰기 요청은 기존 조건 분석 POST뿐. 실제 보유 상태에서의 표시는 다음 직접 매매 매수 때 확인(후속).
