"""Price & DB Agent 실행 결과 검증·확정.

LLM은 '어떤 상품을 후보로 쓸지'(구매처, 상품명)만 고른다. 가격·배송비·단위가격·데이터 출처는
여기서 DB 레코드와 Python 계산으로 채운다. 그래서 LLM이 숫자를 지어내거나 암산한 값이
리포트에 들어갈 수 없다.

실행 직후 검증해서 아래 경우엔 Price & DB Agent를 한 번 더 실행한다 (코드로 강제하는 재시도):
- DB 데이터가 만료/부재(또는 강제 갱신)였는데 이번 실행에서 저장(upsert)이 한 건도 없을 때
- 고른 후보가 DB에 없는 상품일 때 (검색 결과를 저장하지 않고 바로 답한 경우)
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Literal

from agents import Agent, Runner
from agents.items import ToolCallItem, ToolCallOutputItem
from pydantic import BaseModel, Field

from agents_core.context import AgentRunContext
from agents_core.run_logger import RunLogger
from db.database import parse_ts
from tools.calc_tools import STANDARD_BASE_SIZE, compute_unit_price
from tools.db_tools import TARGET_STORES, get_cached_prices_impl, normalize_store

NOT_CARRIED = "해당 구매처 취급 정보 없음"
MAX_PER_STORE = 2


# ---------------------------------------------------------------------------
# LLM 출력 (선택만)
# ---------------------------------------------------------------------------
class SelectedProduct(BaseModel):
    store: str = Field(description="쿠팡/다이소/이마트/롯데마트")
    product_name: str = Field(description="DB에 저장된 상품명 그대로")
    reason: str = Field(description="이 상품을 후보로 고른 이유 (사용자 조건 부합 등), 한 문장")


class UnavailableStore(BaseModel):
    store: str
    reason: str = Field(description=f"예) {NOT_CARRIED}")


class PriceSelection(BaseModel):
    category: str
    selected: list[SelectedProduct] = Field(description="구매처당 1~2개. DB(get_cached_prices/upsert 결과)에 있는 상품만")
    unavailable_stores: list[UnavailableStore]
    notes: str = Field(description="비교 시 주의점. 없으면 빈 문자열")


# ---------------------------------------------------------------------------
# Python이 확정한 결과 (오케스트레이터에게 전달)
# ---------------------------------------------------------------------------
class PriceCandidate(BaseModel):
    store: str
    product_name: str
    price: int
    shipping_fee: int
    total_price: int
    quantity_text: str
    unit: str = Field(default="", description="단가 기준 단위 (ml/g/매/롤/개)")
    unit_price: float
    unit_price_label: str
    comparable: bool = Field(default=True, description="비교 기준 단위(comparison_unit)와 같아 단가를 비교할 수 있는지")
    maker: str | None
    source_url: str | None
    updated_at: str
    data_origin: Literal["web_refreshed", "db_cache", "stale_cache"]
    source_type: str = "web_search"
    selection_reason: str


class ReferencePrice(BaseModel):
    """비교 구매처는 아니지만 참고할 공공 시세 (KAMIS, 참가격의 다른 마트 등)."""
    source: str
    label: str
    price: int
    unit: str = ""
    note: str = ""


class PriceFindings(BaseModel):
    category: str
    data_status: Literal["cache_fresh", "refreshed", "partially_refreshed", "stale_only", "no_data"]
    refresh_reason: str
    web_searches: int
    records_saved: int
    candidates: list[PriceCandidate]
    unavailable_stores: list[UnavailableStore]
    notes: str
    reference_prices: list[ReferencePrice] = []
    comparison_unit: str | None = Field(default=None, description="단가 비교 기준 단위. 다른 단위 후보는 순위에서 제외")


def unit_base_label(unit: str | None) -> str:
    """'매' → '100매당', '롤' → '1롤당' (calc_tools의 단위별 기준 묶음과 같게)."""
    if not unit:
        return "같은 단위당"
    base = STANDARD_BASE_SIZE.get(unit, 1.0)
    return f"{int(base) if float(base).is_integer() else base}{unit}당"


def pick_comparison_unit(units: list[str]) -> str | None:
    """가장 많은 후보가 쓰는 단위를 비교 기준으로 삼는다 (동률이면 먼저 나온 단위)."""
    if not units:
        return None
    counts = Counter(units)
    best = max(counts.values())
    return next(u for u in units if counts[u] == best)


# ---------------------------------------------------------------------------
# 실행 결과 분석
# ---------------------------------------------------------------------------
def _tool_outputs(run_result: Any, tool_name: str) -> list[Any]:
    """new_items에서 특정 함수 Tool의 출력(dict로 파싱)만 순서대로 모은다."""
    call_names: dict[str, str] = {}
    outputs: list[Any] = []
    for item in getattr(run_result, "new_items", []):
        if isinstance(item, ToolCallItem):
            raw = item.raw_item
            call_id = getattr(raw, "call_id", None) or (raw.get("call_id") if isinstance(raw, dict) else None)
            name = getattr(raw, "name", None) or (raw.get("name") if isinstance(raw, dict) else None)
            if call_id and name:
                call_names[call_id] = name
        elif isinstance(item, ToolCallOutputItem):
            raw = item.raw_item
            call_id = raw.get("call_id") if isinstance(raw, dict) else getattr(raw, "call_id", None)
            if call_names.get(call_id) == tool_name:
                out = item.output
                if isinstance(out, str):
                    try:
                        out = json.loads(out)
                    except json.JSONDecodeError:
                        pass
                outputs.append(out)
    return outputs


def count_web_searches(run_result: Any) -> int:
    """OpenAI 호스티드 web_search_call + Gemini 모드의 함수 Tool web_search 호출 수."""
    n = 0
    for item in getattr(run_result, "new_items", []):
        if not isinstance(item, ToolCallItem):
            continue
        raw = item.raw_item
        if getattr(raw, "type", None) == "web_search_call" or getattr(raw, "name", None) == "web_search":
            n += 1
    return n


SAVE_TOOLS = ("upsert_price_record", "save_offer")


def count_saved_records(run_result: Any) -> int:
    return sum(1 for name in SAVE_TOOLS for o in _tool_outputs(run_result, name)
               if isinstance(o, dict) and o.get("ok"))


def _quantity_text(quantity: float, unit: str) -> str:
    q = f"{quantity:,.0f}" if float(quantity).is_integer() else f"{quantity:,.2f}"
    return f"총 {q}{unit}"


def _match(records: list[dict], store: str, name: str) -> dict | None:
    store_recs = [r for r in records if r["store"] == store]
    exact = [r for r in store_recs if r["product_name"] == name.strip()]
    if exact:
        return exact[0]
    partial = [r for r in store_recs if name and (name in r["product_name"] or r["product_name"] in name)]
    return partial[0] if len(partial) == 1 else None


def needs_retry(selection: PriceSelection | None, run_result: Any, force_refresh: bool) -> str | None:
    """재시도가 필요하면 그 이유(에이전트에게 줄 지시문)를 돌려준다."""
    if selection is None:
        return "PriceSelection 형식의 최종 결과가 없었다."
    db = get_cached_prices_impl(selection.category)
    saved = count_saved_records(run_result)
    if (db["is_stale"] or force_refresh) and saved == 0:
        targets = ", ".join(db["refresh_targets"] or TARGET_STORES)
        return (f"DB 데이터가 만료/부재({db['stale_reason']})인데 이번 실행에서 저장한 가격이 0건이다. "
                f"{targets}를 정형 검색 도구(있으면)나 web_search로 조사해, 확인된 상품을 save_offer 또는 "
                "upsert_price_record로 저장한 뒤 "
                "calculate_unit_price를 호출하라. 확인되지 않는 구매처는 unavailable_stores에 넣어라.")
    missing = [s for s in selection.selected if _match(db["records"], normalize_store(s.store), s.product_name) is None]
    if missing:
        names = "; ".join(f"{m.store}/{m.product_name}" for m in missing)
        return (f"고른 후보 중 DB에 없는 상품이 있다: {names}. 검색으로 확인한 상품이면 save_offer/upsert_price_record로 "
                "먼저 저장하고, 아니면 후보에서 빼라. selected에는 DB에 있는 상품명만 그대로 써라.")
    return None


def finalize(selection: PriceSelection, ctx: AgentRunContext, run_results: list[Any],
             initial_state: dict | None) -> PriceFindings:
    """LLM의 선택을 DB 레코드로 검증하고 숫자를 Python으로 채운다."""
    db = get_cached_prices_impl(selection.category)
    records = db["records"]
    started = parse_ts(ctx.run_started_at)

    def origin(rec: dict) -> str:
        if parse_ts(rec["updated_at"]) >= started:
            return "web_refreshed"
        return "stale_cache" if rec["is_stale"] else "db_cache"

    def to_candidate(rec: dict, reason: str) -> PriceCandidate:
        calc = compute_unit_price(rec["price"], rec["shipping_fee"] or 0, rec["quantity"], rec["unit"])
        return PriceCandidate(
            store=rec["store"], product_name=rec["product_name"], price=rec["price"],
            shipping_fee=rec["shipping_fee"] or 0, total_price=calc["total_price"],
            quantity_text=_quantity_text(rec["quantity"], rec["unit"]), unit=calc["unit"],
            unit_price=calc["unit_price"],
            unit_price_label=calc["unit_price_label"], maker=rec["maker"], source_url=rec["source_url"],
            updated_at=rec["updated_at"], data_origin=origin(rec),
            source_type=rec.get("source_type") or "web_search", selection_reason=reason,
        )

    unavailable = {normalize_store(u.store): u.reason for u in selection.unavailable_stores}
    chosen: dict[str, list[PriceCandidate]] = {}
    for sel in selection.selected:
        store = normalize_store(sel.store)
        rec = _match(records, store, sel.product_name)
        if rec is None or len(chosen.get(store, [])) >= MAX_PER_STORE:
            continue
        if any(c.product_name == rec["product_name"] for c in chosen.get(store, [])):
            continue
        chosen.setdefault(store, []).append(to_candidate(rec, sel.reason))

    # 에이전트가 언급하지 않았지만 DB에 레코드가 있는 구매처는 단위가격이 가장 낮은 상품으로 채운다.
    # 단위가 다르면 단가를 비교할 수 없으므로, 고른 후보와 같은 단위의 상품을 우선한다.
    picked_unit = pick_comparison_unit([c.unit for cs in chosen.values() for c in cs])
    for store in TARGET_STORES:
        if store in chosen or store in unavailable:
            continue
        store_recs = [r for r in records if r["store"] == store]
        same_unit = [r for r in store_recs if picked_unit and r["unit"] == picked_unit]
        if store_recs:
            chosen[store] = [to_candidate((same_unit or store_recs)[0], "DB에 저장된 해당 구매처 최저 단위가격 상품")]

    # 단가 순위는 같은 단위끼리만 의미가 있다 (100매당 vs 1롤당 비교 금지).
    all_candidates = [c for cs in chosen.values() for c in cs]
    comparison_unit = pick_comparison_unit([c.unit for c in all_candidates])
    for c in all_candidates:
        c.comparable = c.unit == comparison_unit
    candidates = sorted(all_candidates, key=lambda c: (not c.comparable, c.unit_price))
    notes = selection.notes
    excluded = [c for c in candidates if not c.comparable]
    if excluded:
        names = ", ".join(f"{c.store}({unit_base_label(c.unit)})" for c in excluded)
        notes = (notes + " " if notes else "") + (
            f"[서버] 단가 비교 기준은 {unit_base_label(comparison_unit)}입니다. "
            f"{names}는 단위가 달라 단가 순위에서 제외했습니다.")
    for store in TARGET_STORES:
        if store not in chosen:
            unavailable.setdefault(store, NOT_CARRIED)
    unavailable_list = [UnavailableStore(store=s, reason=r) for s, r in unavailable.items()
                        if s in TARGET_STORES and s not in chosen]

    origins = {c.data_origin for c in candidates}
    if not candidates:
        status = "no_data"
    elif "web_refreshed" in origins:
        status = "partially_refreshed" if "stale_cache" in origins else "refreshed"
    elif "stale_cache" in origins:
        status = "stale_only"
    else:
        status = "cache_fresh"

    reason = (initial_state or {}).get("stale_reason") or db["stale_reason"]
    return PriceFindings(
        category=db["category"], data_status=status, refresh_reason=reason,
        web_searches=sum(count_web_searches(r) for r in run_results),
        records_saved=sum(count_saved_records(r) for r in run_results),
        candidates=candidates, unavailable_stores=unavailable_list, notes=notes,
        reference_prices=[ReferencePrice(**r) for r in (ctx.reference_prices or [])][:12],
        comparison_unit=comparison_unit,
    )


BRANCH_LABELS = {
    "cache_fresh": "DB 캐시가 24시간 이내 → 웹 검색 없이 캐시 사용",
    "refreshed": "데이터 만료/부재 → 정형 소스·웹 검색으로 최신화 후 DB 저장",
    "partially_refreshed": "일부 구매처만 최신화, 나머지는 만료된 캐시 사용",
    "stale_only": "최신화 실패 → 만료된 캐시로 비교 (주의 필요)",
    "no_data": "검색으로도 가격을 확인하지 못함",
}


def log_findings(logger: RunLogger, agent_name: str, findings: PriceFindings) -> None:
    logger.log(agent_name, "branch", f"분기: {BRANCH_LABELS[findings.data_status]}",
               f"사유: {findings.refresh_reason} · 웹 검색 {findings.web_searches}회 · "
               f"DB 저장 {findings.records_saved}건 · 후보 {len(findings.candidates)}개")
    for u in findings.unavailable_stores:
        logger.log(agent_name, "info", f"{u.store}: {u.reason}")


async def complete_price_run(
    agent: Agent[Any],
    first_result: Any,
    ctx: AgentRunContext,
    logger: RunLogger,
    hooks: Any,
    force_refresh: bool,
    max_turns: int,
) -> PriceFindings | None:
    """첫 실행 결과를 검증하고 필요하면 1회 재실행한 뒤 PriceFindings를 확정한다."""
    results = [first_result]
    initial = _tool_outputs(first_result, "get_cached_prices")
    initial_state = initial[0] if initial and isinstance(initial[0], dict) else None

    selection = first_result.final_output if isinstance(first_result.final_output, PriceSelection) else None
    problem = needs_retry(selection, first_result, force_refresh)
    if problem:
        logger.log(agent.name, "branch", "검증 실패 → Price & DB Agent 재실행", problem)
        retry_input = first_result.to_input_list() + [
            {"role": "user", "content": f"[서버 검증 결과] {problem}"}
        ]
        second = await Runner.run(agent, retry_input, context=ctx, hooks=hooks, max_turns=max_turns)
        results.append(second)
        if isinstance(second.final_output, PriceSelection):
            selection = second.final_output

    if selection is None:
        return None
    findings = finalize(selection, ctx, results, initial_state)
    log_findings(logger, agent.name, findings)
    return findings
