"""리테일 MCP 서버 연결 (openai-agents `MCPServerStreamableHttp` + `MCPServerManager`).

- 다이소·올리브영·편의점 공개 MCP: `DAISO_MCP_ENABLED=true`일 때만 연결 (기본 URL https://mcp.aka.page/mcp, 키 불필요).
- 쿠팡 MCP(비공식): `COUPANG_MCP_URL`이 있을 때만 연결.

보안 설계
- MCP URL은 **서버 `.env`에서만** 읽는다. API 요청이나 프론트엔드 입력으로 URL을 받는 경로가 없다 (SSRF 차단).
  https만 허용하고(로컬 개발용 http://localhost 예외), URL 안의 사용자 정보(user:pass@)는 거부한다.
- MCP 서버의 도구를 에이전트에 그대로 붙이지 않는다. 서버 측 도구 설명·출력은 제3자 텍스트라 프롬프트
  인젝션 경로가 될 수 있으므로, 우리가 정의한 래퍼 Tool이 허용된 도구만 호출하고 상품명·가격만 추려서 넘긴다.
- 연결 실패·타임아웃은 기록만 하고 서버 기동은 계속된다 (웹 검색으로 Fallback).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Literal
from urllib.parse import quote, urlparse

from agents import FunctionTool, RunContextWrapper, function_tool
from agents.mcp import MCPServerManager, MCPServerStreamableHttp, create_static_tool_filter

from db.api_usage import cache_get, cache_put
from security import redact_text, redact_url

log = logging.getLogger("smart_mart.mcp")

DEFAULT_DAISO_MCP_URL = "https://mcp.aka.page/mcp"
DAISO_PRODUCT_URL = "https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo={id}"
CALL_TIMEOUT_SECONDS = 20.0
CACHE_HOURS = 6
MAX_ITEMS = 10

# 서비스별 검색어 인자 이름 (daiso-mcp search_products 스키마)
_QUERY_ARG = {"daiso": "query", "seveneleven": "query", "oliveyoung": "keyword", "gs25": "keyword", "emart24": "keyword"}
_SERVICE_LABEL = {"daiso": "다이소", "oliveyoung": "올리브영", "gs25": "GS25", "seveneleven": "세븐일레븐", "emart24": "이마트24"}

_state: dict[str, Any] = {"manager": None, "servers": {}, "coupang_tool": None}


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def validated_mcp_url(raw: str | None) -> str | None:
    """https URL만 허용 (http는 localhost만). 자격 증명이 박힌 URL은 거부한다."""
    if not raw or not raw.strip():
        return None
    url = raw.strip()
    p = urlparse(url)
    if p.username or p.password or not p.hostname:
        return None
    if p.scheme == "https" or (p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1"}):
        return url
    return None


def _daiso_url() -> str | None:
    if not _truthy(os.getenv("DAISO_MCP_ENABLED")):
        return None
    return validated_mcp_url(os.getenv("DAISO_MCP_URL") or DEFAULT_DAISO_MCP_URL)


def _coupang_url() -> str | None:
    return validated_mcp_url(os.getenv("COUPANG_MCP_URL"))


def mcp_status() -> dict[str, dict[str, bool]]:
    servers = _state["servers"]
    return {
        "daiso_mcp": {"configured": _daiso_url() is not None, "connected": "daiso_mcp" in servers},
        "coupang_mcp": {"configured": _coupang_url() is not None,
                        "connected": "coupang_mcp" in servers and _state["coupang_tool"] is not None},
    }


async def start_mcp_connections() -> None:
    """FastAPI lifespan에서 호출. 실패해도 예외를 밖으로 내보내지 않는다."""
    candidates: dict[str, MCPServerStreamableHttp] = {}
    daiso = _daiso_url()
    if daiso:
        candidates["daiso_mcp"] = MCPServerStreamableHttp(
            params={"url": daiso, "timeout": 10, "sse_read_timeout": 30},
            name="daiso_mcp", cache_tools_list=True, client_session_timeout_seconds=CALL_TIMEOUT_SECONDS,
            tool_filter=create_static_tool_filter(allowed_tool_names=["search_products"]),
        )
    elif os.getenv("DAISO_MCP_URL") and _truthy(os.getenv("DAISO_MCP_ENABLED")):
        log.warning("DAISO_MCP_URL이 https가 아니거나 형식이 잘못돼 연결하지 않습니다.")
    coupang = _coupang_url()
    if coupang:
        headers = {}
        if os.getenv("COUPANG_MCP_TOKEN"):
            headers["Authorization"] = f"Bearer {os.environ['COUPANG_MCP_TOKEN']}"
        candidates["coupang_mcp"] = MCPServerStreamableHttp(
            params={"url": coupang, "timeout": 10, "sse_read_timeout": 30, "headers": headers},
            name="coupang_mcp", cache_tools_list=True, client_session_timeout_seconds=CALL_TIMEOUT_SECONDS,
        )
    elif os.getenv("COUPANG_MCP_URL"):
        log.warning("COUPANG_MCP_URL이 https가 아니거나 형식이 잘못돼 연결하지 않습니다.")
    if not candidates:
        return

    try:
        manager = MCPServerManager(list(candidates.values()), connect_timeout_seconds=10,
                                   drop_failed_servers=True, strict=False)
        await manager.__aenter__()
    except BaseException as exc:  # noqa: BLE001 - 어떤 실패도 서버 기동을 막지 않는다
        log.warning("MCP 연결 초기화 실패: %s", type(exc).__name__)
        return
    _state["manager"] = manager
    active = {s.name for s in manager.active_servers}
    for name, server in candidates.items():
        if name in active:
            _state["servers"][name] = server
            log.info("MCP 연결됨: %s (%s)", name, redact_url(server.params["url"]))
        else:
            err = manager.errors.get(server) if hasattr(manager, "errors") else None
            log.warning("MCP 연결 실패: %s (%s)", name, type(err).__name__ if err else "unknown")

    if "coupang_mcp" in _state["servers"]:
        try:
            tools = await asyncio.wait_for(_state["servers"]["coupang_mcp"].list_tools(), CALL_TIMEOUT_SECONDS)
            names = [t.name for t in tools]
            _state["coupang_tool"] = next((n for n in names if "search" in n.lower() and "product" in n.lower()),
                                          next((n for n in names if "search" in n.lower()), None))
            if _state["coupang_tool"] is None:
                log.warning("쿠팡 MCP에서 상품 검색 도구를 찾지 못했습니다.")
        except BaseException as exc:  # noqa: BLE001
            log.warning("쿠팡 MCP 도구 목록 조회 실패: %s", type(exc).__name__)


async def stop_mcp_connections() -> None:
    manager = _state.get("manager")
    _state.update(manager=None, servers={}, coupang_tool=None)
    if manager is not None:
        try:
            await manager.__aexit__(None, None, None)
        except BaseException as exc:  # noqa: BLE001
            log.warning("MCP 연결 종료 중 오류: %s", type(exc).__name__)


# ---------------------------------------------------------------------------
# 결과 파싱
# ---------------------------------------------------------------------------
_NAME_KEYS = ("name", "goodsName", "itemName", "productName", "title", "shortItemName")
_PRICE_KEYS = ("price", "priceToPay", "salePrice", "productPrice", "sellPrice")
_URL_KEYS = ("url", "productUrl", "link", "product_url")
_ID_KEYS = ("id", "productId", "goodsNumber", "code", "itemCode")


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    return next((d[k] for k in keys if d.get(k) not in (None, "")), None)


def _iter_products(obj: Any, depth: int = 0):
    """중첩 JSON에서 상품명·가격을 가진 dict를 찾는다 (standard/raw 중복은 건너뜀)."""
    if depth > 5:
        return
    if isinstance(obj, dict):
        name, price = _first(obj, _NAME_KEYS), _first(obj, _PRICE_KEYS)
        if isinstance(name, str) and isinstance(price, (int, float)) and price > 0:
            yield obj
            return
        for k, v in obj.items():
            if k not in ("standard", "raw", "_meta"):
                yield from _iter_products(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_products(v, depth + 1)


def _payload(result: Any) -> Any:
    structured = getattr(result, "structuredContent", None)
    if structured:
        return structured
    for part in getattr(result, "content", None) or []:
        text = getattr(part, "text", None)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                continue
    return None


async def _call(server_key: str, tool: str, args: dict[str, Any]) -> tuple[Any, str | None]:
    server = _state["servers"].get(server_key)
    if server is None:
        return None, "MCP 서버가 연결되어 있지 않습니다 → web_search로 보완하세요."
    try:
        result = await asyncio.wait_for(server.call_tool(tool, args), CALL_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return None, "MCP 응답 시간 초과 → web_search로 보완하세요."
    except Exception as exc:  # noqa: BLE001
        log.warning("MCP 호출 실패(%s.%s): %s", server_key, tool, type(exc).__name__)
        return None, f"MCP 호출 실패({type(exc).__name__}) → web_search로 보완하세요."
    if getattr(result, "isError", False):
        return None, "MCP 도구가 오류를 돌려줬습니다 → web_search로 보완하세요."
    return _payload(result), None


def _clean_name(value: Any) -> str:
    return redact_text(" ".join(str(value).split()))[:120]


# ---------------------------------------------------------------------------
# 에이전트용 래퍼 Tool
# ---------------------------------------------------------------------------
async def search_retail_mcp_impl(ctx: Any, keyword: str, service: str) -> dict[str, Any]:
    keyword = " ".join(keyword.split())[:50]
    if service not in _QUERY_ARG:
        return {"source": "daiso_mcp", "status": "error", "items": [], "message": f"지원하지 않는 service: {service}"}
    blocked = ctx.source_call_blocked("daiso_mcp", f"{service}:{keyword}") if hasattr(ctx, "source_call_blocked") else None
    if blocked:
        return blocked
    cache_key = f"{service}:{keyword}"
    cached = cache_get("daiso_mcp", cache_key, CACHE_HOURS)
    if cached is not None:
        payload, err, status = cached["payload"], None, "cache"
    else:
        args: dict[str, Any] = {"service": service, _QUERY_ARG[service]: keyword}
        if service == "daiso":
            args["pageSize"] = MAX_ITEMS
        payload, err = await _call("daiso_mcp", "search_products", args)
        status = "ok"
        if err is None:
            cache_put("daiso_mcp", cache_key, payload)
    if err:
        return {"source": "daiso_mcp", "status": "error", "items": [], "message": err}

    items = []
    label = _SERVICE_LABEL[service]
    for p in list(_iter_products(payload))[:MAX_ITEMS]:
        name, price = _clean_name(_first(p, _NAME_KEYS)), int(_first(p, _PRICE_KEYS))
        sold_out = bool(p.get("soldOut")) or p.get("inStock") is False
        if service == "daiso":
            pid = str(_first(p, _ID_KEYS) or "")
            url = DAISO_PRODUCT_URL.format(id=quote(pid)) if pid.isdigit() else None
            offer = {"store": "다이소", "product_name": name, "price": price, "shipping_fee": 0,
                     "source_url": url, "source_type": "daiso_mcp"}
            offer_id = ctx.register_offer(offer) if hasattr(ctx, "register_offer") else None
            items.append({"offer_id": offer_id, "product_name": name, "price": price, "sold_out": sold_out})
        else:
            # 올리브영·편의점은 비교 대상 구매처가 아니므로 참고 시세로만 쓴다
            if hasattr(ctx, "reference_prices"):
                ctx.reference_prices.append({"source": f"{label}(MCP)", "label": name, "price": price,
                                             "unit": "", "note": "품절" if sold_out else ""})
            items.append({"product_name": name, "price": price, "reference_only": True})
    return {"source": "daiso_mcp", "service": label, "status": status, "items": items,
            "message": "" if items else "검색 결과에 가격이 있는 상품이 없습니다."}


@function_tool(name_override="search_daiso_mcp")
async def search_daiso_mcp(ctx: RunContextWrapper[Any],
                           keyword: str,
                           service: Literal["daiso", "oliveyoung", "gs25", "seveneleven", "emart24"] = "daiso") -> dict:
    """다이소·올리브영·편의점 공개 MCP로 상품명과 판매가를 조회한다 (키 불필요).

    service="daiso" 결과에는 offer_id가 있어 save_offer로 저장할 수 있다. 올리브영·편의점은 참고 시세로만 쓴다.

    Args:
        keyword: 검색어. 예) "키친타월", "주방세제".
        service: daiso(기본) / oliveyoung / gs25 / seveneleven / emart24.
    """
    return await search_retail_mcp_impl(ctx.context, keyword, service)


async def search_coupang_mcp_impl(ctx: Any, keyword: str) -> dict[str, Any]:
    tool = _state.get("coupang_tool")
    if tool is None:
        return {"source": "coupang_mcp", "status": "skipped", "items": [], "message": "쿠팡 MCP 미연결 → web_search로 보완하세요."}
    blocked = ctx.source_call_blocked("coupang_mcp", " ".join(keyword.split())) if hasattr(ctx, "source_call_blocked") else None
    if blocked:
        return blocked
    keyword = " ".join(keyword.split())[:50]
    payload, err = await _call("coupang_mcp", tool, {"keyword": keyword})
    if err:
        return {"source": "coupang_mcp", "status": "error", "items": [], "message": err}
    items = []
    for p in list(_iter_products(payload))[:MAX_ITEMS]:
        name, price = _clean_name(_first(p, _NAME_KEYS)), int(_first(p, _PRICE_KEYS))
        url = _first(p, _URL_KEYS)
        host = (urlparse(str(url)).hostname or "") if url else ""
        url = str(url) if host == "coupang.com" or host.endswith(".coupang.com") else None
        offer = {"store": "쿠팡", "product_name": name, "price": price, "shipping_fee": None,
                 "source_url": url, "source_type": "coupang_mcp"}
        offer_id = ctx.register_offer(offer) if hasattr(ctx, "register_offer") else None
        items.append({"offer_id": offer_id, "product_name": name, "price": price})
    return {"source": "coupang_mcp", "status": "ok", "items": items,
            "message": "" if items else "검색 결과에 가격이 있는 상품이 없습니다."}


@function_tool(name_override="search_coupang_mcp")
async def search_coupang_mcp(ctx: RunContextWrapper[Any], keyword: str) -> dict:
    """연결된 쿠팡 MCP 서버로 쿠팡 상품명과 판매가를 조회한다. 결과의 offer_id로 save_offer 저장.

    Args:
        keyword: 검색어. 예) "키친타월 대용량".
    """
    return await search_coupang_mcp_impl(ctx.context, keyword)


def mcp_price_tools() -> list[tuple[FunctionTool, str]]:
    status = mcp_status()
    out: list[tuple[FunctionTool, str]] = []
    if status["daiso_mcp"]["connected"]:
        out.append((search_daiso_mcp, "`search_daiso_mcp(keyword, service)`: 다이소 공개 MCP — 다이소몰 상품명·판매가 "
                    "(service=daiso → save_offer). 올리브영·편의점(service=oliveyoung/gs25/...)은 참고 시세"))
    if status["coupang_mcp"]["connected"]:
        out.append((search_coupang_mcp, "`search_coupang_mcp(keyword)`: 쿠팡 MCP — 쿠팡 상품명·판매가 → save_offer"))
    return out
