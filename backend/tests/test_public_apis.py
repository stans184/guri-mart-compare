"""공공 API·MCP 파싱 테스트. 응답 샘플은 2026-12 실제 응답 형식을 따른다 (네트워크 호출 없음)."""

import asyncio
import json
from types import SimpleNamespace

import httpx

import tools.mcp_connectors as mcp
import tools.public_mart_apis as pm
from agents_core.context import AgentRunContext
from tools.db_tools import save_offer


def _resp(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text=text, request=httpx.Request("GET", "https://example.invalid/x"))


def _fake_get(routes: dict[str, str], calls: list | None = None):
    async def fake(url, params, source):
        if calls is not None:
            calls.append((url, dict(params)))
        for key, body in routes.items():
            if key in url:
                if callable(body):
                    return _resp(body(params)), None
                return _resp(body), None
        return None, f"{source} HTTP 404"
    return fake


GOODS_XML = """<response><resultCode>00</resultCode><resultMsg>OK</resultMsg><result>
<item><goodId>101</goodId><goodName>깨끗한나라 키친타월 150매*4롤</goodName><productEntpCode>X1</productEntpCode></item>
<item><goodId>202</goodId><goodName>꽃소금 1kg</goodName></item></result></response>"""
STORES_XML = """<response><resultCode>00</resultCode><result>
<iros.openapi.service.vo.entpInfoVO><entpId>707</entpId><entpName>이마트 성수점</entpName></iros.openapi.service.vo.entpInfoVO>
<iros.openapi.service.vo.entpInfoVO><entpId>900</entpId><entpName>롯데마트 서울역점</entpName></iros.openapi.service.vo.entpInfoVO>
<iros.openapi.service.vo.entpInfoVO><entpId>1520</entpId><entpName>롯데슈퍼 강남점</entpName></iros.openapi.service.vo.entpInfoVO>
</result></response>"""
PRICE_XML = """<response><resultCode>00</resultCode><result>
<iros.openapi.service.vo.goodPriceVO><goodInspectDay>20261120</goodInspectDay><entpId>707</entpId><goodId>101</goodId><goodPrice>5980</goodPrice><goodDcYn>Y</goodDcYn><plusoneYn>N</plusoneYn></iros.openapi.service.vo.goodPriceVO>
<iros.openapi.service.vo.goodPriceVO><goodInspectDay>20261120</goodInspectDay><entpId>900</entpId><goodId>101</goodId><goodPrice>6200</goodPrice><goodDcYn>N</goodDcYn><plusoneYn>N</plusoneYn></iros.openapi.service.vo.goodPriceVO>
<iros.openapi.service.vo.goodPriceVO><goodInspectDay>20261120</goodInspectDay><entpId>1520</entpId><goodId>101</goodId><goodPrice>6500</goodPrice><goodDcYn>N</goodDcYn><plusoneYn>Y</plusoneYn></iros.openapi.service.vo.goodPriceVO>
</result></response>"""
EMPTY_XML = "<response><resultCode>00</resultCode><result/></response>"


def test_champrice_parses_vo_records_and_walks_back_survey_days(monkeypatch):
    monkeypatch.setenv("CHAMPRICE_API_KEY", "k")
    days = pm._recent_fridays()
    calls: list = []
    routes = {
        "getProductInfoSvc.do": GOODS_XML,
        "getStoreInfoSvc.do": STORES_XML,
        # 최근 금요일은 조사일이 아니라 빈 결과 → 다음 금요일에서 찾는다
        "getProductPriceInfoSvc": lambda params: PRICE_XML if params["goodInspectDay"] == days[1] else EMPTY_XML,
    }
    monkeypatch.setattr(pm, "_get", _fake_get(routes, calls))
    ctx = AgentRunContext()
    out = asyncio.run(pm.search_champrice_impl(ctx, "키친타월"))
    assert out["status"] == "ok"
    stores = {i["store"]: i for i in out["items"]}
    assert set(stores) == {"이마트", "롯데마트"}            # 롯데슈퍼는 롯데마트로 보지 않는다
    assert stores["이마트"]["price"] == 5980 and stores["이마트"]["sale"] is True
    assert ctx.reference_prices[0]["note"] == "1+1" and "롯데슈퍼" in ctx.reference_prices[0]["label"]
    price_calls = [c for c in calls if c[0].endswith("getProductPriceInfoSvc")]
    assert [c[1]["goodInspectDay"] for c in price_calls] == days[:2]
    assert all(".do" not in c[0] for c in price_calls)   # 가격 조회는 .do가 없다

    # 등록된 offer로 저장 → 공공데이터 도메인 출처와 source_type이 기록된다
    offer_id = stores["이마트"]["offer_id"]
    args = json.dumps({"category": "키친타월", "offer_id": offer_id, "quantity": 150, "unit": "매", "pack_count": 4})
    from agents.tool_context import ToolContext

    tc = ToolContext(context=ctx, tool_name="save_offer", tool_call_id="c1", tool_arguments=args)
    res = asyncio.run(save_offer.on_invoke_tool(tc, args))
    assert "'ok': True" in str(res) or '"ok": true' in str(res)


def test_champrice_auth_error_is_reported_without_key(monkeypatch):
    monkeypatch.setenv("CHAMPRICE_API_KEY", "secret-champ-key-123")

    async def fail(url, params, source):
        return None, f"{source} HTTP 403"

    monkeypatch.setattr(pm, "_get", fail)
    out = asyncio.run(pm.search_champrice_impl(AgentRunContext(), "키친타월"))
    assert out["status"] == "error" and "HTTP 403" in out["message"] and "secret" not in json.dumps(out)


KAMIS_JSON = json.dumps({"error_code": "000", "price": [
    {"product_cls_code": "01", "item_name": "계란/XL30구(일반란)", "unit": "30구", "dpr1": "6,955", "lastest_day": "2026-12-08"},
    {"product_cls_code": "02", "item_name": "계란/XL30구(일반란)", "unit": "30구", "dpr1": "5,000", "lastest_day": "2026-12-08"},
    {"product_cls_code": "01", "item_name": "양파/양파", "unit": "1kg", "dpr1": [], "lastest_day": "2026-12-08"},
]}, ensure_ascii=False)


def test_kamis_retail_only_and_reference(monkeypatch):
    monkeypatch.setenv("KAMIS_API_KEY", "k")
    monkeypatch.setenv("KAMIS_CERT_ID", "id")
    monkeypatch.setattr(pm, "_get", _fake_get({"kamis.or.kr": KAMIS_JSON}))
    ctx = AgentRunContext()
    out = asyncio.run(pm.search_kamis_impl(ctx, "계란 30구"))
    assert out["items"] == [{"item": "계란/XL30구(일반란)", "price": 6955, "unit": "30구", "date": "2026-12-08"}]
    assert ctx.reference_prices[0]["source"] == "KAMIS 소매 평균" and not ctx.verified_offers
    assert asyncio.run(pm.search_kamis_impl(AgentRunContext(), "양파"))["items"] == []  # 가격 없음('[]')은 건너뜀


SEOUL_JSON = json.dumps({"ListNecessariesPricesService": {"list_total_count": 3, "RESULT": {"CODE": "INFO-000"}, "row": [
    {"MRKT_MART_NM": "이마트(미아점)", "ITEM_NAME": "계란 10개", "PRC": "3980", "UNIT": "10개", "CHCK_YMD": "2026-12-07", "RMRK": "행사가"},
    {"MRKT_MART_NM": "이마트(미아점)", "ITEM_NAME": "계란 10개", "PRC": "4280", "UNIT": "10개", "CHCK_YMD": "2026-11-30", "RMRK": ""},
    {"MRKT_MART_NM": "방이시장", "ITEM_NAME": "계란 10개", "PRC": "3500", "UNIT": "10개", "CHCK_YMD": "2026-12-07", "RMRK": ""},
]}}, ensure_ascii=False)


def test_seoul_new_schema_latest_row_and_key_in_path_not_leaked(monkeypatch):
    monkeypatch.setenv("SEOUL_PRICE_API_KEY", "seoul/key+1")
    monkeypatch.delenv("GG_PRICE_API_KEY", raising=False)
    calls: list = []
    monkeypatch.setattr(pm, "_get", _fake_get({"ListNecessariesPricesService": SEOUL_JSON}, calls))
    ctx = AgentRunContext()
    out = asyncio.run(pm.search_local_price_impl(ctx, "계란 30구"))
    emart = next(i for i in out["items"] if i.get("store") == "이마트")
    assert emart["price"] == 3980 and emart["date"] == "2026-12-07"      # 같은 지점은 최신 조사일
    assert any(r["label"].startswith("계란 10개 · 방이시장") for r in ctx.reference_prices)
    assert "/seoul%2Fkey%2B1/json/" in calls[0][0] and "/계란" not in calls[0][0]  # 키·한글 경로 인코딩
    assert "seoul/key" not in json.dumps(out, ensure_ascii=False)


def test_seoul_xml_error_code(monkeypatch):
    monkeypatch.setenv("SEOUL_PRICE_API_KEY", "k")
    monkeypatch.delenv("GG_PRICE_API_KEY", raising=False)
    monkeypatch.setattr(pm, "_get", _fake_get({"ListNecessaries": "<RESULT><CODE>ERROR-335</CODE></RESULT>"}))
    out = asyncio.run(pm.search_local_price_impl(AgentRunContext(), "양파"))
    assert out["status"] == "error" and "ERROR-335" in out["message"]


def test_gg_cpi_is_reference_index_not_price(monkeypatch):
    monkeypatch.delenv("SEOUL_PRICE_API_KEY", raising=False)
    monkeypatch.setenv("GG_PRICE_API_KEY", "k")
    body = json.dumps({"TBGGPRODLSTCPIM": [{"head": [{"list_total_count": 2}]}, {"row": [
        {"AGRGT_MT": "202510", "PRODLST_NM": "달걀", "CPL_VL": 130.1},
        {"AGRGT_MT": "202511", "PRODLST_NM": "달걀", "CPL_VL": 131.2}]}]}, ensure_ascii=False)
    monkeypatch.setattr(pm, "_get", _fake_get({"TBGGPRODLSTCPIM": body}))
    ctx = AgentRunContext()
    out = asyncio.run(pm.search_local_price_impl(ctx, "달걀"))
    assert out["items"][0]["month"] == "202511" and out["items"][0]["cpi_2020_100"] == 131.2
    assert not ctx.reference_prices and not ctx.verified_offers   # 지수는 가격으로 쓰지 않는다


def test_public_tools_skip_without_keys(monkeypatch):
    for k in ("CHAMPRICE_API_KEY", "KAMIS_API_KEY", "KAMIS_CERT_ID", "SEOUL_PRICE_API_KEY", "GG_PRICE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert pm.public_api_status() == {"champrice": False, "kamis": False, "local_price": False}
    for fn in (pm.search_champrice_impl, pm.search_kamis_impl, pm.search_local_price_impl):
        assert asyncio.run(fn(AgentRunContext(), "계란"))["status"] == "skipped"
    from tools.sources import active_source_tools

    tools, lines = active_source_tools()
    assert tools == [] and lines == []


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------
def test_mcp_url_validation_blocks_ssrf_like_values():
    assert mcp.validated_mcp_url("https://mcp.aka.page/mcp") == "https://mcp.aka.page/mcp"
    assert mcp.validated_mcp_url("http://localhost:9000/mcp") == "http://localhost:9000/mcp"
    for bad in ("http://169.254.169.254/latest", "file:///etc/passwd", "https://user:pw@evil.example/mcp",
                "gopher://x", "", None, "javascript:alert(1)"):
        assert mcp.validated_mcp_url(bad) is None


DAISO_PAYLOAD = {"query": "키친타월", "products": [
    {"id": "1026654", "name": "리빙 뽑아쓰는 키친타월 150매입", "price": 1000, "soldOut": False},
    {"id": "abc", "name": "이상한 ID 상품", "price": 2000, "soldOut": True}],
    "standard": {"products": [{"code": "1026654", "name": "중복", "price": 1000}]}}


def test_daiso_mcp_wrapper_registers_offers(monkeypatch):
    class FakeServer:
        async def call_tool(self, tool, args):
            assert tool == "search_products" and args["service"] == "daiso" and args["query"] == "키친타월"
            return SimpleNamespace(isError=False, structuredContent=DAISO_PAYLOAD, content=[])

    monkeypatch.setitem(mcp._state, "servers", {"daiso_mcp": FakeServer()})
    ctx = AgentRunContext()
    out = asyncio.run(mcp.search_retail_mcp_impl(ctx, "키친타월", "daiso"))
    assert [i["product_name"] for i in out["items"]] == ["리빙 뽑아쓰는 키친타월 150매입", "이상한 ID 상품"]
    first = ctx.verified_offers[out["items"][0]["offer_id"]]
    assert first["source_url"] == "https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo=1026654"
    assert ctx.verified_offers[out["items"][1]["offer_id"]]["source_url"] is None   # 숫자 ID가 아니면 링크 안 만듦
    assert out["items"][1]["sold_out"] is True


def test_oliveyoung_uses_keyword_arg_and_is_reference_only(monkeypatch):
    class FakeServer:
        async def call_tool(self, tool, args):
            assert "keyword" in args and "query" not in args
            text = json.dumps({"products": [{"goodsName": "주방세제 리필 1L", "priceToPay": 9500, "inStock": True}]})
            return SimpleNamespace(isError=False, structuredContent=None, content=[SimpleNamespace(text=text)])

    monkeypatch.setitem(mcp._state, "servers", {"daiso_mcp": FakeServer()})
    ctx = AgentRunContext()
    out = asyncio.run(mcp.search_retail_mcp_impl(ctx, "주방세제", "oliveyoung"))
    assert out["items"][0]["reference_only"] is True and not ctx.verified_offers
    assert ctx.reference_prices[0]["source"] == "올리브영(MCP)"


def test_mcp_disconnected_and_timeout_fallback(monkeypatch):
    monkeypatch.setitem(mcp._state, "servers", {})
    out = asyncio.run(mcp.search_retail_mcp_impl(AgentRunContext(), "키친타월", "daiso"))
    assert out["status"] == "error" and "web_search" in out["message"]

    class Slow:
        async def call_tool(self, tool, args):
            await asyncio.sleep(1)

    monkeypatch.setitem(mcp._state, "servers", {"daiso_mcp": Slow()})
    monkeypatch.setattr(mcp, "CALL_TIMEOUT_SECONDS", 0.05)
    out = asyncio.run(mcp.search_retail_mcp_impl(AgentRunContext(), "물티슈", "daiso"))
    assert "시간 초과" in out["message"]


def test_coupang_mcp_drops_non_coupang_urls(monkeypatch):
    payload = {"items": [{"title": "키친타월 6롤", "price": 8900, "url": "https://www.coupang.com/vp/products/1"},
                         {"title": "피싱", "price": 100, "url": "https://evil.example/coupang"}]}

    class FakeServer:
        async def call_tool(self, tool, args):
            return SimpleNamespace(isError=False, structuredContent=payload, content=[])

    monkeypatch.setitem(mcp._state, "servers", {"coupang_mcp": FakeServer()})
    monkeypatch.setitem(mcp._state, "coupang_tool", "search_coupang_products")
    ctx = AgentRunContext()
    out = asyncio.run(mcp.search_coupang_mcp_impl(ctx, "키친타월"))
    urls = [ctx.verified_offers[i["offer_id"]]["source_url"] for i in out["items"]]
    assert urls == ["https://www.coupang.com/vp/products/1", None]


def test_mcp_start_failure_does_not_raise(monkeypatch):
    monkeypatch.setenv("DAISO_MCP_ENABLED", "true")
    monkeypatch.setenv("DAISO_MCP_URL", "https://127.0.0.1:1/mcp")   # 연결 불가 주소
    monkeypatch.delenv("COUPANG_MCP_URL", raising=False)

    async def run():
        await mcp.start_mcp_connections()
        status = mcp.mcp_status()
        await mcp.stop_mcp_connections()
        return status

    status = asyncio.run(run())
    assert status["daiso_mcp"] == {"configured": True, "connected": False}


def test_source_calls_are_deduplicated_and_capped(monkeypatch):
    from agents_core.context import MAX_SOURCE_CALLS

    monkeypatch.setenv("KAMIS_API_KEY", "k")
    monkeypatch.setenv("KAMIS_CERT_ID", "id")
    calls: list = []
    monkeypatch.setattr(pm, "_get", _fake_get({"kamis.or.kr": KAMIS_JSON}, calls))
    ctx = AgentRunContext()
    assert asyncio.run(pm.search_kamis_impl(ctx, "계란"))["status"] in ("ok", "cache")
    assert asyncio.run(pm.search_kamis_impl(ctx, "계란"))["status"] == "duplicate"
    for i in range(MAX_SOURCE_CALLS - 1):
        asyncio.run(pm.search_kamis_impl(ctx, f"품목{i}"))
    assert asyncio.run(pm.search_kamis_impl(ctx, "양파"))["status"] == "limit"
