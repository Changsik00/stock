"""APScheduler AsyncIOScheduler — 평일 18:00 Asia/Seoul에 REGISTRY의 전 잡 실행 +
평일 07:30 Asia/Seoul에 "macro" 잡만 재실행(PLAN.md §5.22) +
평일 19:30 Asia/Seoul에 "flow_rank" 잡만 재실행(PLAN.md §5.46) +
평일 20:05 Asia/Seoul에 value_rank·stock_ohlcv_watchlist·volume_profile_daily 재실행(NXT 마감 후 확정 종가, Phase 5.119).

기본적으로 꺼져 있다. main.py의 lifespan이 ``ENABLE_SCHEDULER=1`` 환경변수가 설정된
경우에만 ``start_scheduler()``를 호출한다 (개발 중 의도치 않은 배치/외부 API 호출을
막기 위함, PLAN.md §5.1).

**2026-07-31 세 번째 cron 추가(flow_rank 저녁 재수집, PLAN.md §5.46)**: 변동성
스트레스 점검 중 ``collect_log``를 직접 조회하다가, "flow_rank 수집기가 실패를
성공으로 거짓 기록한다"는 최초 의심과 달리 **수집기 자체(``collectors/flow_rank.py::
collect_flow_rank``)는 이미 정직하게 동작 중**임을 확인했다 — 소스(네이버
``sise_deal_rank_iframe.naver``, 날짜 쿼리 불가·"최근 2거래일 고정" 응답만 줌)가
반환한 날짜가 target_date와 다르면 ``message``에 "실제 적재된 날짜: ...
(요청한 target_date=...는 무시됨)"이라고 이미 정확히 남기고 있었다. 실제 증거:
2026-07-30 18:03 KST경 실행분의 collect_log.message가 "실제 적재된 날짜:
2026-07-28, 2026-07-29 (요청한 target_date=2026-07-30는 무시됨)"이었다 — 즉
그날 저녁 18:00 정기 배치 시점엔 네이버가 아직 그날(07-30) 최종 랭킹을 올리지
않아, 배치가 이미 알고 있던 07-28/07-29를 다시 적재했을 뿐 새 거래일로 전진하지
못했다. 문제는 두 가지였다: (a) 이 정보가 ``message`` 텍스트에만 있고 ``status``는
그대로 ``'ok'``라 아무도 걸러내지 못한다, (b) 더 근본적으로 **이 소스 특성상
18:00 정기 배치 시점엔 그날 데이터가 아직 없을 수 있다는 걸 알면서도 재시도
메커니즘이 없었다**.

이건 바로 위 §5.22(미국장 조기 수집)가 이미 풀었던 "정기 배치 시점에 소스가 아직
준비 안 됐을 수 있다"는 것과 똑같은 클래스의 문제라, 같은 해법을 그대로 적용한다:
``collectors/flow_rank.py::collect_flow_rank``는 모듈 자체 docstring이 명시하듯
"``run_job``에 어떤 target_date를 넘겨도 동일하게 동작"하는 idempotent 잡이므로
(소스가 실제로 반환한 날짜를 그대로 적재할 뿐, target_date는 쿼리에 쓰이지 않음),
새 수집 로직 없이 **같은 ``collect_flow_rank``를 저녁 늦은 시각에 한 번 더 돌리는
세 번째 cron만 추가**한다. §5.22의 아침 케이스는 "소스가 새벽에 이미 준비됐는데
배치가 너무 늦게(18:00) 돈다"는 정반대 문제였던 것과 달리, 이번은 "배치(18:00)가
소스보다 먼저 돈다"는 문제라 시각을 18:00보다 **뒤로** 늦춘다. 정확한 네이버
발행 시각에 대한 직접 증거는 없지만(§5.22처럼 "미국장 마감 05~06시"급의 명확한
외부 기준이 없음), 18:00과 지나치게 붙으면 소스가 여전히 준비 안 됐을 위험이
남고, 반대로 너무 늦은 밤으로 잡으면 "당일 저녁 신선도"라는 목적(다음날 아침이
아니라 그날 저녁 안에 확정치를 반영)에서 벗어난다. 그 중간으로 18:00 대비
1시간 30분의 여유를 준 **19:30 KST**를 선택했다 — 코스피/코스닥 정규장은
15:30에 마감하므로 19:30이면 마감 후 4시간이 지나 있어 네이버가 최종 랭킹을
정리할 시간은 충분히 준다고 보되, 자정 근처까지 늦추지는 않는다.
``misfire_grace_time``은 §5.22/18:00 잡과 동일한 이유(이 파일 2026-07-22
섹션 참고 — 이벤트 루프가 몇 분만 늦어도 그레이스가 짧으면 조용히 스킵된다)로
동일하게 3600초를 준다.

**2026-08-07 네 번째 cron 추가(개인 매도/외국인·기관 전환 매집 관찰 스크리너,
평일 20:00 KST)**: ``collectors/accumulation_screener.py``는 ``stocks``
전 종목(코스피+코스닥, ETF 제외 — 실측 기준 수천 개)을 순회하며 종목마다
키움 ka10059를 1콜씩 호출한다 — 1req/s 리미터 기준 예상 70~90분짜리 잡이다.
``_run_all_jobs``(18:00 REGISTRY 전체 순회)에 그대로 두면 이 한 잡 때문에
그날 배치의 나머지 잡 전부가 70~90분 밀린다 — 그래서 ``_EXCLUDED_FROM_DAILY_
BATCH``로 18:00 배치에서 명시적으로 제외하고, 위 macro/flow_rank catch-up과
동일한 패턴("REGISTRY 전체가 아니라 이 잡 하나만 run_job")으로 전용 20:00 KST
크론에서만 돌린다. accumulation_screener는 여전히 ``collectors/__init__.py::
register_all()``을 통해 REGISTRY에는 등록돼 있다 — admin.py의 수동 트리거
(``POST /api/admin/collect/accumulation_screener``)와 이 20:00 크론 둘 다
``REGISTRY.get("accumulation_screener")``로 찾아 쓰므로, REGISTRY 등록 자체는
빠지면 안 된다(빠지면 두 경로 다 잡을 못 찾는다). 20:00을 고른 이유:
18:00 본배치·19:30 flow_rank catch-up과 겹치지 않으면서도(둘 다 짧게 끝남)
70~90분이 걸려도 자정 전에 넉넉히 끝난다. ``misfire_grace_time``도 위 세
크론과 동일하게 3600초.

**2026-07-24 두 번째 cron 추가(미국장 조기 수집, PLAN.md §5.22)**: 사용자가
"나스닥/다우 어제자 정보가 아침에 안 맞는다"고 지적했다. 원인은 타임존: 미국
정규장은 한국시간 밤 22:30~23:30에 열려 다음날 새벽 05:00~06:00에 마감한다
(서머타임에 따라 ±1시간) — 즉 "어젯밤 미국장"은 한국시간 새벽에 이미 완전히
끝나 있는데, 이 모듈의 유일한 배치가 그날 저녁 18:00 한 번뿐이라 이미 새벽에
끝난 데이터를 그날 저녁까지 수집하지 않는 구조였다. 사용자가 아침에 대시보드를
열면 전날 미국장이 어땠는지 그날 저녁까지 알 수 없었다.

해결: ``collectors/macro.py::collect_macro``(환율/유가/미국지수 4종/KOFIA를
한 잡으로 묶어 ``REGISTRY["macro"]``에 등록됨)는 이미 ``LOOKBACK_DAYS=10`` 창 +
upsert로 **하루 두 번 실행해도 안전**(idempotent, 해당 모듈 docstring 참고)하므로
새 수집 로직 없이 **같은 잡을 아침에 한 번 더 도는 두 번째 cron만 추가**한다.
시각은 미국장 마감(새벽 05~06시, 서머타임 변동 감안)보다 넉넉히 늦고, 한국 NXT
프리마켓 시작(08:00)보다는 이른 **07:30 KST**로 잡는다. 아래 ``_run_all_jobs``
(18:00 전체 배치)와 달리 ``_run_macro_job``은 REGISTRY 전체를 순회하지 않고
"macro" 항목 하나만 ``run_job``으로 실행한다 — 나머지 잡들은 KRX 장 마감(정규장
15:30 이후 각종 확정치) 기준이라 18:00 스케줄에 남아야 맞다.

**2026-07-22 심각한 버그 수정(misfire_grace_time)**: 사용자가 "개인 방향성(파생ETF)
차트가 이틀치(07-15/07-20)뿐이라 이상하다"고 지적해 추적하다가, 지난 일주일 중
평일 18:00 배치가 **실제로 실행된 날이 거의 없다**는 걸 발견했다 — collect_log를
전수 조회하니 07-17·07-21 두 날짜만 전체 11개 잡이 다 찍혀 있었는데, 그 두 번 다
타임스탬프가 18:00대가 아니라 오후 3시대(사람이 수동으로 `_run_all_jobs`를
직접 실행한 시각, §5.6-4 참고)였다. 정작 정규 스케줄이 실제로 발동한 유일한
증거(worker 로그, 07-21 18:03:56 KST)는 "Run time of job ... was missed by
0:03:56" 경고만 남기고 **``_run_all_jobs`` 자체가 호출된 흔적(로그 첫 줄인
"scheduled batch starting..." INFO조차)이 전혀 없었다** — 즉 트리거는 맞았는데
실행은 스킵됐다.

원인: 이 ``add_job``에 ``misfire_grace_time``을 지정하지 않았다 — APScheduler
기본값은 매우 짧아서(사실상 초 단위), 이벤트 루프가 정확히 그 순간 한가하지
않으면(도커 컨테이너 CPU 경합 등으로 몇 분만 늦어도) "너무 늦었다"고 판단해
**아예 실행하지 않고 조용히 건너뛴다** — 예외도, 로그도 없이. 결과: 여러
날의 EOD 배치(수급 상위/거래대금 상위/ETF/등락종목수/지수일봉/매크로 등
11개 전부)가 통째로 비어 있었고, 이번 세션 내내 반복된 "어제/그제 걸로
멈춰있다" 지적들(§5.6-4 등) 중 다수가 사실 이 버그가 근본 원인이었다.

수정: ``misfire_grace_time``을 넉넉히(1시간) 줘서 이벤트 루프가 잠깐 늦어도
"1시간 이내"면 그냥 늦게라도 실행하게 한다 — 하루 한 번뿐인 배치라 정시가
아니라 "그날 안에 한 번은 확실히 도는 것"이 훨씬 중요하다."""

from __future__ import annotations

import datetime as dt
import functools
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from ..market_hours import kst_now
from .base import REGISTRY, run_job

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None

# 2026-08-07 — accumulation_screener는 REGISTRY에는 등록돼 있지만(admin.py 수동
# 트리거 + 전용 20:00 크론이 REGISTRY.get으로 찾아 써야 하므로) 18:00 본배치
# (_run_all_jobs)에는 절대 넣지 않는다 — 전 종목 순회라 예상 70~90분 걸려서
# 이 한 잡 때문에 그날 나머지 잡 전부가 밀리기 때문이다(모듈 docstring
# "2026-08-07 네 번째 cron 추가" 절 참고). 대신 아래 _run_accumulation_
# screener_job이 전용 20:00 KST 크론에서 이 잡 하나만 run_job으로 실행한다.
# 2026-11-05 — narrative_proposals(뉴스 수집+LLM 제안, PLAN.md §5.90-2)도 18:00 본배치에서
# 제외하고 전용 크론(08:30/12:00/16:30 평일)에서만 돌린다.
# 2026-11-06 — nq_futures(NQ=F 5분봉 섀도 적재, PLAN.md §5.91)도 제외: 전용 5분 크론에서만 돈다.
# 2026-11-12 — nxt_minute_bars / premarket_outlook_log(PLAN.md §5.107)도 제외: 전용 크론(08:12·08:55·20:05 / 08:15)에서만 돈다.
# 2026-11-15 — flow_rank도 제외: stock_flow 전 종목분(accumulation_screener 20:00 시작, ~21:05 완료)이
# 있어야 하므로 전용 21:30 크론(flow_rank_catchup)에서만 돈다(18:00엔 상위 ~200종목뿐이라 부분 적재 위험).
_EXCLUDED_FROM_DAILY_BATCH = {
    "accumulation_screener",
    "flow_rank",
    "narrative_proposals",
    "nq_futures",
    "market_minute_bars",
    "watch_minute_bars",
    "nxt_minute_bars",
    "premarket_outlook_log",
}


async def _run_all_jobs() -> None:
    target_date = dt.date.today()
    jobs = [(name, fn) for name, fn in REGISTRY.items() if name not in _EXCLUDED_FROM_DAILY_BATCH]
    logger.info("scheduled batch starting for %s (%d jobs)", target_date, len(jobs))
    for job_name, collect_fn in jobs:
        await run_job(job_name, target_date, collect_fn)


async def _run_macro_job() -> None:
    """평일 07:30 KST 조기 실행분 — PLAN.md §5.22, 전날 새벽에 이미 마감한 미국장
    데이터를 그날 저녁 18:00까지 기다리지 않고 아침에 한 번 더 당겨온다.

    REGISTRY 전체를 순회하는 ``_run_all_jobs``와 달리 "macro" 잡 하나만 실행한다 —
    나머지 잡은 KRX 정규장 마감 이후 확정치 기준이라 이 시각에 돌릴 이유가 없다.
    """
    target_date = dt.date.today()
    collect_fn = REGISTRY.get("macro")
    if collect_fn is None:
        # register_all()이 collectors/macro.py를 import하지 않았다면(비정상 상황)
        # KeyError로 스케줄러 잡 자체를 죽이는 대신 경고만 남기고 넘어간다 — 이
        # 잡은 스케줄러 프로세스 안에서 반복 실행되므로, 한 번 실패했다고 이후
        # 실행까지 막히면 안 된다.
        logger.warning(
            "macro job not found in REGISTRY (registered: %s) — skipping 07:30 run",
            sorted(REGISTRY),
        )
        return
    logger.info("scheduled early macro batch starting for %s (US market catch-up)", target_date)
    await run_job("macro", target_date, collect_fn)


async def _run_flow_rank_catchup_job() -> None:
    """평일 21:30 KST flow_rank 전용 실행 — 2026-11-15 소스 교체(stock_flow 기반)로
    19:30에서 이동. stock_flow 전 종목분은 accumulation_screener(20:00 시작, 약 65분
    소요 -> ~21:05 완료)가 채우므로 그 뒤에 돌아야 한다(미완이면 수집기가 80% 미만
    검사로 그 날짜를 건너뛰고 다음 실행에서 최근 5거래일 빈 날을 복구한다). 원래
    PLAN.md §5.46의 19:30 재수집은 네이버 소스 지연 대응이었다.

    REGISTRY 전체를 순회하는 ``_run_all_jobs``와 달리 "flow_rank" 잡 하나만
    실행한다 — 나머지 잡은 이 타이밍 문제와 무관하므로 18:00 스케줄에 남아야 맞다.
    ``collect_flow_rank``는 target_date를 실제로 쓰지 않고 소스가 반환한 날짜를
    그대로 적재하는 idempotent 잡이라(collectors/flow_rank.py 모듈 docstring
    참고) 같은 target_date를 넘겨도 안전하다.
    """
    target_date = dt.date.today()
    collect_fn = REGISTRY.get("flow_rank")
    if collect_fn is None:
        # register_all()이 collectors/flow_rank.py를 import하지 않았다면(비정상
        # 상황) KeyError로 스케줄러 잡 자체를 죽이는 대신 경고만 남기고 넘어간다 —
        # 이 잡은 스케줄러 프로세스 안에서 반복 실행되므로, 한 번 실패했다고
        # 이후 실행까지 막히면 안 된다.
        logger.warning(
            "flow_rank job not found in REGISTRY (registered: %s) — skipping 21:30 run",
            sorted(REGISTRY),
        )
        return
    logger.info(
        "scheduled flow_rank catch-up batch starting for %s (source freshness re-run)",
        target_date,
    )
    await run_job("flow_rank", target_date, collect_fn)


async def _run_accumulation_screener_job() -> None:
    """평일 20:00 KST 전용 실행분 — 개인 매도/외국인·기관 전환 매집 관찰
    스크리너(``collectors/accumulation_screener.py``, 관찰용, 매매 신호 아님).
    전 종목(코스피+코스닥, ETF 제외) 순회라 예상 70~90분 걸려 18:00 본배치에
    넣으면 그 배치 전체가 밀린다 — 그래서 위 macro/flow_rank catch-up과 동일한
    패턴으로 REGISTRY 전체가 아니라 "accumulation_screener" 잡 하나만
    ``run_job``으로 실행한다(모듈 docstring "2026-08-07 네 번째 cron 추가"
    절 참고).
    """
    target_date = dt.date.today()
    collect_fn = REGISTRY.get("accumulation_screener")
    if collect_fn is None:
        # register_all()이 collectors/accumulation_screener.py를 import하지
        # 않았다면(비정상 상황) KeyError로 스케줄러 잡 자체를 죽이는 대신 경고만
        # 남기고 넘어간다 — 이 잡은 스케줄러 프로세스 안에서 반복 실행되므로,
        # 한 번 실패했다고 이후 실행까지 막히면 안 된다.
        logger.warning(
            "accumulation_screener job not found in REGISTRY (registered: %s) — skipping 20:00 run",
            sorted(REGISTRY),
        )
        return
    logger.info(
        "scheduled accumulation-screener batch starting for %s (전 종목 순회, 70~90분 예상)",
        target_date,
    )
    await run_job("accumulation_screener", target_date, collect_fn)


async def _run_narrative_proposals_job() -> None:
    """평일 08:30/12:00/16:30 KST — 뉴스 수집 + LLM 내러티브 후보 제안(PLAN.md §5.90-2).
    "narrative_proposals" 잡 하나만 run_job으로 실행한다(키가 없으면 수집만 하고 끝난다)."""
    collect_fn = REGISTRY.get("narrative_proposals")
    if collect_fn is None:
        logger.warning("narrative_proposals job not found in REGISTRY — skipping")
        return
    await run_job("narrative_proposals", dt.date.today(), collect_fn)


async def _run_nq_futures_job() -> None:
    """평일 KST 08~16시 5분마다 NQ=F 5분봉 upsert(PLAN.md §5.91, 관찰 전용).
    5분 주기라 collect_log(run_job)는 쓰지 않고 직접 호출한다. 실패는 전부 삼킨다."""
    collect_fn = REGISTRY.get("nq_futures")
    if collect_fn is None:
        return
    try:
        from ..db import async_session_factory

        async with async_session_factory() as session:
            await collect_fn(session, dt.date.today())
    except Exception as e:  # noqa: BLE001
        logger.warning("nq_futures job 실패(무시): %s", e)


async def _run_market_minute_bars_job() -> None:
    """평일 09:00~15:40 KST 5분마다 지수/대표 ETF 1분봉 upsert(PLAN.md §5.93, 연구용 적재).
    15:40 실행이 마감 후 보정. collect_log(run_job) 없이 직접 호출, 실패는 전부 삼킨다."""
    collect_fn = REGISTRY.get("market_minute_bars")
    if collect_fn is None:
        return
    try:
        from ..db import async_session_factory

        async with async_session_factory() as session:
            await collect_fn(session, dt.date.today())
    except Exception as e:  # noqa: BLE001
        logger.warning("market_minute_bars job 실패(무시): %s", e)


async def _run_watch_minute_bars_job() -> None:
    """평일 15:50·16:20 KST 모니터 관심 종목 1분봉 upsert(Phase 5.155). run_job이 collect_log 기록."""
    collect_fn = REGISTRY.get("watch_minute_bars")
    if collect_fn is None:
        logger.warning("watch_minute_bars job not found in REGISTRY — skipping")
        return
    await run_job("watch_minute_bars", kst_now().date(), collect_fn)


NXT_MISFIRE_GRACE_SECONDS = 4 * 3600  # Mac 절전 대비 — upsert라 늦은 실행도 안전


async def _run_nxt_minute_bars_job() -> None:
    """평일 KST 08:12(프리 시가 확보)/08:55/20:05 — NXT 5분봉 + KRX 정규장 종가 upsert(PLAN.md §5.107).
    collect_log는 run_job이 기록한다. 18:00 본배치에서는 제외."""
    collect_fn = REGISTRY.get("nxt_minute_bars")
    if collect_fn is None:
        logger.warning("nxt_minute_bars job not found in REGISTRY — skipping")
        return
    # 컨테이너 시계는 UTC라 08:12 KST에 date.today()는 전날이다 — KST 일자를 명시해서 넘긴다.
    await run_job("nxt_minute_bars", kst_now().date(), collect_fn)


async def _run_premarket_outlook_log_job() -> None:
    """평일 KST 08:15/09:10/20:10 — 프리마켓 예상 시작점 표본 외 기록(PLAN.md §5.107). 08:12 NXT 봉 수집 뒤에 돈다.
    최근 7일 중 누락 거래일을 모두 채우므로(시각 고정 입력) Mac 절전으로 08:15가 버려져도 뒤 실행이 메운다."""
    collect_fn = REGISTRY.get("premarket_outlook_log")
    if collect_fn is None:
        logger.warning("premarket_outlook_log job not found in REGISTRY — skipping")
        return
    # 컨테이너 시계는 UTC라 08:15 KST에 date.today()는 전날이다 — KST 일자를 명시해서 넘긴다.
    await run_job("premarket_outlook_log", kst_now().date(), collect_fn)


# NXT 애프터마켓(~20:00) 마감 뒤 개별 종목 EOD 재수집 대상(순서 중요: 시세 -> 캔들 -> 캔들 기반 프로파일).
_POST_NXT_CLOSE_JOBS = ("value_rank", "program_flow", "stock_ohlcv_watchlist", "volume_profile_daily")


async def _run_post_nxt_close_job() -> None:
    """평일 KST 20:05 — NXT 마감(20:00) 뒤 개별 종목 시세 의존 잡 재수집(PLAN.md Phase 5.119).

    18:00 본배치의 value_rank/stock_ohlcv_watchlist는 NXT 애프터마켓이 아직 거래 중인
    시점(18:00~18:05) 값이라 확정 종가가 아니다. 20:05에 같은 잡을 다시 돌려 덮어쓴다.
    재실행 안전: value_rank는 PK(date,market,rank) upsert, stock_ohlcv는 마지막 저장일부터
    다시 받아 upsert, collect_log도 (job,target_date) upsert라 두 번째 실행을 허용한다.
    """
    today = kst_now().date()  # 컨테이너 시계는 UTC — KST 일자를 명시
    from ..krx_calendar import is_krx_closed

    if is_krx_closed(today):
        logger.info("post-NXT-close re-collect skipped: %s is KRX holiday", today)
        return
    for job_name in _POST_NXT_CLOSE_JOBS:
        collect_fn = REGISTRY.get(job_name)
        if collect_fn is None:
            logger.warning("%s job not found in REGISTRY — skipping post-NXT-close run", job_name)
            continue
        if job_name == "stock_ohlcv_watchlist":
            # 18:05에 이미 당일 행이 생긴 종목은 기본 collect가 건너뛰므로 당일 행 강제 재조회
            collect_fn = functools.partial(collect_fn, refresh_target=True)
        await run_job(job_name, today, collect_fn)


async def _run_freshness_check_job() -> None:
    """평일 08:05/18:15/20:15/21:40 KST — 데이터 신선도 감시(PLAN.md Phase 5.120 C2).

    레지스트리 기대값과 DB 실제를 대조해 collect_log(job="freshness_check")에 기록한다.
    REGISTRY에는 넣지 않는다(18:00 본배치가 순회하지 않도록 직접 호출).
    """
    from ..db import async_session_factory
    from ..freshness import check_freshness, summarize_problems
    from .base import _upsert_log

    now = kst_now()
    try:
        async with async_session_factory() as session:
            items = await check_freshness(session, now)
            problems = [i for i in items if i["status"] != "ok"]
            status = "stale" if problems else "ok"
            message = summarize_problems(items) if problems else None
            await _upsert_log(session, "freshness_check", now.date(), status, len(problems), message)
            await session.commit()
        if problems:
            logger.warning("freshness_check: %d problem(s) — %s", len(problems), message)
        else:
            logger.info("freshness_check ok (%d datasets)", len(items))
    except Exception:  # noqa: BLE001 - 감시 잡 실패가 스케줄러를 멈추면 안 된다
        logger.exception("freshness_check failed")


def start_scheduler() -> AsyncIOScheduler:
    """Create, start, and return the module-level scheduler (idempotent)."""
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone="Asia/Seoul")
    scheduler.add_job(
        _run_all_jobs,
        CronTrigger(day_of_week="mon-fri", hour=18, minute=0, timezone="Asia/Seoul"),
        id="daily_batch",
        replace_existing=True,
        # 2026-07-22 버그 수정(모듈 docstring 참고) — 기본값(사실상 초 단위)이면
        # 이벤트 루프가 몇 분만 늦어도 그날 배치를 통째로 조용히 건너뛴다. 하루
        # 1회뿐인 배치라 "늦게라도 반드시 돈다"가 "정시"보다 훨씬 중요하다.
        # 2026-11-15(PLAN.md §5.108): 1시간 -> 5시간. breadth·group_snapshot은 소스가
        # 과거 날짜 조회를 지원하지 않아 그날 못 돌면 영영 못 채운다 — Mac 절전에서
        # 23:00 KST까지만 깨어나면 돌게 한다(자정을 넘기면 소스가 다음 날로 넘어갈 수
        # 있어 그 전에서 끊는다).
        misfire_grace_time=5 * 3600,
    )
    scheduler.add_job(
        _run_macro_job,
        CronTrigger(day_of_week="mon-fri", hour=7, minute=30, timezone="Asia/Seoul"),
        id="macro_morning",
        replace_existing=True,
        # 18:00 잡과 같은 이유(모듈 docstring의 2026-07-22 버그 참고)로 넉넉히 준다 —
        # 이 잡도 하루 한 번뿐이라 "늦게라도 반드시 돈다"가 "정시"보다 중요하다.
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _run_flow_rank_catchup_job,
        CronTrigger(day_of_week="mon-fri", hour=21, minute=30, timezone="Asia/Seoul"),
        id="flow_rank_catchup",
        replace_existing=True,
        # 18:00/07:30 잡과 같은 이유(모듈 docstring의 2026-07-22 버그 참고)로 넉넉히
        # 준다 — 이 잡도 하루 한 번뿐이라 "늦게라도 반드시 돈다"가 "정시"보다 중요하다.
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _run_accumulation_screener_job,
        CronTrigger(day_of_week="mon-fri", hour=20, minute=0, timezone="Asia/Seoul"),
        id="accumulation_screener_evening",
        replace_existing=True,
        # 18:00/07:30/19:30 잡과 같은 이유(모듈 docstring의 2026-07-22 버그 참고)로
        # 넉넉히 준다 — 이 잡도 하루 한 번뿐이라 "늦게라도 반드시 돈다"가 "정시"보다
        # 중요하다.
        misfire_grace_time=3600,
    )
    # PLAN.md §5.90-2 — 뉴스 수집 + LLM 내러티브 후보 제안, 평일 하루 3회(KST).
    for hh, mm in ((8, 30), (12, 0), (16, 30)):
        scheduler.add_job(
            _run_narrative_proposals_job,
            CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Seoul"),
            id=f"narrative_proposals_{hh:02d}{mm:02d}",
            replace_existing=True,
            misfire_grace_time=3600,
        )
    # PLAN.md §5.91 — NQ=F 5분봉 섀도 적재(완성봉 반영 위해 매 5분 +1분).
    # 2026-11-12(§5.107) 08~16시 -> 07~20시로 연장: 07:01~19:56 + 20:01·20:06(NXT 마감 직후까지).
    scheduler.add_job(
        _run_nq_futures_job,
        CronTrigger(day_of_week="mon-fri", hour="7-19", minute="1-59/5", timezone="Asia/Seoul"),
        id="nq_futures_5m",
        replace_existing=True,
        misfire_grace_time=120,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_nq_futures_job,
        CronTrigger(day_of_week="mon-fri", hour=20, minute="1,6", timezone="Asia/Seoul"),
        id="nq_futures_5m_2000",
        replace_existing=True,
        misfire_grace_time=120,
        coalesce=True,
        max_instances=1,
    )
    # PLAN.md §5.107 — NXT 5분봉 + KRX 종가 적재(08:12 프리 시가 확보 / 08:55 / 20:05) + 08:15 예측 표본 외 기록.
    for hh, mm in ((8, 12), (8, 55), (20, 5)):
        scheduler.add_job(
            _run_nxt_minute_bars_job,
            CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Seoul"),
            id=f"nxt_minute_bars_{hh:02d}{mm:02d}",
            replace_existing=True,
            misfire_grace_time=NXT_MISFIRE_GRACE_SECONDS,
            coalesce=True,
            max_instances=1,
        )
    # Phase 5.119 — NXT 마감(20:00) 뒤 개별 종목 EOD 재수집(value_rank/stock_ohlcv_watchlist/volume_profile_daily).
    scheduler.add_job(
        _run_post_nxt_close_job,
        CronTrigger(day_of_week="mon-fri", hour=20, minute=5, timezone="Asia/Seoul"),
        id="post_nxt_close_recollect",
        replace_existing=True,
        misfire_grace_time=NXT_MISFIRE_GRACE_SECONDS,
        coalesce=True,
        max_instances=1,
    )
    # Phase 5.120 C2 — 데이터 신선도 감시(기대 날짜·수집 시각 대조). 사용자가 화면에서 먼저 발견하기 전에 잡는다.
    for hh, mm in ((8, 5), (18, 15), (20, 15), (21, 40)):
        scheduler.add_job(
            _run_freshness_check_job,
            CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Seoul"),
            id=f"freshness_check_{hh:02d}{mm:02d}",
            replace_existing=True,
            misfire_grace_time=NXT_MISFIRE_GRACE_SECONDS,
            coalesce=True,
            max_instances=1,
        )
    # 08:15 외 09:10·20:10(20:05 NXT 봉 수집 뒤) 누락 보충. upsert라 재실행 안전 — 늦게 깨어나도 한 번은 돈다.
    for hh, mm in ((8, 15), (9, 10), (20, 10)):
        scheduler.add_job(
            _run_premarket_outlook_log_job,
            CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Seoul"),
            id=f"premarket_outlook_log_{hh:02d}{mm:02d}",
            replace_existing=True,
            misfire_grace_time=NXT_MISFIRE_GRACE_SECONDS,
            coalesce=True,
            max_instances=1,
        )
    # PLAN.md §5.93 — 지수/ETF 1분봉 적재: 09:00~14:55 매 5분 + 15:00~15:40 매 5분(15:40=마감 후 보정).
    for hour_expr, minute_expr, suffix in (("9-14", "*/5", "am"), ("15", "0-40/5", "close")):
        scheduler.add_job(
            _run_market_minute_bars_job,
            CronTrigger(day_of_week="mon-fri", hour=hour_expr, minute=minute_expr, timezone="Asia/Seoul"),
            id=f"market_minute_bars_{suffix}",
            replace_existing=True,
            misfire_grace_time=120,
            coalesce=True,
            max_instances=1,
        )
    # Phase 5.155 — 관심 종목 1분봉: 15:50(마감 봉 15:35 이후) + 16:20 보정. upsert라 재실행 안전.
    for hh, mm in ((15, 50), (16, 20)):
        scheduler.add_job(
            _run_watch_minute_bars_job,
            CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Seoul"),
            id=f"watch_minute_bars_{hh:02d}{mm:02d}",
            replace_existing=True,
            misfire_grace_time=NXT_MISFIRE_GRACE_SECONDS,
            coalesce=True,
            max_instances=1,
        )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "scheduler started: weekday 18:00 Asia/Seoul daily batch (%d jobs registered: %s, "
        "accumulation_screener excluded from this batch) "
        "+ weekday 07:30 Asia/Seoul macro-only catch-up (PLAN.md §5.22) "
        "+ weekday 21:30 Asia/Seoul flow_rank-only run (PLAN.md §5.46) "
        "+ weekday 20:00 Asia/Seoul accumulation_screener-only run "
        "+ weekday 08:30/12:00/16:30 Asia/Seoul narrative_proposals-only run (PLAN.md §5.90-2)",
        len(REGISTRY),
        sorted(REGISTRY),
    )
    return scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("scheduler stopped")
