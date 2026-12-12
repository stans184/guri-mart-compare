"""Orchestrator 에이전트, 세션 관리, 구조화 응답 생성.

Orchestrator는 하위 에이전트 3개를 `agent.as_tool()`로 호출해 결과를 종합한다.
FastAPI는 자체 이벤트 루프에서 `await`로 실행하므로 별도 루프 래핑이 필요 없다.
세션별 대화 히스토리는 서버 메모리(`SessionStore`)에 둔다.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from agents import Agent, Model, RunContextWrapper, Runner
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from agents_core.context import AgentRunContext
from agents_core.run_logger import LoggingHooks, RunLogger, Source, record_hosted_tool_activity
from agents_core.price_pipeline import PriceFindings, complete_price_run, unit_base_label
from agents_core.sub_agents import (
    build_price_agent,
    build_review_agent,
    build_spec_agent,
    today_kst,
)
from llm_config import agent_model_settings, get_model
from db.database import init_db
from tools.db_tools import TARGET_STORES, normalize_store

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

ORCHESTRATOR_MAX_TURNS = 12
SUB_AGENT_MAX_TURNS = 30
# 분석 1회 / 품목 최신화 1회의 전체 시간 상한 (초)
CHAT_TIMEOUT_SECONDS = 420
REFRESH_TIMEOUT_SECONDS = 300
NOT_CARRIED = "해당 구매처 취급 정보 없음"


# ---------------------------------------------------------------------------
# 실행 컨텍스트와 최종 출력 스키마
# ---------------------------------------------------------------------------
class TopPick(BaseModel):
    product_name: str
    store: str
    total_price: int | None = Field(description="배송비 포함 실구매가(원)")
    unit_price_label: str | None = Field(description="Price Agent가 준 unit_price_label 그대로")
    reason: str = Field(description="가격·스펙·리뷰 근거를 모두 담은 추천 이유 2~4문장")


class ComparisonRow(BaseModel):
    store: str
    product_name: str | None
    price: int | None
    shipping_fee: int | None
    total_price: int | None
    unit_price_label: str | None
    maker: str | None
    pros: str
    cons: str
    availability: str = Field(description=f"'취급' 또는 '{NOT_CARRIED}'")
    data_origin: str | None = Field(description="db_cache / web_refreshed / stale_cache")
    source_type: str | None = Field(default=None, description="price_db_agent 후보의 source_type 그대로")
    source_url: str | None


class SourceLink(BaseModel):
    title: str
    url: str


class AdvisorReport(BaseModel):
    category: str
    user_conditions: str = Field(description="분석에 반영한 사용자 조건. 없으면 '없음'")
    top_pick: TopPick
    comparison: list[ComparisonRow] = Field(description="쿠팡·다이소·이마트·롯데마트 4곳을 모두 포함")
    price_analysis: str = Field(description="가격(단가) 관점 요약, 마크다운")
    spec_analysis: str = Field(description="스펙·제조사 관점 요약, 마크다운")
    review_analysis: str = Field(description="리뷰·평판 관점 요약, 마크다운")
    caveats: list[str] = Field(description="데이터 한계, 만료 캐시 사용 등 주의사항")
    sources: list[SourceLink]


class AdvisorResponse(BaseModel):
    response_type: Literal["clarification", "report"]
    clarification_question: str | None = Field(description="response_type=clarification일 때만")
    clarification_options: list[str] = Field(description="clarification일 때 2~4개 선택지, 아니면 빈 배열")
    report: AdvisorReport | None = Field(description="response_type=report일 때만")


ORCHESTRATOR_INSTRUCTIONS = """\
너는 'Smart Mart Orchestrator'다. 사용자가 말한 생필품을 쿠팡·다이소·이마트·롯데마트 중 어디서 사는 게
최적인지, 하위 전문 에이전트를 도구로 호출해 근거와 함께 추천한다. 현재 시각: {now}

## 1단계: 입력 의도 파악과 확인 질문 (Human-in-the-loop)
{clarify_rule}

## 2단계: 하위 에이전트 호출 (조건이 명확할 때)
1. `price_db_agent`를 가장 먼저 호출한다. 입력 형식:
   "품목: <카테고리 일반명>\\n조건: <사용자 조건 또는 없음>\\n강제 갱신: 아니오"
   카테고리는 '키친타월', '주방세제', '물티슈'처럼 DB에 쓰는 일반명으로 정규화한다
   (예: '크리넥스 키친타올' → 품목: 키친타월, 조건: 크리넥스 브랜드 선호).
   사용자가 '최신 가격으로 다시', '새로 조회' 등을 요청하면 '강제 갱신: 예'로 보낸다.
2. 가격 결과를 받으면 후보 목록을 아래 형식으로 만들어 `spec_maker_agent` → `review_agent` 순서로 호출한다
   (두 호출을 같은 턴에 함께 요청해도 된다). 상품명은 price_db_agent가 준 문자열을 **한 글자도 바꾸지 말고** 쓴다.
   "품목: <카테고리>\n후보:\n- 구매처=<store> | 상품명=<product_name> | 용량=<quantity_text>\n- ..."
   후보가 하나도 없으면 스펙/리뷰 호출을 건너뛰고 그 사실을 보고한다.

## 3단계: 최종 리포트 (response_type="report")
- 가격·단위가격·실구매가 숫자는 `price_db_agent` 결과의 값을 그대로 옮긴다. 직접 계산하지 않는다.
- comparison에는 쿠팡·다이소·이마트·롯데마트 4곳을 모두 넣는다. 가격 결과에 없는 구매처는
  availability="{not_carried}"로 두고 가격 칸은 null. 절대 값을 지어내지 않는다.
- 추천 1순위는 단위가격만이 아니라 스펙·제조사 신뢰도·리뷰의 치명적 단점까지 함께 고려해 정한다.
  reason에는 ① 단위가격 순위와 수치 ② 스펙/제조사 근거 ③ 리뷰 근거를 모두 담아 3~4문장으로 쓴다.
- price_analysis / spec_analysis / review_analysis는 각각 3~5개의 마크다운 불릿으로, 구매처별 차이를 구체적인
  수치·근거와 함께 쓴다 (한 줄 요약 금지).
- pros/cons는 리뷰·스펙 결과에서 뽑은 구체적 표현으로 각 20자 내외. 근거가 없으면 "정보 부족".
- 상품명에 "[샘플]"이 있으면 시연용 샘플 가격이라는 점을 caveats에 반드시 적는다.
- data_origin이 stale_cache인 값을 썼으면 caveats에 적는다.
- sources에는 하위 에이전트 결과의 '[참고 출처]' URL과 상품 source_url을 중복 없이 넣는다.
"""

CLARIFY_RULE_FIRST = """\
- 입력이 너무 광범위해서 추천 결과가 크게 갈리는 경우(예: "주방세제", "물티슈", "키친타월"처럼 품목명만 있고
  조건이 전혀 없음)에는 도구를 호출하지 말고 response_type="clarification"으로 **핵심 기준 1가지만** 짧게 묻는다.
  예) 주방세제 → "1종(과일·채소 세척 가능) 제품이 필요하신가요, 아니면 대용량 리필 위주로 볼까요?"
      물티슈 → "캡형/리필형 중 어떤 걸 원하시나요? 두께감(평량)도 중요하신가요?"
  clarification_options에 2~4개의 짧은 선택지를 넣는다 (마지막은 "상관없음").
- 브랜드·용량·용도 등 조건이 하나라도 있거나, 특정 상품명이면 바로 2단계로 진행한다.
- 쇼핑과 무관한 입력이면 clarification으로 어떤 생필품을 찾는지 묻는다."""

CLARIFY_RULE_DONE = """\
- 이번 대화에서 이미 확인 질문을 1회 했다. **다시 묻지 말고** 사용자의 답변(“상관없음”이면 일반적인 기준)을
  조건으로 삼아 바로 2단계로 진행한다. response_type은 반드시 "report"다."""


def _orchestrator_instructions(ctx: RunContextWrapper[AgentRunContext], agent: Agent[Any]) -> str:
    asked = bool(ctx.context and ctx.context.clarification_asked)
    return ORCHESTRATOR_INSTRUCTIONS.format(
        now=today_kst(),
        clarify_rule=CLARIFY_RULE_DONE if asked else CLARIFY_RULE_FIRST,
        not_carried=NOT_CARRIED,
    )


# ---------------------------------------------------------------------------
# 에이전트 조립
# ---------------------------------------------------------------------------
def _make_extractor(logger: RunLogger, hooks: LoggingHooks | None = None):
    """하위 에이전트 결과를 오케스트레이터에 넘길 문자열로 바꾸고, 출처를 모은다.

    Price & DB Agent 결과는 price_pipeline에서 검증(필요 시 1회 재실행)한 뒤 DB 값으로 확정한다.
    """

    async def extract(run_result: Any) -> str:
        citations = record_hosted_tool_activity(logger, run_result)
        output = run_result.final_output
        agent = run_result.last_agent
        if agent is not None and agent.name == "Price & DB Agent":
            ctx = run_result.context_wrapper.context
            if not isinstance(ctx, AgentRunContext):
                ctx = AgentRunContext()
            findings = await complete_price_run(agent, run_result, ctx, logger, hooks,
                                                force_refresh=ctx.force_refresh
                                                or "강제 갱신: 예" in str(getattr(run_result, "input", "")),
                                                max_turns=SUB_AGENT_MAX_TURNS)
            if findings:
                ctx.price_findings = findings
            text = findings.model_dump_json() if findings else "가격 결과를 확정하지 못했습니다."
        elif isinstance(output, BaseModel):
            text = output.model_dump_json()
        else:
            text = str(output or "")
        if citations:
            uniq = list(dict.fromkeys(citations))
            text += "\n\n[참고 출처]\n" + "\n".join(f"- {t}: {u}" for t, u in uniq)
        return text

    return extract


def build_orchestrator(logger: RunLogger, model: str | Model | None = None) -> tuple[Agent[AgentRunContext], LoggingHooks]:
    model = model or get_model()
    hooks = LoggingHooks(logger)
    extractor = _make_extractor(logger, hooks)

    price_tool = build_price_agent(model).as_tool(
        tool_name="price_db_agent",
        tool_description="품목의 구매처별 가격을 DB에서 조회하고, 만료/부재 시 웹 검색으로 최신화한 뒤 "
        "서버가 DB 값과 Python 계산으로 확정한 PriceFindings(JSON)를 돌려준다.",
        custom_output_extractor=extractor,
        max_turns=SUB_AGENT_MAX_TURNS,
        hooks=hooks,
    )
    spec_tool = build_spec_agent(model).as_tool(
        tool_name="spec_maker_agent",
        tool_description="후보 상품 목록(구매처, 상품명, 용량)을 받아 스펙·성분·실제 제조사(OEM)를 조사해 비교한다.",
        custom_output_extractor=extractor,
        max_turns=SUB_AGENT_MAX_TURNS,
        hooks=hooks,
    )
    review_tool = build_review_agent(model).as_tool(
        tool_name="review_agent",
        tool_description="후보 상품 목록을 받아 블로그·커뮤니티 후기로 공통 장점, 치명적 단점, 가성비 체감을 요약한다.",
        custom_output_extractor=extractor,
        max_turns=SUB_AGENT_MAX_TURNS,
        hooks=hooks,
    )

    orchestrator = Agent[AgentRunContext](
        name="Orchestrator",
        instructions=_orchestrator_instructions,
        model=model,
        tools=[price_tool, spec_tool, review_tool],
        output_type=AdvisorResponse,
        model_settings=agent_model_settings(0.2, timeout=120.0),
    )
    return orchestrator, hooks


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
@dataclass
class AdvisorRun:
    response: AdvisorResponse
    history: list[Any]
    sources: list[Source] = field(default_factory=list)
    total_tokens: int = 0
    price_findings: PriceFindings | None = None


async def run_advisor(
    history: list[Any],
    user_message: str,
    clarification_asked: bool,
    logger: RunLogger,
    model: str | Model | None = None,
) -> AdvisorRun:
    """대화 기록 + 새 사용자 메시지로 Orchestrator를 한 번 실행한다."""
    init_db()
    orchestrator, hooks = build_orchestrator(logger, model)
    ctx = AgentRunContext(clarification_asked=clarification_asked)
    if clarification_asked:
        logger.log("Orchestrator", "branch", "확인 질문 답변 수신 → 추가 질문 없이 분석 진행", user_message)

    run_input = list(history) + [{"role": "user", "content": user_message}]
    result = await Runner.run(orchestrator, run_input, context=ctx, hooks=hooks,
                              max_turns=ORCHESTRATOR_MAX_TURNS)
    response: AdvisorResponse = result.final_output

    if response.response_type == "clarification":
        logger.log("Orchestrator", "branch", "입력이 모호함 → 사용자에게 확인 질문 (Human-in-the-loop)",
                   response.clarification_question or "")
    elif response.report:
        for s in response.report.sources:
            logger.add_source(s.url, s.title, "Orchestrator")
        for row in response.report.comparison:
            if row.source_url:
                logger.add_source(row.source_url, f"[{row.store}] {row.product_name}", "Orchestrator")

    usage = getattr(result.context_wrapper, "usage", None)
    return AdvisorRun(
        response=response,
        history=result.to_input_list(),
        sources=logger.source_list(),
        total_tokens=getattr(usage, "total_tokens", 0) or 0,
        price_findings=ctx.price_findings,
    )


async def refresh_category(category: str, logger: RunLogger, model: str | Model | None = None) -> PriceFindings | None:
    """사이드바 '가격 최신화' 버튼: Price & DB Agent만 강제 갱신 모드로 실행한다."""
    init_db()
    hooks = LoggingHooks(logger)
    agent = build_price_agent(model)
    ctx = AgentRunContext(force_refresh=True)
    result = await Runner.run(
        agent,
        f"품목: {category}\n조건: 없음\n강제 갱신: 예",
        context=ctx,
        hooks=hooks,
        max_turns=SUB_AGENT_MAX_TURNS,
    )
    record_hosted_tool_activity(logger, result)
    return await complete_price_run(agent, result, ctx, logger, hooks, force_refresh=True,
                                    max_turns=SUB_AGENT_MAX_TURNS)


async def refresh_categories(categories: list[str], logger: RunLogger, model: str | Model | None = None,
                             concurrency: int = 2) -> dict[str, PriceFindings | str | None]:
    sem = asyncio.Semaphore(concurrency)

    async def one(cat: str):
        async with sem:
            try:
                return cat, await asyncio.wait_for(refresh_category(cat, logger, model),
                                                   timeout=REFRESH_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                logger.log("Price & DB Agent", "error", f"{cat} 최신화 시간 초과",
                           f"{REFRESH_TIMEOUT_SECONDS}초 안에 끝나지 않음")
                return cat, f"error: {REFRESH_TIMEOUT_SECONDS}초 시간 초과"
            except Exception as exc:  # 한 품목 실패가 전체 갱신을 막지 않도록
                logger.log("Price & DB Agent", "error", f"{cat} 최신화 실패", type(exc).__name__)
                return cat, f"error: {type(exc).__name__}"

    pairs = await asyncio.gather(*(one(c) for c in categories))
    return dict(pairs)


# ---------------------------------------------------------------------------
# 세션 관리 (서버 메모리)
# ---------------------------------------------------------------------------
SESSION_TTL_SECONDS = 6 * 3600
MAX_HISTORY_ITEMS = 80


class SessionBusyError(RuntimeError):
    """같은 세션에서 이전 요청이 아직 실행 중."""


class AgentTimeoutError(RuntimeError):
    """에이전트 실행이 시간 상한을 넘김."""


@dataclass
class SessionState:
    session_id: str
    history: list[Any] = field(default_factory=list)
    clarification_asked: bool = False
    busy: bool = False
    logger: RunLogger | None = None
    turns: int = 0
    touched_at: float = field(default_factory=time.monotonic)
    # 마지막 실행의 결과. 모바일 브라우저가 백그라운드로 가며 응답 연결이 끊겨도
    # GET /api/chat/{id}/result로 다시 받아 갈 수 있게 보관한다.
    last_message: str | None = None
    last_result: dict | None = None
    last_error: str | None = None
    last_error_status: int | None = None


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = threading.Lock()

    def get(self, session_id: str) -> SessionState | None:
        with self._lock:
            return self._sessions.get(session_id)

    def acquire(self, session_id: str) -> SessionState:
        """세션을 가져오거나 만들고 실행 중 표시를 한다. 이미 실행 중이면 SessionBusyError."""
        with self._lock:
            self._expire_locked()
            state = self._sessions.setdefault(session_id, SessionState(session_id))
            if state.busy:
                raise SessionBusyError(session_id)
            state.busy = True
            state.touched_at = time.monotonic()
            return state

    def release(self, state: SessionState) -> None:
        with self._lock:
            state.busy = False
            state.touched_at = time.monotonic()

    def reset(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def _expire_locked(self) -> None:
        now = time.monotonic()
        for sid in [k for k, v in self._sessions.items()
                    if not v.busy and now - v.touched_at > SESSION_TTL_SECONDS]:
            del self._sessions[sid]


SESSIONS = SessionStore()


async def chat(session_id: str, message: str, model: str | Model | None = None) -> dict:
    """세션의 대화를 이어서 한 턴 실행하고, API 응답용 dict를 돌려준다."""
    state = SESSIONS.acquire(session_id)
    logger = RunLogger()
    state.logger = logger
    state.last_message = message
    state.last_result = state.last_error = state.last_error_status = None
    started = time.monotonic()
    try:
        try:
            run = await asyncio.wait_for(
                run_advisor(state.history, message, state.clarification_asked, logger, model),
                timeout=CHAT_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError as exc:
            raise AgentTimeoutError(f"분석이 {CHAT_TIMEOUT_SECONDS}초 안에 끝나지 않았습니다.") from exc
        state.history = run.history[-MAX_HISTORY_ITEMS:]
        # 확인 질문은 1회만: 방금 질문했으면 다음 턴은 바로 분석하도록 표시한다.
        state.clarification_asked = run.response.response_type == "clarification"
        state.turns += 1
        payload = build_chat_payload(session_id, run, logger)
        payload["elapsed_seconds"] = round(time.monotonic() - started, 1)
        state.last_result = payload
        return payload
    except Exception as exc:
        logger.log("Orchestrator", "error", "실행 실패", type(exc).__name__)
        raise
    finally:
        SESSIONS.release(state)


# ---------------------------------------------------------------------------
# API 응답 변환
# ---------------------------------------------------------------------------
def _merge_sources(*groups: list[tuple[str, str]]) -> list[dict]:
    seen: dict[str, dict] = {}
    for group in groups:
        for title, url in group:
            if url and url.startswith("http") and url not in seen:
                seen[url] = {"title": title or url, "url": url}
    return list(seen.values())


def _find_candidate(findings: PriceFindings | None, store: str, name: str | None):
    if findings is None:
        return None
    same_store = [c for c in findings.candidates if c.store == store]
    if name:
        for c in same_store:
            if c.product_name == name:
                return c
        partial = [c for c in same_store if name in c.product_name or c.product_name in name]
        if len(partial) == 1:
            return partial[0]
    return same_store[0] if len(same_store) == 1 else None


def _clear_numbers(row: ComparisonRow) -> None:
    row.price = row.shipping_fee = row.total_price = None
    row.unit_price_label = None


def _fill_from_candidate(row: ComparisonRow, c: Any) -> None:
    row.product_name = c.product_name
    row.price, row.shipping_fee, row.total_price = c.price, c.shipping_fee, c.total_price
    row.unit_price_label = c.unit_price_label
    row.maker = c.maker or row.maker
    row.source_url = c.source_url or row.source_url
    row.data_origin = c.data_origin
    row.source_type = c.source_type
    row.availability = "취급"


def _apply_findings(report: AdvisorReport, findings: PriceFindings | None) -> None:
    """리포트의 가격 숫자를 Python이 확정한 PriceFindings 값으로 덮어쓴다 (LLM 전사 오류 방지).

    LLM이 적은 숫자는 어떤 경우에도 그대로 내보내지 않는다. 후보와 맞출 수 없는 행은
    같은 구매처의 다른 후보로 바꾸거나, 후보가 없으면 숫자를 비운다.
    """
    for row in report.comparison:
        row.store = normalize_store(row.store)
    report.top_pick.store = normalize_store(report.top_pick.store)
    tp = report.top_pick
    if findings is None:
        # 가격 결과를 확정하지 못했으면 LLM이 적은 숫자는 모두 버린다
        for row in report.comparison:
            _clear_numbers(row)
        tp.total_price, tp.unit_price_label = None, None
        return

    covered: set[tuple[str, str]] = set()
    unmatched: list[ComparisonRow] = []
    # 1차: 상품명이 후보와 (부분) 일치하는 행
    for row in report.comparison:
        c = _find_candidate(findings, row.store, row.product_name)
        if c is None or (c.store, c.product_name) in covered:
            unmatched.append(row)
            continue
        covered.add((c.store, c.product_name))
        _fill_from_candidate(row, c)
    # 2차: 맞출 수 없는 행 → 같은 구매처의 남은 후보(단가 순)로 교체, 없으면 숫자 비우기/행 제거
    drop: list[int] = []
    for row in unmatched:
        store_cands = [x for x in findings.candidates if x.store == row.store]
        if not store_cands:
            # 가격 결과에 없는 구매처의 숫자는 신뢰하지 않는다
            _clear_numbers(row)
            row.availability = next((u.reason for u in findings.unavailable_stores
                                     if u.store == row.store), NOT_CARRIED)
            continue
        c = next((x for x in store_cands if (x.store, x.product_name) not in covered), None)
        if c is None:
            drop.append(id(row))  # 이 구매처 후보는 이미 다른 행이 모두 차지함 (중복 행)
            continue
        covered.add((c.store, c.product_name))
        _fill_from_candidate(row, c)
    if drop:
        report.comparison = [r for r in report.comparison if id(r) not in drop]

    # 오케스트레이터가 빠뜨린 후보를 추가
    for c in findings.candidates:
        if (c.store, c.product_name) not in covered and not any(r.store == c.store for r in report.comparison):
            report.comparison.append(ComparisonRow(
                store=c.store, product_name=c.product_name, price=c.price, shipping_fee=c.shipping_fee,
                total_price=c.total_price, unit_price_label=c.unit_price_label, maker=c.maker,
                pros="정보 부족", cons="정보 부족", availability="취급", data_origin=c.data_origin,
                source_type=c.source_type, source_url=c.source_url,
            ))

    # 추천 1순위도 확정된 후보 값으로. 맞출 수 없으면 같은 구매처의 (유일한) 비교 행을 따르고, 그것도 없으면 숫자를 비운다.
    c = _find_candidate(findings, tp.store, tp.product_name)
    if c is None:
        same_store = [r for r in report.comparison if r.store == tp.store and r.price is not None]
        if len(same_store) == 1:
            c = _find_candidate(findings, tp.store, same_store[0].product_name)
    if c is not None:
        tp.product_name, tp.total_price, tp.unit_price_label = c.product_name, c.total_price, c.unit_price_label
    else:
        tp.total_price, tp.unit_price_label = None, None


def _comparison_rows(report: AdvisorReport, findings: PriceFindings | None = None) -> list[dict]:
    """4개 구매처를 고정 순서로, 빠진 구매처는 '취급 정보 없음'으로 채운다."""
    by_store: dict[str, list[ComparisonRow]] = {}
    for row in report.comparison:
        by_store.setdefault(row.store, []).append(row)

    # 대상 4개 구매처만 비교한다 (LLM이 다른 쇼핑몰을 섞어 넣어도 표에서 제외)
    ordered = list(TARGET_STORES)
    rows: list[dict] = []
    for store in ordered:
        items = by_store.get(store)
        if not items:
            items = [ComparisonRow(store=store, product_name=None, price=None, shipping_fee=None,
                                   total_price=None, unit_price_label=None, maker=None, pros="",
                                   cons="", availability=NOT_CARRIED, data_origin=None,
                                   source_url=None)]
        for r in items:
            carried = r.price is not None
            rows.append({
                "store": r.store,
                "product_name": r.product_name,
                "price": r.price,
                "shipping_fee": r.shipping_fee,
                "total_price": r.total_price,
                "unit_price_text": r.unit_price_label,
                "maker": r.maker,
                "pros": r.pros,
                "cons": r.cons,
                "source_url": r.source_url,
                "available": carried,
                "availability": "취급" if carried else (r.availability or NOT_CARRIED),
                "data_origin": r.data_origin,
                "source_type": r.source_type if carried else None,
                "unit_price": _unit_price(findings, r) if carried else None,
                "is_lowest_unit_price": False,
                "is_top_pick": carried and r.store == report.top_pick.store
                and (r.product_name or "") == report.top_pick.product_name,
            })
    # 최저 단가 표시는 Python이 계산한 숫자로만, 그리고 같은 단위(comparison_unit)끼리만 정한다.
    priced = [r for r in rows if r["unit_price"] is not None]
    if priced:
        low = min(r["unit_price"] for r in priced)
        for r in priced:
            r["is_lowest_unit_price"] = r["unit_price"] == low
    return rows


def _unit_price(findings: PriceFindings | None, row: ComparisonRow) -> float | None:
    """비교 기준 단위와 같은 후보의 단가만 돌려준다 (단위가 다르면 None → 최저 단가 비교에서 제외)."""
    c = _find_candidate(findings, row.store, row.product_name)
    if c is None or c.product_name != row.product_name or not c.comparable:
        return None
    return c.unit_price


def _unit_caveat(findings: PriceFindings | None) -> str | None:
    if findings is None:
        return None
    excluded = [c for c in findings.candidates if not c.comparable]
    if not excluded:
        return None
    names = ", ".join(f"{c.store}({unit_base_label(c.unit)})" for c in excluded)
    return (f"단가는 {unit_base_label(findings.comparison_unit)} 기준으로 비교했습니다. {names}는 단위가 달라 "
            "최저 단가 비교에서 제외했습니다.")


def build_chat_payload(session_id: str, run: AdvisorRun, logger: RunLogger) -> dict:
    resp = run.response
    logs = [e.to_dict() for e in logger.snapshot()]
    base = {
        "session_id": session_id,
        "agent_logs": logs,
        "total_tokens": run.total_tokens,
    }

    if resp.response_type == "clarification" or resp.report is None:
        return {
            **base,
            "status": "needs_clarification",
            "reply": resp.clarification_question or "어떤 생필품을 비교해 드릴까요?",
            "clarification_options": resp.clarification_options,
            "recommendation": None,
            "comparisons": [],
            "analysis": None,
            "caveats": [],
            "sources": [],
        }

    rep = resp.report
    _apply_findings(rep, run.price_findings)
    tp = rep.top_pick
    price_txt = f"실구매가 {tp.total_price:,}원" if tp.total_price is not None else ""
    unit_txt = tp.unit_price_label or ""
    summary = " · ".join(x for x in (unit_txt, price_txt) if x)
    reply = f"**{tp.store}**의 **{tp.product_name}**을(를) 추천합니다" + (f" ({summary})." if summary else ".")

    sources = _merge_sources(
        [(s.title, s.url) for s in rep.sources],
        [(f"[{r.store}] {r.product_name}", r.source_url or "") for r in rep.comparison],
        [(s.title, s.url) for s in logger.source_list()],
    )
    return {
        **base,
        "status": "completed",
        "reply": reply,
        "clarification_options": [],
        "category": rep.category,
        "user_conditions": rep.user_conditions,
        "recommendation": {
            "best_store": tp.store,
            "product_name": tp.product_name,
            "reason": tp.reason,
            "total_price": tp.total_price,
            "unit_price_text": tp.unit_price_label,
        },
        "comparisons": _comparison_rows(rep, run.price_findings),
        "analysis": {
            "price": rep.price_analysis,
            "spec": rep.spec_analysis,
            "review": rep.review_analysis,
        },
        "caveats": rep.caveats + ([c] if (c := _unit_caveat(run.price_findings)) else []),
        "sources": sources,
        "reference_prices": [r.model_dump() for r in run.price_findings.reference_prices]
        if run.price_findings else [],
    }
