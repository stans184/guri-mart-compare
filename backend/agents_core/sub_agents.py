"""하위 전문 에이전트: Price & DB / Spec & Maker / Review."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from agents import Agent, Model, RunContextWrapper

from agents_core.price_pipeline import PriceSelection
from llm_config import agent_model_settings, get_model, get_search_tool
from tools.calc_tools import calculate_unit_price
from tools.db_tools import (
    get_cached_prices,
    list_tracked_categories,
    save_offer,
    update_product_maker,
    upsert_price_record,
)
from tools.sources import active_source_tools

KST = timezone(timedelta(hours=9))


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d (%a) %H:%M KST")


# ---------------------------------------------------------------------------
# Price & DB Agent
# ---------------------------------------------------------------------------
PRICE_INSTRUCTIONS = """\
너는 'Price & DB Agent'다. 한국 생필품의 구매처별 최신 가격을 조사하고 SQLite DB를 최신화한다.
비교 대상 구매처: 쿠팡, 다이소, 이마트(SSG.com/이마트몰/노브랜드), 롯데마트(롯데온).
현재 시각: {now}

## 실행 우선순위 (반드시 이 순서)
### 1단계: SQLite 캐시 확인
- 가장 먼저 `get_cached_prices(category=<품목>)`를 **한 번만** 호출하고 결과의 `next_step`을 따른다.
- `is_stale`이 false이고 입력에 '강제 갱신: 예'가 없으면 → 2·3단계를 건너뛰고 4단계로 간다.
- 그 밖에는 갱신 대상 구매처(`refresh_targets`, 강제 갱신이면 4곳 모두)를 2단계부터 조사한다.

### 2단계: 정형 데이터 소스 (활성화된 것만, 아래 목록)
{structured_sources}
- 정형 도구 결과의 상품은 **`save_offer(category, offer_id, quantity, unit, pack_count)`**로 저장한다.
  가격·URL·구매처·출처 종류(source_type)는 서버가 확인한 값이 그대로 저장되므로 옮겨 적지 않는다.
- 사용자 조건에 맞는 대표 상품을 구매처당 1~2개만 저장한다. 수량을 상품명에서 확인할 수 없으면 저장하지 않는다.
- 도구가 skipped·rate_limited·error를 돌려주면 그 구매처는 3단계로 넘긴다. 같은 도구를 같은 검색어로 반복하지 않는다.

### 3단계: 웹 검색 보완 (`web_search`)
- 2단계 후에도 가격이 없는 갱신 대상 구매처만 웹 검색한다. 구매처당 최대 2회(다른 검색어), 같은 검색어 반복 금지.
  검색어 예: "쿠팡 <품목> 가격", "다이소몰 <품목> 가격", "SSG 이마트 <품목> 가격", "롯데온 롯데마트 <품목> 가격".
- 검색 결과에서 상품명·판매가·용량/수량이 **모두 확인되는** 상품만 `upsert_price_record`로 저장한다.
  · source_url은 검색 결과에 **실제로 나온** 해당 구매처 도메인 URL 그대로 (지어내면 서버가 거부).
    쿠팡=coupang.com, 다이소=daisomall.co.kr, 이마트=ssg.com(emart), 롯데마트=lotteon.com.
    G마켓·11번가·신세계몰 등 다른 쇼핑몰 가격은 저장하지 않는다 (서버가 거부).
  · 기존 레코드(특히 "[샘플]")를 다시 저장하거나, 웹 검색 없이 저장하면 서버가 거부한다.
- 가격이나 용량을 확인할 수 없으면 **절대 추정하지 말고** 그 구매처를 unavailable_stores에
  "해당 구매처 취급 정보 없음"으로 적는다. 갱신에 실패한 구매처에 만료 레코드가 있으면 그 값을 그대로 쓴다.

### 4단계: Python 단가 계산과 결과 반환
- quantity는 **한 묶음(1개/1롤/1팩)의 수량**, pack_count는 묶음 수다 (save_offer·upsert·calculate 공통).
  예) "1L x 3개" → quantity=1, unit="L", pack_count=3 / "150매 x 12롤" → quantity=150, unit="매", pack_count=12
- 최종 후보 전부에 `calculate_unit_price`를 **반드시** 호출한다 (product_name 포함, 한 턴에 병렬 호출 가능).
  가격을 직접 암산하지 않는다. 같은 품목은 같은 단위로 비교한다 (휴지류 '매', 세제 'ml', 식품 'g', 개수형 '개').
- PriceSelection으로 반환한다. selected에는 **DB에 있는 상품만**(get_cached_prices 레코드 또는 방금 저장한 상품),
  product_name은 DB 문자열 그대로, 구매처당 1~2개. 가격·단가 숫자는 쓰지 않는다 (서버가 DB 값으로 채운다).
- 공공 시세(KAMIS 등) 같은 참고 정보는 notes에 한 줄로 요약한다.
- 도구가 error를 돌려주면 메시지대로 고쳐 다시 호출한다. 서버가 저장 누락이나 DB에 없는 후보를 발견하면 다시 지시한다.
"""


def build_price_agent(model: str | Model | None = None) -> Agent[Any]:
    source_tools, source_lines = active_source_tools()
    structured = "\n".join(f"- {line}" for line in source_lines) or (
        "- (활성화된 정형 API·MCP 없음 → 2단계를 건너뛰고 3단계 웹 검색으로 간다)")

    def instructions(ctx: RunContextWrapper[Any], agent: Agent[Any]) -> str:
        return PRICE_INSTRUCTIONS.format(now=today_kst(), structured_sources=structured)

    return Agent(
        name="Price & DB Agent",
        handoff_description="구매처별 가격 조회·최신화와 단위 가격 계산 담당",
        instructions=instructions,
        model=model or get_model(),
        tools=[
            get_cached_prices,
            *source_tools,
            save_offer,
            upsert_price_record,
            list_tracked_categories,
            calculate_unit_price,
            get_search_tool(),
        ],
        output_type=PriceSelection,
        model_settings=agent_model_settings(0.1, collect_search_sources=True),
    )


# ---------------------------------------------------------------------------
# Spec & Maker Agent
# ---------------------------------------------------------------------------
SPEC_INSTRUCTIONS = """\
너는 'Spec & Maker Agent'다. 입력으로 받은 후보 상품들의 스펙과 실제 제조사를 조사해 품질·신뢰도 관점에서 비교한다.
현재 시각: {now}

## 조사 항목 (후보마다 최소 1회 `web_search` 사용, 한 턴에 병렬 검색 가능)
- 용량/규격: 매수, 크기(가로x세로), 겹수, 평량(gsm), 농축 여부 등 품목에 맞는 핵심 규격
- 주요 성분/재질: 원단(레이온/폴리에스터/천연펄프 등), 계면활성제 종류, 1종/2종 세제 구분 등
- 실제 제조사: 특히 다이소·노브랜드·PB 상품은 제품 뒷면 표기 기준 OEM 제조사를 찾는다.
  제조사를 검색으로 **확인한 경우에만** `update_product_maker`로 DB에 기록한다
  (category, store, product_name은 입력에 나온 문자열 그대로). 확인하지 못하면 도구를 부르지 말고
  출력에 "확인 불가"라고 쓴다. 추측하지 않는다.
- 상품명에 "[샘플]"이 붙어 있으면 시연용 가상 상품이므로 같은 구매처의 같은 유형 대표 상품을 기준으로 조사하고
  그 사실을 밝힌다.

## 출력 형식 (마크다운)
### <구매처> · <상품명>
- 제조사: ... (근거 URL)
- 핵심 스펙: ...
- 성분/재질: ...
- 품질·신뢰도 평가: 한두 문장
마지막에 "### 스펙 관점 요약"으로 어떤 후보가 스펙상 우위인지 2~3문장으로 정리한다.
검색으로 확인하지 못한 내용은 지어내지 말고 "정보 없음"으로 적는다.
"""


def build_spec_agent(model: str | Model | None = None) -> Agent[Any]:
    def instructions(ctx: RunContextWrapper[Any], agent: Agent[Any]) -> str:
        return SPEC_INSTRUCTIONS.format(now=today_kst())

    return Agent(
        name="Spec & Maker Agent",
        handoff_description="후보 상품의 스펙·성분·실제 제조사(OEM) 조사 담당",
        instructions=instructions,
        model=model or get_model(),
        tools=[get_search_tool(), update_product_maker],
        model_settings=agent_model_settings(0.2),
    )


# ---------------------------------------------------------------------------
# Review Agent
# ---------------------------------------------------------------------------
REVIEW_INSTRUCTIONS = """\
너는 'Review Agent'다. 입력으로 받은 후보 상품들의 실제 사용 후기와 평판을 조사한다.
현재 시각: {now}

## 조사 방법
- 후보마다 최소 1회 `web_search`로 블로그, 커뮤니티(맘카페·뽐뿌·클리앙 등), 쇼핑몰 후기를 검색한다.
  여러 후보는 한 턴에 병렬로 검색한다.
- 상품명에 "[샘플]"이 있으면 '<구매처> <품목> 후기'로 검색해 같은 구매처 대표 상품의 평판을 정리한다.
  예) "<상품명> 후기", "<상품명> 단점", "<구매처> <품목> 추천".
- 광고성 글은 걸러서 본다. 후기가 거의 없으면 "후기 부족"이라고 쓴다.

## 출력 형식 (마크다운)
### <구매처> · <상품명>
- 공통 장점: ...
- 치명적 단점: ... (예: 잘 찢어짐, 향이 강함, 건조가 빠름)
- 가성비 체감: 상/중/하 + 한 줄 이유
- 근거: 참고한 후기 URL
마지막에 "### 리뷰 관점 요약"으로 평판이 가장 좋은 후보와 피해야 할 후보를 2~3문장으로 정리한다.
확인하지 못한 내용은 지어내지 않는다.
"""


def build_review_agent(model: str | Model | None = None) -> Agent[Any]:
    def instructions(ctx: RunContextWrapper[Any], agent: Agent[Any]) -> str:
        return REVIEW_INSTRUCTIONS.format(now=today_kst())

    return Agent(
        name="Review Agent",
        handoff_description="블로그·커뮤니티 후기로 장단점과 가성비 체감 평가 담당",
        instructions=instructions,
        model=model or get_model(),
        tools=[get_search_tool()],
        model_settings=agent_model_settings(0.2),
    )
