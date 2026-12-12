"""FastAPI 요청/응답 스키마 (frontend/src/types/api.ts와 1:1 대응)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 프론트가 crypto.randomUUID()로 만든 값 (영문·숫자·하이픈·밑줄만)
SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
MAX_QUERY_LENGTH = 100


def _clean_text(value: str) -> str:
    # 제어 문자를 없애고 공백을 정리한다
    return " ".join("".join(ch for ch in value if ch.isprintable() or ch == " ").split())


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)
    message: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH, description="검색어/답변 (최대 100자)")

    @field_validator("message")
    @classmethod
    def _message(cls, v: str) -> str:
        v = _clean_text(v)
        if not v:
            raise ValueError("메시지가 비어 있습니다.")
        return v


class AgentLog(BaseModel):
    elapsed: float = Field(description="실행 시작 후 경과 초")
    agent: str
    kind: Literal["agent_start", "agent_end", "tool_call", "tool_result", "web_search",
                  "branch", "info", "error"]
    action: str
    detail: str = ""


class SourceLink(BaseModel):
    title: str
    url: str


class Recommendation(BaseModel):
    best_store: str
    product_name: str
    reason: str
    total_price: int | None = None
    unit_price_text: str | None = None


class Comparison(BaseModel):
    store: str
    product_name: str | None
    price: int | None
    shipping_fee: int | None
    total_price: int | None = None
    unit_price_text: str | None
    maker: str | None
    pros: str
    cons: str
    source_url: str | None
    available: bool = True
    availability: str = "취급"
    data_origin: str | None = None
    source_type: str | None = None
    unit_price: float | None = Field(default=None, description="Python이 계산한 기준 단위당 가격")
    is_lowest_unit_price: bool = False
    is_top_pick: bool = False


class ReferencePrice(BaseModel):
    source: str
    label: str
    price: int
    unit: str = ""
    note: str = ""


class Analysis(BaseModel):
    price: str
    spec: str
    review: str


class ChatResponse(BaseModel):
    session_id: str
    status: Literal["needs_clarification", "completed"]
    reply: str
    clarification_options: list[str] = []
    category: str | None = None
    user_conditions: str | None = None
    recommendation: Recommendation | None = None
    comparisons: list[Comparison] = []
    analysis: Analysis | None = None
    caveats: list[str] = []
    agent_logs: list[AgentLog] = []
    sources: list[SourceLink] = []
    reference_prices: list[ReferencePrice] = []
    total_tokens: int = 0
    elapsed_seconds: float = 0


class ChatResultResponse(BaseModel):
    """마지막 분석 결과 재조회 (모바일에서 응답 연결이 끊긴 경우 복구용)."""
    session_id: str
    state: Literal["none", "running", "completed", "failed"]
    message: str | None = None
    result: ChatResponse | None = None
    error: str | None = None
    error_status: int | None = None


class LiveLogsResponse(BaseModel):
    session_id: str
    running: bool
    total: int
    events: list[AgentLog]


class ProductRecord(BaseModel):
    id: int
    category: str
    store: str
    product_name: str
    price: int
    shipping_fee: int | None
    quantity: float
    unit: str
    unit_price: float | None
    maker: str | None
    source_url: str | None
    source_type: str | None = None
    updated_at: str = Field(description="UTC 'YYYY-MM-DD HH:MM:SS'")
    age_hours: float
    is_stale: bool


class CategorySummary(BaseModel):
    category: str
    product_count: int
    stores: list[str]
    last_updated: str
    oldest_updated: str
    oldest_age_hours: float
    is_stale: bool


class PricesResponse(BaseModel):
    products: list[ProductRecord]
    categories: list[CategorySummary]
    last_updated: str | None
    max_age_hours: int


class RefreshRequest(BaseModel):
    category: str | None = Field(default=None, max_length=30)

    @field_validator("category")
    @classmethod
    def _category(cls, v: str | None) -> str | None:
        return _clean_text(v) or None if v is not None else None


class RefreshCategoryResult(BaseModel):
    category: str
    ok: bool
    data_status: str | None = None
    refreshed_records: int = 0
    unavailable_stores: list[str] = []
    error: str | None = None


class RefreshResponse(BaseModel):
    refreshed_count: int
    results: list[RefreshCategoryResult]
    agent_logs: list[AgentLog]
    products: list[ProductRecord]
    categories: list[CategorySummary]
    elapsed_seconds: float


class SeedResponse(BaseModel):
    inserted: int
    categories: list[CategorySummary]


class HealthResponse(BaseModel):
    status: str
    provider: Literal["openai", "gemini"]
    model: str
    llm_configured: bool


class LlmStatus(BaseModel):
    provider: Literal["openai", "gemini"]
    model: str
    configured: bool


class SourceStatus(BaseModel):
    configured: bool
    connected: bool | None = None


class ConfigResponse(BaseModel):
    """키 값은 절대 담지 않는다. 불리언 상태와 모델명만."""
    llm: LlmStatus
    sources: dict[str, SourceStatus]
