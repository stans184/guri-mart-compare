"""LLM 프로바이더 스위치 (`.env`의 LLM_PROVIDER = openai | gemini).

- openai: Responses API 모델 이름(str)과 OpenAI 호스티드 `WebSearchTool`을 쓴다.
- gemini: Gemini의 OpenAI 호환 엔드포인트를 `OpenAIChatCompletionsModel`로 감싸 쓰고,
  웹 검색은 google-genai의 Google Search Grounding을 `@function_tool`(이름 `web_search`)로 감싼다.

에이전트 코드는 `get_model()`, `get_search_tool()`, `agent_model_settings()`만 부르면 되고,
프로바이더별 차이는 이 파일 안에서 끝난다.
"""

from __future__ import annotations

import asyncio
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from agents import (
    Model,
    ModelSettings,
    OpenAIChatCompletionsModel,
    RunContextWrapper,
    Tool,
    WebSearchTool,
    function_tool,
    set_tracing_disabled,
)
from dotenv import load_dotenv
from openai import AsyncOpenAI

from security import describe_http_error

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

log = logging.getLogger("smart_mart.llm")

Provider = Literal["openai", "gemini"]
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

# 모델 호출 1회의 상한 (웹 검색이 많은 응답이 수 분씩 멈추는 것을 막는다)
LLM_CALL_TIMEOUT_SECONDS = 150.0
# OpenAI: 응답 1회에서 허용할 내장 Tool(웹 검색) 호출 수
MAX_SEARCHES_PER_RESPONSE = 8
# Gemini: 에이전트 실행 1회(컨텍스트 공유)에서 허용할 web_search 호출 수
MAX_SEARCHES_PER_RUN = 16


def get_provider() -> Provider:
    value = (os.getenv("LLM_PROVIDER") or "openai").strip().lower()
    if value not in ("openai", "gemini"):
        log.warning("알 수 없는 LLM_PROVIDER 값 → openai로 동작합니다.")
        return "openai"
    return value  # type: ignore[return-value]


def get_model_name() -> str:
    if get_provider() == "gemini":
        return os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
    return os.getenv("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL


def is_llm_configured() -> bool:
    key = "GEMINI_API_KEY" if get_provider() == "gemini" else "OPENAI_API_KEY"
    return bool(os.getenv(key))


def missing_llm_key_name() -> str:
    return "GEMINI_API_KEY" if get_provider() == "gemini" else "OPENAI_API_KEY"


@lru_cache(maxsize=4)
def _gemini_chat_model(model_name: str, api_key: str) -> OpenAIChatCompletionsModel:
    client = AsyncOpenAI(base_url=GEMINI_OPENAI_BASE_URL, api_key=api_key, max_retries=1)
    return OpenAIChatCompletionsModel(model=model_name, openai_client=client)


def get_model() -> str | Model:
    """openai → 모델 이름 문자열, gemini → OpenAI 호환 엔드포인트용 Chat Completions 모델."""
    if get_provider() == "gemini":
        # 트레이스 업로드는 OpenAI 키를 요구하므로 Gemini 모드에서는 끈다.
        set_tracing_disabled(True)
        return _gemini_chat_model(get_model_name(), os.getenv("GEMINI_API_KEY", ""))
    return get_model_name()


def agent_model_settings(temperature: float, *, collect_search_sources: bool = False,
                         timeout: float = LLM_CALL_TIMEOUT_SECONDS) -> ModelSettings:
    """프로바이더별로 지원되는 설정만 넣는다.

    response_include·max_tool_calls는 OpenAI Responses API 전용이라 Gemini(Chat Completions)에는
    보내지 않는다. Gemini의 검색 횟수 상한은 web_search Tool이 직접 센다.
    """
    if get_provider() == "openai":
        return ModelSettings(
            temperature=temperature,
            timeout=timeout,
            # 검색 결과 URL 목록을 받아 와 source_url 검증(지어낸 URL 차단)에 쓴다
            response_include=["web_search_call.action.sources"] if collect_search_sources else None,
            extra_args={"max_tool_calls": MAX_SEARCHES_PER_RESPONSE},
        )
    return ModelSettings(temperature=temperature, timeout=timeout)


# ---------------------------------------------------------------------------
# 웹 검색 Tool
# ---------------------------------------------------------------------------
def _openai_web_search() -> WebSearchTool:
    return WebSearchTool(
        user_location={"type": "approximate", "country": "KR", "city": "Seoul", "timezone": "Asia/Seoul"},
        search_context_size="medium",
    )


# Grounding 출처 URI는 Google 리디렉트 주소다. 이 호스트에만 HEAD 요청을 보내 Location 헤더로
# 원래 URL을 알아낸다 (리디렉트를 따라가지 않으므로 임의의 외부 주소로 요청이 나가지 않는다).
_GROUNDING_REDIRECT_HOSTS = {"vertexaisearch.cloud.google.com"}


async def _resolve_grounding_uri(client: httpx.AsyncClient, uri: str) -> str | None:
    host = (urlparse(uri).hostname or "").lower()
    if host not in _GROUNDING_REDIRECT_HOSTS:
        return uri if uri.startswith(("http://", "https://")) else None
    try:
        resp = await client.head(uri, follow_redirects=False)
        location = resp.headers.get("location", "")
        return location if location.startswith(("http://", "https://")) else None
    except httpx.HTTPError:
        return None


async def gemini_grounded_search(query: str) -> dict[str, Any]:
    """Google Search Grounding으로 검색하고 요약과 출처(제목·URL)를 돌려준다."""
    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return {"error": "GEMINI_API_KEY가 설정되지 않아 웹 검색을 할 수 없습니다."}
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))
    prompt = (
        "다음 검색어로 한국 웹을 검색해, 판매처(쇼핑몰)별 상품명·판매가·용량/수량·배송비를 "
        "검색 결과에 나온 그대로 요약하라. 확인되지 않는 값은 쓰지 마라.\n검색어: " + query
    )
    try:
        resp = await client.aio.models.generate_content(
            model=os.getenv("GEMINI_SEARCH_MODEL") or get_model_name(),
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.1,
            ),
        )
    except Exception as exc:  # noqa: BLE001 - 키가 담긴 요청 정보를 노출하지 않는다
        return {"error": describe_http_error(exc, "Gemini 검색")}

    cand = (resp.candidates or [None])[0]
    meta = getattr(cand, "grounding_metadata", None)
    chunks = list(getattr(meta, "grounding_chunks", None) or [])
    raw = [(getattr(c.web, "title", "") or "", getattr(c.web, "uri", "") or "") for c in chunks if c.web]
    async with httpx.AsyncClient(timeout=5.0) as http:
        resolved = await asyncio.gather(*(_resolve_grounding_uri(http, uri) for _, uri in raw))
    sources = [{"title": title or (urlparse(url).hostname or url), "url": url}
               for (title, _), url in zip(raw, resolved) if url]
    return {
        "query": query,
        "summary": (resp.text or "")[:3000],
        "search_queries": list(getattr(meta, "web_search_queries", None) or []),
        "sources": sources,
    }


@function_tool(name_override="web_search")
async def gemini_web_search(ctx: RunContextWrapper[Any], query: str) -> dict[str, Any]:
    """웹(Google 검색)에서 상품 가격·스펙·후기를 찾는다. 결과의 sources에 실제 출처 제목과 URL이 있다.

    Args:
        query: 검색어. 예) "쿠팡 키친타월 가격", "다이소 주방세제 제조사".
    """
    state = ctx.context
    if state is not None and getattr(state, "web_search_count", 0) >= MAX_SEARCHES_PER_RUN:
        return {"error": f"이번 실행의 웹 검색 한도({MAX_SEARCHES_PER_RUN}회)를 넘었습니다. 지금까지의 결과로 진행하세요."}
    result = await gemini_grounded_search(query)
    if state is not None and "error" not in result:
        if hasattr(state, "web_search_count"):
            state.web_search_count += 1
        if hasattr(state, "seen_urls"):
            state.seen_urls.update(s["url"] for s in result["sources"])
    return result


def get_search_tool() -> Tool:
    return gemini_web_search if get_provider() == "gemini" else _openai_web_search()


# ---------------------------------------------------------------------------
# /api/config
# ---------------------------------------------------------------------------
def get_system_config() -> dict[str, Any]:
    """현재 LLM과 데이터 소스별 활성화 여부. 키 값·마스킹 문자열은 절대 넣지 않는다 (불리언만)."""
    from tools.coupang_source import coupang_partners_configured
    from tools.mcp_connectors import mcp_status
    from tools.public_mart_apis import public_api_status

    mcp = mcp_status()
    public = public_api_status()
    sources = {
        "web_search": {"configured": is_llm_configured()},
        "coupang_partners": {"configured": coupang_partners_configured()},
        "champrice": {"configured": public["champrice"]},
        "kamis": {"configured": public["kamis"]},
        "local_price": {"configured": public["local_price"]},
        "daiso_mcp": {"configured": mcp["daiso_mcp"]["configured"], "connected": mcp["daiso_mcp"]["connected"]},
        "coupang_mcp": {"configured": mcp["coupang_mcp"]["configured"], "connected": mcp["coupang_mcp"]["connected"]},
    }
    return {
        "llm": {"provider": get_provider(), "model": get_model_name(), "configured": is_llm_configured()},
        "sources": sources,
    }
