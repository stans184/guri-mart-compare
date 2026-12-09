"""데이터 소스·LLM 스위치·보안 유틸 테스트 (외부 네트워크 호출 없음)."""

import asyncio
import json
import time

import httpx
import pytest

from agents_core.context import AgentRunContext
from db.api_usage import cache_get, cache_put, calls_in_window, try_acquire
from tools import coupang_source as cp
from tools.db_tools import get_cached_prices_impl


# ---------------------------------------------------------------------------
# 쿠팡 Rate Limiter (시간당 9회)
# ---------------------------------------------------------------------------
def test_rate_limiter_allows_nine_calls_per_hour():
    results = [try_acquire("coupang_partners", 9) for _ in range(10)]
    assert [ok for ok, _ in results] == [True] * 9 + [False]
    assert results[0][1] == 8 and results[8][1] == 0
    assert calls_in_window("coupang_partners") == 9
    # 다른 provider 한도와 섞이지 않는다
    assert try_acquire("other", 9)[0] is True


def test_rate_limiter_window_expires(monkeypatch):
    from datetime import timedelta

    import db.api_usage as usage

    for _ in range(9):
        assert try_acquire("coupang_partners", 9)[0]
    assert try_acquire("coupang_partners", 9)[0] is False
    real_now = usage.utc_now
    monkeypatch.setattr(usage, "utc_now", lambda: real_now() + timedelta(hours=1, seconds=1))
    assert try_acquire("coupang_partners", 9)[0] is True


def test_api_cache_roundtrip():
    assert cache_get("p", "k", 6) is None
    cache_put("p", "k", [{"a": 1}])
    assert cache_get("p", "k", 6)["payload"] == [{"a": 1}]


# ---------------------------------------------------------------------------
# 쿠팡 파트너스 API
# ---------------------------------------------------------------------------
def test_hmac_authorization_format():
    t = time.strptime("2026-12-09 01:02:03", "%Y-%m-%d %H:%M:%S")
    auth = cp.signed_authorization("GET", cp.SEARCH_PATH, "keyword=a&limit=10", "AK", "SK", now=t)
    assert auth.startswith("CEA algorithm=HmacSHA256, access-key=AK, signed-date=261209T010203Z, signature=")
    import hashlib
    import hmac

    expected = hmac.new(b"SK", ("261209T010203Z" + "GET" + cp.SEARCH_PATH + "keyword=a&limit=10").encode(),
                        hashlib.sha256).hexdigest()
    assert auth.endswith(expected)


def test_coupang_skips_without_keys(monkeypatch):
    monkeypatch.delenv("COUPANG_ACCESS_KEY", raising=False)
    monkeypatch.delenv("COUPANG_SECRET_KEY", raising=False)
    out = asyncio.run(cp.fetch_coupang_products("키친타월"))
    assert out["status"] == "skipped" and out["items"] == []


class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", "https://api-gateway.coupang.com/x?keyword=a")
            raise httpx.HTTPStatusError("boom", request=req, response=httpx.Response(self.status_code, request=req))

    def json(self):
        return self._payload


def _patch_http(monkeypatch, payload, status=200, calls=None):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            if calls is not None:
                calls.append({"url": url, "headers": headers})
            return _FakeResp(payload, status)

    monkeypatch.setattr(cp.httpx, "AsyncClient", FakeClient)


PAYLOAD = {"rCode": "0", "rMessage": "", "data": {"productData": [
    {"productId": 1, "productName": "깨끗한나라 키친타월 150매 x 6롤", "productPrice": 8900,
     "productUrl": "https://link.coupang.com/re/AFFSDP?pageKey=1", "isRocket": True, "isFreeShipping": True},
    {"productId": 2, "productName": "이름만 있고 가격 없음", "productUrl": "https://link.coupang.com/x"},
]}}


def test_coupang_search_registers_offers_and_caches(monkeypatch):
    monkeypatch.setenv("COUPANG_ACCESS_KEY", "AK")
    monkeypatch.setenv("COUPANG_SECRET_KEY", "SK")
    calls: list = []
    _patch_http(monkeypatch, PAYLOAD, calls=calls)
    out = asyncio.run(cp.fetch_coupang_products("키친타월"))
    assert out["status"] == "ok" and len(out["items"]) == 1
    assert out["items"][0]["source_type"] == "coupang_api" and out["items"][0]["shipping_fee"] == 0
    assert calls[0]["headers"]["Authorization"].startswith("CEA algorithm=HmacSHA256, access-key=AK")
    # 같은 검색어는 캐시 → API를 다시 부르지 않는다
    again = asyncio.run(cp.fetch_coupang_products("키친타월"))
    assert again["status"] == "cache" and len(calls) == 1


def test_coupang_rate_limit_returns_fallback(monkeypatch):
    monkeypatch.setenv("COUPANG_ACCESS_KEY", "AK")
    monkeypatch.setenv("COUPANG_SECRET_KEY", "SK")
    calls: list = []
    _patch_http(monkeypatch, PAYLOAD, calls=calls)
    for i in range(9):
        assert asyncio.run(cp.fetch_coupang_products(f"품목{i}"))["status"] == "ok"
    out = asyncio.run(cp.fetch_coupang_products("품목10"))
    assert out["status"] == "rate_limited" and "web_search" in out["message"]
    assert len(calls) == 9  # 10번째는 API를 호출하지 않았다


def test_coupang_http_error_hides_url_and_signature(monkeypatch):
    monkeypatch.setenv("COUPANG_ACCESS_KEY", "AK-very-secret")
    monkeypatch.setenv("COUPANG_SECRET_KEY", "SK-very-secret")
    _patch_http(monkeypatch, {}, status=401)
    out = asyncio.run(cp.fetch_coupang_products("키친타월"))
    text = json.dumps(out, ensure_ascii=False)
    assert out["status"] == "error" and "HTTP 401" in text
    assert "AK-very-secret" not in text and "api-gateway" not in text and "signature" not in text


def test_save_offer_uses_server_verified_values():
    from tools.db_tools import save_offer

    ctx = AgentRunContext()
    offer_id = ctx.register_offer({
        "store": "쿠팡", "product_name": "깨끗한나라 키친타월 150매 x 6롤", "price": 8900, "shipping_fee": 0,
        "source_url": "https://link.coupang.com/re/AFFSDP?pageKey=1", "source_type": "coupang_api",
    })

    class Wrapper:
        context = ctx

    fn = save_offer.on_invoke_tool
    args = json.dumps({"category": "키친타월", "offer_id": offer_id, "quantity": 150, "unit": "매", "pack_count": 6})
    out = asyncio.run(fn(_tool_ctx(ctx, "save_offer", args), args))
    data = out if isinstance(out, dict) else json.loads(out) if out.startswith("{") else eval(out)  # noqa: S307
    assert data["ok"] is True and data["record"]["source_type"] == "coupang_api"
    rec = get_cached_prices_impl("키친타월")["records"][0]
    assert rec["price"] == 8900 and rec["source_type"] == "coupang_api"

    bad = json.dumps({"category": "키친타월", "offer_id": "coupang_api-99", "quantity": 150, "unit": "매"})
    out = asyncio.run(fn(_tool_ctx(ctx, "save_offer", bad), bad))
    assert "offer_id" in str(out)


def _tool_ctx(ctx, name, args):
    from agents.tool_context import ToolContext

    return ToolContext(context=ctx, tool_name=name, tool_call_id="call_1", tool_arguments=args)


# ---------------------------------------------------------------------------
# LLM 프로바이더 스위치
# ---------------------------------------------------------------------------
def test_llm_switch_openai(monkeypatch):
    import llm_config
    from agents import WebSearchTool

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert llm_config.get_model() == "gpt-4o-mini"
    assert isinstance(llm_config.get_search_tool(), WebSearchTool)
    ms = llm_config.agent_model_settings(0.1, collect_search_sources=True)
    assert ms.response_include == ["web_search_call.action.sources"] and ms.extra_args == {"max_tool_calls": 8}


def test_llm_switch_gemini(monkeypatch):
    import llm_config
    from agents import FunctionTool, OpenAIChatCompletionsModel

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    model = llm_config.get_model()
    assert isinstance(model, OpenAIChatCompletionsModel)
    assert model.model == "gemini-4-hydrogen"
    assert str(model._client.base_url) == llm_config.GEMINI_OPENAI_BASE_URL
    tool = llm_config.get_search_tool()
    assert isinstance(tool, FunctionTool) and tool.name == "web_search"
    ms = llm_config.agent_model_settings(0.1, collect_search_sources=True)
    assert ms.response_include is None and ms.extra_args is None
    # 에이전트 전체가 Gemini 설정으로 조립되는지 (네트워크 호출 없음)
    from agents_core.orchestrator import build_orchestrator
    from agents_core.run_logger import RunLogger

    orch, _ = build_orchestrator(RunLogger())
    assert isinstance(orch.model, OpenAIChatCompletionsModel)


def test_invalid_provider_falls_back_to_openai(monkeypatch):
    import llm_config

    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert llm_config.get_provider() == "openai"


def test_gemini_search_resolves_redirects_and_records_urls(monkeypatch):
    import llm_config

    async def fake_search(query):
        return {"query": query, "summary": "ok", "search_queries": [query],
                "sources": [{"title": "coupang.com", "url": "https://www.coupang.com/vp/products/1"}]}

    monkeypatch.setattr(llm_config, "gemini_grounded_search", fake_search)
    ctx = AgentRunContext()
    args = json.dumps({"query": "쿠팡 키친타월 가격"})
    asyncio.run(llm_config.gemini_web_search.on_invoke_tool(_tool_ctx(ctx, "web_search", args), args))
    assert ctx.web_search_count == 1 and "https://www.coupang.com/vp/products/1" in ctx.seen_urls


def test_grounding_redirect_only_contacts_google_host():
    import llm_config

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://www.ssg.com/item/itemView.ssg?itemId=1"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            a = await llm_config._resolve_grounding_uri(
                client, "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc")
            b = await llm_config._resolve_grounding_uri(client, "https://www.lotteon.com/p/1")
            c = await llm_config._resolve_grounding_uri(client, "javascript:alert(1)")
            return a, b, c

    a, b, c = asyncio.run(run())
    assert a == "https://www.ssg.com/item/itemView.ssg?itemId=1" and b == "https://www.lotteon.com/p/1" and c is None
    assert seen == ["vertexaisearch.cloud.google.com"]


# ---------------------------------------------------------------------------
# 마스킹
# ---------------------------------------------------------------------------
def test_redact_url_and_text(monkeypatch):
    from security import describe_http_error, redact_headers, redact_text, redact_url

    url = "https://openapi.price.go.kr/x/getProductInfoSvc.do?serviceKey=ABC123SECRET&goodId=1"
    assert "ABC123SECRET" not in redact_url(url) and "goodId=1" in redact_url(url)
    assert "SECRETCERT" not in redact_url("http://www.kamis.or.kr/service/price/xml.do?p_cert_key=SECRETCERT&p_cert_id=me")
    monkeypatch.setenv("SEOUL_PRICE_API_KEY", "seoulkey12345")
    assert "seoulkey12345" not in redact_text("http://openapi.seoul.go.kr:8088/seoulkey12345/json/X/1/5")
    assert redact_text("token sk-abcdefghijklmnopqrstuvwx end") == "token *** end"
    assert redact_headers({"Authorization": "CEA ...", "Accept": "x"}) == {"Authorization": "***", "Accept": "x"}
    req = httpx.Request("GET", url)
    err = httpx.HTTPStatusError("e", request=req, response=httpx.Response(500, request=req))
    assert describe_http_error(err, "참가격") == "참가격 HTTP 500"


def test_log_filter_redacts_messages(monkeypatch, caplog):
    import logging

    from security import RedactingFilter

    monkeypatch.setenv("KAMIS_API_KEY", "kamis-secret-999")
    lg = logging.getLogger("smart_mart.test")
    lg.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="smart_mart.test"):
        lg.info("calling %s", "http://x.kr/a?p_cert_key=kamis-secret-999&p_returntype=json")
    assert "kamis-secret-999" not in caplog.text and "p_returntype=json" in caplog.text


@pytest.fixture(autouse=True)
def _clear_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
