"""모든 에이전트 실행이 공유하는 컨텍스트 (as_tool 중첩 실행에도 같은 객체가 전달된다)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from db.database import to_ts, utc_now


MAX_SOURCE_CALLS = 4


@dataclass
class AgentRunContext:
    # Orchestrator: 이번 대화에서 확인 질문을 이미 1회 했는지
    clarification_asked: bool = False
    # LoggingHooks가 WebSearchTool 호출을 볼 때마다 올린다. upsert_price_record가
    # 웹 검색 없이 저장하려는 시도를 막는 데 쓴다.
    web_search_count: int = 0
    # 사이드바 최신화처럼 캐시가 신선해도 웹 검색으로 다시 조사해야 하는 실행
    force_refresh: bool = False
    # 이 시각 이후에 갱신된 DB 레코드를 '이번 실행에서 웹 갱신'으로 판정한다 (UTC 문자열)
    run_started_at: str = field(default_factory=lambda: to_ts(utc_now()))
    # 마지막으로 확정된 PriceFindings (API 응답의 숫자를 LLM 전사값 대신 이 값으로 덮어쓴다)
    price_findings: Any = None
    # 이번 실행의 웹 검색 결과에 실제로 나온 URL. 저장되는 source_url은 이 안에 있어야 한다.
    seen_urls: set[str] = field(default_factory=set)
    # 정형 API·MCP 도구가 Python에서 확인한 상품 (offer_id → store/product_name/price/source_url/source_type)
    # 에이전트는 save_offer(offer_id, 수량)로만 저장할 수 있어 가격·URL을 옮겨 적다 틀릴 수 없다.
    verified_offers: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 구매처 비교 대상은 아니지만 참고할 공공 시세 (KAMIS, 참가격의 다른 마트 등)
    reference_prices: list[dict[str, Any]] = field(default_factory=list)

    # 정형 소스(API/MCP) 호출 기록: 같은 검색 반복·무한 호출 루프를 막는다
    source_calls: dict[str, list[str]] = field(default_factory=dict)

    def source_call_blocked(self, source: str, key: str) -> dict[str, Any] | None:
        """같은 인자의 재호출이나 소스별 한도(MAX_SOURCE_CALLS) 초과면 도구가 돌려줄 안내를 반환한다."""
        calls = self.source_calls.setdefault(source, [])
        if key in calls:
            return {"source": source, "status": "duplicate", "items": [],
                    "message": "이미 같은 검색을 했습니다. 이전 결과를 사용하고, 없는 구매처는 web_search로 보완하세요."}
        if len(calls) >= MAX_SOURCE_CALLS:
            return {"source": source, "status": "limit", "items": [],
                    "message": f"이번 실행의 {source} 호출 한도({MAX_SOURCE_CALLS}회)에 도달했습니다. "
                               "더 부르지 말고 web_search로 보완하세요."}
        calls.append(key)
        return None

    def register_offer(self, offer: dict[str, Any]) -> str:
        offer_id = f"{offer['source_type']}-{len(self.verified_offers) + 1}"
        self.verified_offers[offer_id] = dict(offer)
        if offer.get("source_url"):
            self.seen_urls.add(offer["source_url"])
        return offer_id
