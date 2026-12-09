"""쿠팡 파트너스 상품 검색 API Tool.

- HMAC-SHA256 서명(CEA) 인증. 키는 서버 `.env`에서만 읽고 로그·응답에 남기지 않는다.
- 검색 API는 시간당 10회 제한이라 SQLite에 호출 시각을 기록해 **시간당 최대 9회**만 호출한다.
  한도에 닿으면 API를 부르지 않고 캐시(있으면)나 web_search 보완 안내를 돌려준다.
- 같은 검색어는 6시간 동안 캐시해서 한도를 아낀다.
- 키가 없으면 graceful skip.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from agents import RunContextWrapper, function_tool

from db.api_usage import cache_get, cache_put, try_acquire
from security import describe_http_error, redact_text

log = logging.getLogger("smart_mart.coupang")

PROVIDER = "coupang_partners"
API_HOST = "https://api-gateway.coupang.com"
SEARCH_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search"
MAX_CALLS_PER_HOUR = 9          # 공식 한도 10회/시간보다 1회 여유
CACHE_HOURS = 6
RESULT_LIMIT = 10
MAX_KEYWORD_LENGTH = 50
PARTNERS_DISCLOSURE = "쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받을 수 있습니다."


def coupang_partners_configured() -> bool:
    return bool(os.getenv("COUPANG_ACCESS_KEY") and os.getenv("COUPANG_SECRET_KEY"))


def signed_authorization(method: str, path: str, query: str, access_key: str, secret_key: str,
                         now: time.struct_time | None = None) -> str:
    """쿠팡 Open API CEA 서명 헤더. message = signed-date + method + path + query."""
    t = now or time.gmtime()
    signed_date = time.strftime("%y%m%d", t) + "T" + time.strftime("%H%M%S", t) + "Z"
    message = signed_date + method + path + query
    signature = hmac.new(secret_key.encode(), message.encode(), hashlib.sha256).hexdigest()
    return f"CEA algorithm=HmacSHA256, access-key={access_key}, signed-date={signed_date}, signature={signature}"


def _normalize_items(data: Any) -> list[dict[str, Any]]:
    body = data.get("data") if isinstance(data, dict) else None
    products = body.get("productData") if isinstance(body, dict) else body
    items = []
    for p in products or []:
        if not isinstance(p, dict):
            continue
        name, price, url = p.get("productName"), p.get("productPrice"), p.get("productUrl")
        if not name or not isinstance(price, (int, float)) or not url:
            continue
        items.append({
            "store": "쿠팡",
            "product_name": str(name).strip(),
            "price": int(price),
            "shipping_fee": 0 if p.get("isFreeShipping") else None,
            "is_rocket": bool(p.get("isRocket")),
            "source_url": str(url),
            "source_type": "coupang_api",
        })
    return items


async def fetch_coupang_products(keyword: str) -> dict[str, Any]:
    """API 호출 (한도·캐시 적용). 반환: {status, items, message, remaining_calls}."""
    if not coupang_partners_configured():
        return {"status": "skipped", "items": [],
                "message": "COUPANG_ACCESS_KEY/COUPANG_SECRET_KEY 미설정 → 쿠팡은 web_search로 보완하세요."}
    keyword = " ".join(keyword.split())[:MAX_KEYWORD_LENGTH]
    if not keyword:
        return {"status": "error", "items": [], "message": "검색어가 비어 있습니다."}

    cached = cache_get(PROVIDER, keyword, CACHE_HOURS)
    if cached is not None:
        return {"status": "cache", "items": cached["payload"], "fetched_at": cached["fetched_at"],
                "message": f"{CACHE_HOURS}시간 이내 같은 검색어 결과(캐시)"}

    allowed, remaining = try_acquire(PROVIDER, MAX_CALLS_PER_HOUR)
    if not allowed:
        return {"status": "rate_limited", "items": [],
                "message": f"쿠팡 파트너스 검색 API 시간당 한도({MAX_CALLS_PER_HOUR}회)에 도달해 호출하지 않았습니다. "
                "쿠팡 가격은 DB 캐시나 web_search로 보완하세요."}

    query = urlencode({"keyword": keyword, "limit": RESULT_LIMIT}, quote_via=quote)
    auth = signed_authorization("GET", SEARCH_PATH, query, os.environ["COUPANG_ACCESS_KEY"],
                                os.environ["COUPANG_SECRET_KEY"])
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{API_HOST}{SEARCH_PATH}?{query}",
                                    headers={"Authorization": auth, "Content-Type": "application/json"})
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001 - 서명 헤더가 담긴 요청 정보를 노출하지 않는다
        msg = describe_http_error(exc, "쿠팡 파트너스 API")
        log.warning(msg)
        return {"status": "error", "items": [], "message": msg + " → web_search로 보완하세요."}

    if str(data.get("rCode", "0")) != "0":
        msg = redact_text(str(data.get("rMessage") or "알 수 없는 오류"))[:200]
        return {"status": "error", "items": [], "message": f"쿠팡 파트너스 API 오류: {msg}"}
    items = _normalize_items(data)
    cache_put(PROVIDER, keyword, items)
    return {"status": "ok", "items": items, "remaining_calls": remaining}


@function_tool(name_override="search_coupang_partners")
async def search_coupang_partners(ctx: RunContextWrapper[Any], keyword: str) -> dict:
    """쿠팡 파트너스 상품 검색 API로 쿠팡 상품명·판매가·무료배송 여부·상품 URL을 조회한다 (시간당 호출 한도 있음).

    결과의 각 상품에는 offer_id가 있다. 비교에 쓸 상품은 save_offer(offer_id, quantity, unit, pack_count)로 저장한다.

    Args:
        keyword: 검색어. 품목과 핵심 조건만. 예) "키친타월 대용량", "주방세제 리필".
    """
    state = ctx.context
    blocked = state.source_call_blocked("coupang_api", " ".join(keyword.split())) if hasattr(state, "source_call_blocked") else None
    if blocked:
        return blocked
    result = await fetch_coupang_products(keyword)
    out_items = []
    for item in result["items"][:RESULT_LIMIT]:
        offer_id = state.register_offer(item) if hasattr(state, "register_offer") else None
        out_items.append({"offer_id": offer_id, "product_name": item["product_name"], "price": item["price"],
                          "free_shipping": item["shipping_fee"] == 0, "rocket": item["is_rocket"]})
    return {"source": "coupang_api", "status": result["status"], "message": result.get("message", ""),
            "items": out_items}
