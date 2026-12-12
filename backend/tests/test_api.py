"""FastAPI 엔드포인트 테스트. LLM 호출은 가짜 run_advisor로 대체한다."""

import pytest
from fastapi.testclient import TestClient

import agents_core.orchestrator as orch
from agents_core.orchestrator import (
    AdvisorReport,
    AdvisorResponse,
    AdvisorRun,
    ComparisonRow,
    SourceLink,
    TopPick,
)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("DAISO_MCP_ENABLED", raising=False)
    monkeypatch.delenv("COUPANG_MCP_URL", raising=False)
    orch.SESSIONS._sessions.clear()
    import api

    with TestClient(api.app) as c:
        yield c


def _report() -> AdvisorReport:
    return AdvisorReport(
        category="키친타월",
        user_conditions="대용량",
        top_pick=TopPick(product_name="타월 A", store="이마트", total_price=5980,
                         unit_price_label="100매당 664.44원", reason="가장 저렴하고 평이 좋음"),
        comparison=[
            ComparisonRow(store="이마트", product_name="타월 A", price=5980, shipping_fee=0,
                          total_price=5980, unit_price_label="100매당 664.44원", maker="OEM",
                          pros="저렴", cons="얇음", availability="취급", data_origin="web_refreshed",
                          source_url="https://example.com/a"),
            ComparisonRow(store="쿠팡", product_name="타월 B", price=15900, shipping_fee=0,
                          total_price=15900, unit_price_label="100매당 883.33원", maker=None,
                          pros="빠른 배송", cons="비쌈", availability="취급", data_origin="db_cache",
                          source_url=None),
        ],
        price_analysis="가격", spec_analysis="스펙", review_analysis="리뷰",
        caveats=["샘플"], sources=[SourceLink(title="출처", url="https://example.com/s")],
    )


def _fake_runner(calls: list):
    async def fake_run_advisor(history, message, clarification_asked, logger, model=None):
        calls.append({"history_len": len(history), "message": message,
                      "clarification_asked": clarification_asked})
        logger.log("Orchestrator", "agent_start", "에이전트 실행 시작")
        if not clarification_asked and message == "물티슈":
            resp = AdvisorResponse(response_type="clarification",
                                   clarification_question="캡형/리필형 중 어떤 걸 원하세요?",
                                   clarification_options=["캡형", "리필형", "상관없음"], report=None)
        else:
            logger.log("Price & DB Agent", "tool_call", "get_cached_prices(category='키친타월')")
            resp = AdvisorResponse(response_type="report", clarification_question=None,
                                   clarification_options=[], report=_report())
        history = list(history) + [{"role": "user", "content": message},
                                   {"role": "assistant", "content": "..."}]
        # 리포트 숫자는 확정된 가격 결과로만 나가므로, 리포트와 같은 후보를 담은 PriceFindings를 함께 준다
        findings = None if resp.report is None else _findings([
            _cand("이마트", "타월 A", 5980, unit_price=664.44), _cand("쿠팡", "타월 B", 15900, unit_price=883.33)])
        return AdvisorRun(response=resp, history=history, sources=[], total_tokens=123, price_findings=findings)

    return fake_run_advisor


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["llm_configured"] is True and body["provider"] == "openai"
    assert "db_path" not in body  # 서버 경로를 노출하지 않는다


def test_seed_and_prices(client):
    r = client.post("/api/prices/seed")
    assert r.status_code == 200 and r.json()["inserted"] == 11
    data = client.get("/api/prices").json()
    assert {c["category"] for c in data["categories"]} == {"키친타월", "주방세제", "물티슈"}
    assert len(data["products"]) == 11
    only = client.get("/api/prices", params={"category": "주방 세제"}).json()["products"]
    assert len(only) == 4 and all(p["is_stale"] for p in only)


def test_chat_clarification_then_report_keeps_session(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(orch, "run_advisor", _fake_runner(calls))

    r1 = client.post("/api/chat", json={"session_id": "session-1", "message": "물티슈"}).json()
    assert r1["status"] == "needs_clarification"
    assert r1["recommendation"] is None and r1["comparisons"] == []
    assert r1["clarification_options"][-1] == "상관없음"

    r2 = client.post("/api/chat", json={"session_id": "session-1", "message": "캡형"}).json()
    assert r2["status"] == "completed"
    # 두 번째 턴은 히스토리를 이어받고, 확인 질문을 이미 한 상태로 실행된다
    assert calls[1] == {"history_len": 2, "message": "캡형", "clarification_asked": True}

    assert r2["recommendation"]["best_store"] == "이마트"
    assert r2["recommendation"]["unit_price_text"] == "100매당 664.44원"
    stores = [c["store"] for c in r2["comparisons"]]  # 대상 외 구매처는 제외되고 4곳 고정 순서
    assert stores == ["쿠팡", "다이소", "이마트", "롯데마트"]
    daiso = r2["comparisons"][1]
    assert daiso["available"] is False and daiso["availability"] == "해당 구매처 취급 정보 없음"
    assert r2["comparisons"][2]["is_top_pick"] is True
    urls = {s["url"] for s in r2["sources"]}
    assert {"https://example.com/s", "https://example.com/a"} <= urls
    assert any(l["action"].startswith("get_cached_prices") for l in r2["agent_logs"])

    # 리포트 이후 새 질문은 다시 확인 질문을 할 수 있는 상태
    client.post("/api/chat", json={"session_id": "session-1", "message": "물티슈"})
    assert calls[2]["clarification_asked"] is False


def test_chat_sessions_are_isolated_and_resettable(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(orch, "run_advisor", _fake_runner(calls))
    client.post("/api/chat", json={"session_id": "session-a", "message": "물티슈"})
    client.post("/api/chat", json={"session_id": "session-b", "message": "키친타월 대용량"})
    assert calls[1]["history_len"] == 0
    assert client.delete("/api/chat/session-a").json()["reset"] is True
    client.post("/api/chat", json={"session_id": "session-a", "message": "캡형"})
    assert calls[2] == {"history_len": 0, "message": "캡형", "clarification_asked": False}


def test_live_logs_endpoint(client, monkeypatch):
    monkeypatch.setattr(orch, "run_advisor", _fake_runner([]))
    client.post("/api/chat", json={"session_id": "session-s", "message": "키친타월 대용량"})
    logs = client.get("/api/chat/session-s/logs", params={"since": 1}).json()
    assert logs["running"] is False
    assert logs["total"] == 2 and len(logs["events"]) == 1


def test_busy_session_returns_409(client, monkeypatch):
    monkeypatch.setattr(orch, "run_advisor", _fake_runner([]))
    orch.SESSIONS.acquire("session-busy")
    r = client.post("/api/chat", json={"session_id": "session-busy", "message": "키친타월"})
    assert r.status_code == 409


def test_missing_api_key_returns_503(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    assert client.post("/api/chat", json={"session_id": "session-x", "message": "키친타월"}).status_code == 503


def test_refresh_without_categories_returns_400(client):
    assert client.post("/api/prices/refresh", json={"category": None}).status_code == 400


def test_report_numbers_are_overwritten_by_price_findings(client, monkeypatch):
    """LLM이 리포트에 옮겨 적은 숫자가 틀려도 응답에는 Python이 확정한 값이 나간다."""
    from agents_core.price_pipeline import PriceCandidate, PriceFindings, UnavailableStore

    findings = PriceFindings(
        category="키친타월", data_status="refreshed", refresh_reason="test", web_searches=4,
        records_saved=1, notes="",
        candidates=[PriceCandidate(
            store="이마트", product_name="타월 A", price=5000, shipping_fee=0, total_price=5000,
            quantity_text="총 900매", unit_price=555.56, unit_price_label="100매당 555.56원",
            maker="DB제조사", source_url="https://emart.ssg.com/item/1",
            updated_at="2026-12-09 00:00:00", data_origin="web_refreshed", selection_reason="t")],
        unavailable_stores=[UnavailableStore(store="다이소", reason="해당 구매처 취급 정보 없음")],
    )

    async def fake(history, message, clarification_asked, logger, model=None):
        rep = _report()
        rep.comparison[0].store = "SSG.com"          # 비표준 구매처 표기
        rep.top_pick.store = "SSG"
        return AdvisorRun(response=AdvisorResponse(response_type="report", clarification_question=None,
                                                   clarification_options=[], report=rep),
                          history=[], price_findings=findings)

    monkeypatch.setattr(orch, "run_advisor", fake)
    r = client.post("/api/chat", json={"session_id": "session-pf", "message": "키친타월 대용량"}).json()
    emart = next(c for c in r["comparisons"] if c["store"] == "이마트")
    assert emart["price"] == 5000 and emart["unit_price_text"] == "100매당 555.56원"
    assert emart["maker"] == "DB제조사" and emart["data_origin"] == "web_refreshed"
    assert emart["is_top_pick"] is True
    assert r["recommendation"]["unit_price_text"] == "100매당 555.56원"
    assert r["recommendation"]["total_price"] == 5000
    # 가격 결과에 없는 쿠팡 행의 LLM 숫자는 버려진다
    coupang = next(c for c in r["comparisons"] if c["store"] == "쿠팡")
    assert coupang["price"] is None and coupang["available"] is False


def _cand(store, name, price, unit="매", unit_price=None, comparable=True):
    from agents_core.price_pipeline import PriceCandidate

    up = unit_price if unit_price is not None else float(price) / 10
    base = "100" if unit in ("ml", "g", "매") else "1"
    return PriceCandidate(
        store=store, product_name=name, price=price, shipping_fee=0, total_price=price,
        quantity_text="총 1000" + unit, unit=unit, unit_price=up, unit_price_label=f"{base}{unit}당 {up:,.2f}원",
        maker=None, source_url=None, updated_at="2026-12-09 00:00:00", data_origin="web_refreshed",
        selection_reason="t", comparable=comparable)


def _findings(cands, unit="매"):
    from agents_core.price_pipeline import PriceFindings

    return PriceFindings(category="키친타월", data_status="refreshed", refresh_reason="t", web_searches=1,
                         records_saved=len(cands), notes="", candidates=cands, unavailable_stores=[],
                         comparison_unit=unit)


def _run_with(monkeypatch, client, rep, findings, sid):
    async def fake(history, message, clarification_asked, logger, model=None):
        return AdvisorRun(response=AdvisorResponse(response_type="report", clarification_question=None,
                                                   clarification_options=[], report=rep),
                          history=[], price_findings=findings)

    monkeypatch.setattr(orch, "run_advisor", fake)
    r = client.post("/api/chat", json={"session_id": sid, "message": "키친타월 대용량"})
    assert r.status_code == 200, r.text
    return r.json()


def test_unmatched_product_name_never_leaks_llm_numbers(client, monkeypatch):
    """같은 구매처에 후보가 여럿인데 LLM이 상품명을 다르게 적어도, LLM의 가격은 나가지 않는다."""
    findings = _findings([_cand("이마트", "노브랜드 키친타월 150매 x 6롤", 6000),
                          _cand("이마트", "코디 키친타월 120매 x 8롤", 7000),
                          _cand("쿠팡", "타월 B", 15000)])
    rep = _report()
    rep.comparison[0].product_name = "키친타월 대용량 (이마트)"   # 어느 후보와도 맞지 않음
    rep.comparison[0].price = rep.comparison[0].total_price = 1   # LLM이 지어낸 숫자
    rep.top_pick.product_name = "키친타월 대용량 (이마트)"
    rep.top_pick.total_price = 1
    r = _run_with(monkeypatch, client, rep, findings, "session-unmatched")
    emart = [c for c in r["comparisons"] if c["store"] == "이마트"]
    assert emart and all(c["price"] in (6000, 7000) for c in emart)
    assert all(c["total_price"] != 1 for c in r["comparisons"])
    # 추천은 같은 구매처의 확정 행을 따라간다
    assert r["recommendation"]["total_price"] in (6000, 7000)
    assert r["recommendation"]["product_name"] == emart[0]["product_name"]


def test_no_price_findings_clears_all_llm_numbers(client, monkeypatch):
    r = _run_with(monkeypatch, client, _report(), None, "session-nofindings")
    assert all(c["price"] is None and c["total_price"] is None for c in r["comparisons"])
    assert r["recommendation"]["total_price"] is None
    assert r["recommendation"]["unit_price_text"] is None


def test_lowest_unit_price_compares_same_unit_only(client, monkeypatch):
    """1롤당 가격(숫자가 작아 보여도)은 100매당 가격과 비교하지 않는다."""
    findings = _findings([_cand("이마트", "타월 A", 5980, unit="매", unit_price=664.44),
                          _cand("쿠팡", "타월 B", 15900, unit="매", unit_price=883.33),
                          _cand("다이소", "타월 롤", 1000, unit="롤", unit_price=250.0, comparable=False)])
    r = _run_with(monkeypatch, client, _report(), findings, "session-units")
    by_store = {c["store"]: c for c in r["comparisons"]}
    assert by_store["이마트"]["is_lowest_unit_price"] is True
    assert by_store["다이소"]["is_lowest_unit_price"] is False
    assert by_store["다이소"]["unit_price"] is None and by_store["다이소"]["price"] == 1000
    assert any("단위가 달라" in c for c in r["caveats"])


def test_chat_result_endpoint_recovers_last_result(client, monkeypatch):
    """모바일에서 응답 연결이 끊겨도 마지막 결과를 다시 받을 수 있다."""
    monkeypatch.setattr(orch, "run_advisor", _fake_runner([]))
    assert client.get("/api/chat/session-result/result").json()["state"] == "none"
    sent = client.post("/api/chat", json={"session_id": "session-result", "message": "키친타월 대용량"}).json()
    r = client.get("/api/chat/session-result/result").json()
    assert r["state"] == "completed" and r["message"] == "키친타월 대용량"
    assert r["result"]["recommendation"] == sent["recommendation"]


def test_chat_result_endpoint_reports_running_and_failure(client, monkeypatch):
    state = orch.SESSIONS.acquire("session-result-run")
    state.last_message = "물티슈"
    assert client.get("/api/chat/session-result-run/result").json()["state"] == "running"
    orch.SESSIONS.release(state)

    async def boom(history, message, clarification_asked, logger, model=None):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(orch, "run_advisor", boom)
    assert client.post("/api/chat", json={"session_id": "session-result-fail", "message": "키친타월"}).status_code == 500
    r = client.get("/api/chat/session-result-fail/result").json()
    assert r["state"] == "failed" and r["error_status"] == 500
    assert "secret detail" not in r["error"]


def test_chat_timeout_returns_504_and_releases_session(client, monkeypatch):
    import asyncio

    async def slow(history, message, clarification_asked, logger, model=None):
        await asyncio.sleep(5)

    monkeypatch.setattr(orch, "run_advisor", slow)
    monkeypatch.setattr(orch, "CHAT_TIMEOUT_SECONDS", 0.2)
    r = client.post("/api/chat", json={"session_id": "session-slow", "message": "키친타월"})
    assert r.status_code == 504
    assert orch.SESSIONS.get("session-slow").busy is False


# ---------------------------------------------------------------------------
# 보안: /api/config, 입력 검증, CORS, 에러 응답
# ---------------------------------------------------------------------------
SECRET_VALUES = {
    "OPENAI_API_KEY": "fake-openai-key-for-tests-0001",
    "COUPANG_ACCESS_KEY": "9f3b7e1a-44c2-4d8e-b6a0-2c5d8e1f7a93",
    "COUPANG_SECRET_KEY": "e8d7c6b5a4938271605f4e3d2c1b0a99887766",
    "CHAMPRICE_API_KEY": "Xq8Lr2Vn5Tz9Kp3Wm6Hj1Bc4Fg7",
    "KAMIS_API_KEY": "7c1e9a5d-0b3f-4e2a-9d8c",
    "KAMIS_CERT_ID": "u5r3i7d9q2",
    "SEOUL_PRICE_API_KEY": "4b6e8f0a2c4e6a8b0d2f4a6c8e0b",
}


def test_config_returns_only_booleans_and_model(client, monkeypatch):
    for k, v in SECRET_VALUES.items():
        monkeypatch.setenv(k, v)
    r = client.get("/api/config")
    assert r.status_code == 200
    body = r.json()
    text = r.text
    for v in SECRET_VALUES.values():
        assert v not in text and v[:6] not in text and v[-6:] not in text
    assert body["llm"] == {"provider": "openai", "model": "gpt-4o-mini", "configured": True}
    for name, st in body["sources"].items():
        assert isinstance(st["configured"], bool), name
        assert st.get("connected") in (None, True, False)
        assert set(st) <= {"configured", "connected"}
    assert body["sources"]["coupang_partners"]["configured"] is True
    assert body["sources"]["daiso_mcp"] == {"configured": False, "connected": False}


def test_config_switches_to_gemini(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    body = client.get("/api/config").json()
    assert body["llm"] == {"provider": "gemini", "model": "gemini-4-hydrogen", "configured": False}
    r = client.post("/api/chat", json={"session_id": "session-gem", "message": "키친타월"})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


@pytest.mark.parametrize("payload", [
    {"session_id": "session-1", "message": "가" * 101},          # 100자 초과
    {"session_id": "session-1", "message": "   "},               # 공백만
    {"session_id": "../../etc", "message": "키친타월"},           # 경로 문자
    {"session_id": "short", "message": "키친타월"},               # 8자 미만
    {"session_id": "session-1", "message": "키친타월", "mcp_url": "http://169.254.169.254"},
])
def test_chat_input_validation(client, monkeypatch, payload):
    monkeypatch.setattr(orch, "run_advisor", _fake_runner([]))
    r = client.post("/api/chat", json=payload)
    if "mcp_url" in payload:
        # 모르는 필드는 무시될 뿐 어디에도 쓰이지 않는다 (URL 주입 경로 없음)
        assert r.status_code == 200
    else:
        assert r.status_code == 422


def test_message_control_chars_are_stripped(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(orch, "run_advisor", _fake_runner(calls))
    client.post("/api/chat", json={"session_id": "session-cc", "message": "키친\u0000타월\n  대용량"})
    assert calls[0]["message"] == "키친타월 대용량"


def test_cors_allows_only_configured_origins(client):
    ok = client.options("/api/prices", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-credentials" not in ok.headers
    bad = client.options("/api/prices", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert bad.headers.get("access-control-allow-origin") is None


def test_allowed_origins_ignores_wildcard(monkeypatch):
    import api

    monkeypatch.setenv("ALLOWED_ORIGINS", "*, https://shop.example.com ,javascript:x")
    assert api.allowed_origins() == ["https://shop.example.com"]
    monkeypatch.setenv("ALLOWED_ORIGINS", "*")
    assert api.allowed_origins() == ["http://localhost:5173", "http://127.0.0.1:5173"]


def test_internal_errors_do_not_leak(client, monkeypatch):
    async def boom(history, message, clarification_asked, logger, model=None):
        raise RuntimeError("db at C:/secret/path failed with key fake-openai-key-for-tests-0001")

    monkeypatch.setattr(orch, "run_advisor", boom)
    r = client.post("/api/chat", json={"session_id": "session-err", "message": "키친타월"})
    assert r.status_code == 500
    assert "secret" not in r.text.lower() and "Traceback" not in r.text and "RuntimeError" not in r.text
    logs = client.get("/api/chat/session-err/logs").json()
    assert all("secret" not in e["detail"].lower() for e in logs["events"])


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
