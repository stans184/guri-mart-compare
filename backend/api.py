"""Smart Mart Multi-Agent Advisor — FastAPI 서버.

실행 (프로젝트 루트에서):
    uvicorn api:app --reload --app-dir backend --port 8000

frontend/dist(= `npm run build` 결과)가 있으면 같은 주소에서 웹 앱도 함께 서빙한다.
운영(Lightsail 등)에서는 이 서버 하나만 띄우면 된다. 세션이 메모리에 있으므로 워커는 1개로 실행한다.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path as FsPath

from agents.exceptions import MaxTurnsExceeded
from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openai import APIError, APITimeoutError, AuthenticationError, RateLimitError

from security import install_log_redaction, redact_text

install_log_redaction()

from agents_core.orchestrator import (  # noqa: E402 - 로그 마스킹을 먼저 설치한다
    SESSIONS,
    AgentTimeoutError,
    SessionBusyError,
    chat,
    refresh_categories,
)
from agents_core.price_pipeline import PriceFindings  # noqa: E402
from agents_core.run_logger import RunLogger  # noqa: E402
from db.database import fetch_all_products, init_db, parse_ts, seed_demo_data, utc_now  # noqa: E402
from llm_config import get_model_name, get_provider, get_system_config, is_llm_configured, missing_llm_key_name  # noqa: E402
from schemas import (  # noqa: E402
    SESSION_ID_PATTERN,
    ChatRequest,
    ChatResponse,
    ChatResultResponse,
    ConfigResponse,
    HealthResponse,
    LiveLogsResponse,
    PricesResponse,
    RefreshCategoryResult,
    RefreshRequest,
    RefreshResponse,
    SeedResponse,
)
from tools.db_tools import list_tracked_categories_impl, normalize_category  # noqa: E402
from tools.mcp_connectors import start_mcp_connections, stop_mcp_connections  # noqa: E402

log = logging.getLogger("smart_mart.api")
PROJECT_ROOT = FsPath(__file__).resolve().parents[1]
MAX_AGE_HOURS = 24
DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # SEED_DEMO_DATA=1이면 서버 시작 시 샘플 데이터를 넣는다 (기존 레코드는 유지).
    init_db(seed=os.getenv("SEED_DEMO_DATA", "0") == "1")
    # MCP 연결 실패는 기록만 하고 서버는 그대로 뜬다 (웹 검색으로 Fallback).
    await start_mcp_connections()
    try:
        yield
    finally:
        await stop_mcp_connections()


app = FastAPI(
    title="Smart Mart Multi-Agent Advisor API",
    version="3.0.0",
    description="쿠팡·다이소·이마트·롯데마트 가격/스펙/리뷰 멀티 에이전트 추천 API",
    lifespan=lifespan,
)


def allowed_origins() -> list[str]:
    """ALLOWED_ORIGINS(쉼표 구분)에서 http(s) 출처만 받는다. 와일드카드는 쓰지 않는다."""
    raw = os.getenv("ALLOWED_ORIGINS") or DEFAULT_ORIGINS
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    valid = [o for o in origins if o != "*" and o.startswith(("http://", "https://"))]
    if len(valid) != len(origins):
        log.warning("ALLOWED_ORIGINS의 '*' 또는 잘못된 값은 무시합니다.")
    return valid or DEFAULT_ORIGINS.split(",")


# 쿠키·인증 헤더를 쓰지 않으므로 allow_credentials는 끈다 (와일드카드와 함께 쓰는 실수도 원천 차단).
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/assets/") and response.status_code == 200:
        # Vite 빌드 산출물은 파일명에 해시가 붙어 있어 오래 캐시해도 된다
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    # 스택 트레이스·환경 정보는 서버 로그에만 남기고 클라이언트에는 일반 메시지만 준다.
    log.error("unhandled error on %s: %s", request.url.path, type(exc).__name__, exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "서버 내부 오류가 발생했습니다."})


# ---------------------------------------------------------------------------
# 공통
# ---------------------------------------------------------------------------
def _require_api_key() -> None:
    if not is_llm_configured():
        raise HTTPException(503, f"{missing_llm_key_name()}가 설정되지 않았습니다. 프로젝트 루트 .env를 확인하세요.")


def _agent_error(exc: Exception) -> HTTPException:
    llm = "Gemini" if get_provider() == "gemini" else "OpenAI"
    if isinstance(exc, AgentTimeoutError):
        return HTTPException(504, f"{exc} 잠시 후 다시 시도하거나 질문을 더 구체적으로 해 주세요.")
    if isinstance(exc, APITimeoutError):
        return HTTPException(504, f"{llm} 응답이 너무 오래 걸려 중단했습니다. 잠시 후 다시 시도하세요.")
    if isinstance(exc, MaxTurnsExceeded):
        return HTTPException(504, "에이전트가 최대 실행 단계를 넘었습니다. 질문을 더 구체적으로 해 주세요.")
    if isinstance(exc, AuthenticationError):
        return HTTPException(502, f"{llm} 인증에 실패했습니다. {missing_llm_key_name()}를 확인하세요.")
    if isinstance(exc, RateLimitError):
        return HTTPException(429, f"{llm} 요청 한도(또는 크레딧)를 초과했습니다. 잠시 후 다시 시도하세요.")
    if isinstance(exc, APIError):
        log.warning("LLM API error: %s", redact_text(getattr(exc, "message", "")))
        status = getattr(exc, "status_code", None)
        return HTTPException(502, f"{llm} API 오류가 발생했습니다" + (f" (HTTP {status})." if status else "."))
    log.error("agent run failed: %s", type(exc).__name__, exc_info=exc)
    return HTTPException(500, "에이전트 실행 중 오류가 발생했습니다. 서버 로그를 확인하세요.")


def _products(category: str | None = None) -> list[dict]:
    now = utc_now()
    rows = fetch_all_products()
    if category:
        cat = normalize_category(category)
        rows = [r for r in rows if normalize_category(r["category"]) == cat]
    for r in rows:
        r["age_hours"] = round((now - parse_ts(r["updated_at"])).total_seconds() / 3600, 1)
        r["is_stale"] = r.get("source_type") == "sample" or r["age_hours"] >= MAX_AGE_HOURS
    return rows


# ---------------------------------------------------------------------------
# 엔드포인트
# ---------------------------------------------------------------------------
@app.get("/api/health", response_model=HealthResponse, tags=["system"])
def health() -> dict:
    return {"status": "ok", "provider": get_provider(), "model": get_model_name(),
            "llm_configured": is_llm_configured()}


@app.get("/api/config", response_model=ConfigResponse, tags=["system"])
def get_config() -> dict:
    """활성 LLM과 데이터 소스 연결 상태. 키 값은 물론 마스킹된 일부 문자열도 내려주지 않는다 (불리언만)."""
    return get_system_config()


@app.post("/api/chat", response_model=ChatResponse, tags=["chat"])
async def post_chat(req: ChatRequest) -> dict:
    """에이전트 대화/분석. 확인 질문(needs_clarification) 후에는 같은 session_id로 답하면 이어서 분석한다."""
    _require_api_key()
    try:
        return await chat(req.session_id, req.message)
    except SessionBusyError:
        raise HTTPException(409, "이 세션에서 이전 분석이 아직 진행 중입니다.")
    except Exception as exc:  # noqa: BLE001 - 사용자에게 읽을 수 있는 오류로 바꿔 준다
        err = _agent_error(exc)
        state = SESSIONS.get(req.session_id)
        if state is not None and not state.busy:
            # 연결이 끊긴 클라이언트가 /result로 실패 사유를 받아 갈 수 있게 남긴다
            state.last_error, state.last_error_status = str(err.detail), err.status_code
        raise err from exc


SessionIdPath = Path(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)


@app.get("/api/chat/{session_id}/logs", response_model=LiveLogsResponse, tags=["chat"])
def get_live_logs(session_id: str = SessionIdPath, since: int = Query(0, ge=0, le=100_000)) -> dict:
    """실행 중인 분석의 근거 로그를 since 번째 이후부터 돌려준다 (프론트 실시간 타임라인용 폴링)."""
    state = SESSIONS.get(session_id)
    if state is None or state.logger is None:
        return {"session_id": session_id, "running": False, "total": 0, "events": []}
    events = state.logger.snapshot(since)
    return {
        "session_id": session_id,
        "running": state.busy,
        "total": since + len(events),
        "events": [e.to_dict() for e in events],
    }


@app.get("/api/chat/{session_id}/result", response_model=ChatResultResponse, tags=["chat"])
def get_chat_result(session_id: str = SessionIdPath) -> dict:
    """마지막 분석의 결과. POST /api/chat 응답을 받기 전에 연결이 끊겼을 때(모바일 백그라운드 전환 등) 다시 받아 간다."""
    state = SESSIONS.get(session_id)
    base = {"session_id": session_id, "message": None, "result": None, "error": None, "error_status": None}
    if state is None or state.last_message is None:
        return {**base, "state": "none"}
    base["message"] = state.last_message
    if state.busy:
        return {**base, "state": "running"}
    if state.last_result is not None:
        return {**base, "state": "completed", "result": state.last_result}
    return {**base, "state": "failed", "error": state.last_error or "분석이 완료되지 않았습니다.",
            "error_status": state.last_error_status}


@app.delete("/api/chat/{session_id}", tags=["chat"])
def reset_session(session_id: str = SessionIdPath) -> dict:
    """대화 히스토리를 지우고 새 대화를 시작한다."""
    return {"session_id": session_id, "reset": SESSIONS.reset(session_id)}


@app.get("/api/prices", response_model=PricesResponse, tags=["prices"])
def get_prices(category: str | None = Query(None, max_length=30)) -> dict:
    init_db()
    categories = list_tracked_categories_impl(MAX_AGE_HOURS)
    return {
        "products": _products(category),
        "categories": categories,
        "last_updated": max((c["last_updated"] for c in categories), default=None),
        "max_age_hours": MAX_AGE_HOURS,
    }


# 가격 최신화는 웹 검색 비용이 크므로 서버 전체에서 한 번에 하나만 돌린다.
_refresh_state: dict = {"logger": None, "running": False}


@app.post("/api/prices/refresh", response_model=RefreshResponse, tags=["prices"])
async def refresh_prices(req: RefreshRequest) -> dict:
    """category가 null이면 등록된 전체 품목을 순회하며 Price & DB Agent로 강제 최신화한다."""
    _require_api_key()
    if _refresh_state["running"]:
        raise HTTPException(409, "다른 가격 최신화가 진행 중입니다.")

    if req.category and req.category.strip():
        categories = [normalize_category(req.category)]
    else:
        categories = [c["category"] for c in list_tracked_categories_impl(MAX_AGE_HOURS)]
    if not categories:
        raise HTTPException(400, "최신화할 품목이 없습니다. 먼저 채팅으로 품목을 검색하거나 샘플 데이터를 넣으세요.")

    logger = RunLogger()
    _refresh_state.update(logger=logger, running=True)
    started = time.monotonic()
    try:
        outcome = await refresh_categories(categories, logger)
    except Exception as exc:  # noqa: BLE001
        raise _agent_error(exc) from exc
    finally:
        _refresh_state["running"] = False

    results = []
    for cat, res in outcome.items():
        if isinstance(res, PriceFindings):
            refreshed = res.records_saved
            results.append(RefreshCategoryResult(
                category=cat, ok=True, data_status=res.data_status, refreshed_records=refreshed,
                unavailable_stores=[u.store for u in res.unavailable_stores],
            ))
        else:
            results.append(RefreshCategoryResult(category=cat, ok=False, error=redact_text(str(res or "결과 없음"))[:200]))

    return {
        "refreshed_count": sum(r.refreshed_records for r in results),
        "results": results,
        "agent_logs": [e.to_dict() for e in logger.snapshot()],
        "products": _products(),
        "categories": list_tracked_categories_impl(MAX_AGE_HOURS),
        "elapsed_seconds": round(time.monotonic() - started, 1),
    }


@app.get("/api/prices/refresh/logs", response_model=LiveLogsResponse, tags=["prices"])
def get_refresh_logs(since: int = Query(0, ge=0, le=100_000)) -> dict:
    logger: RunLogger | None = _refresh_state["logger"]
    events = logger.snapshot(since) if logger else []
    return {"session_id": "refresh", "running": _refresh_state["running"],
            "total": since + len(events), "events": [e.to_dict() for e in events]}


@app.post("/api/prices/seed", response_model=SeedResponse, tags=["prices"])
def seed_prices() -> dict:
    """시연용 샘플 데이터(키친타월·주방세제·물티슈)를 넣는다. 일부는 일부러 24시간 이전 값."""
    inserted = seed_demo_data()
    return {"inserted": inserted, "categories": list_tracked_categories_impl(MAX_AGE_HOURS)}


# ---------------------------------------------------------------------------
# 웹 앱 (frontend/dist) 서빙 — 반드시 모든 /api 라우트 뒤에 등록한다
# ---------------------------------------------------------------------------
# 일부 서버 Python의 mimetypes 표에 없는 확장자 (iOS가 manifest를 제대로 읽도록)
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")


def mount_frontend(target: FastAPI, dist: FsPath) -> bool:
    """빌드된 웹 앱을 서빙한다. dist/index.html이 없으면 아무것도 하지 않는다 (개발 중엔 Vite가 담당).

    - /assets/* : 해시 파일명 정적 파일
    - 그 밖의 경로: dist 안의 실제 파일(manifest, 아이콘 등)이면 그 파일, 아니면 index.html (SPA)
    - /api/* 는 여기로 오지 않는다 (없는 API는 JSON 404)
    """
    dist = dist.resolve()
    index = dist / "index.html"
    if not index.is_file():
        log.info("frontend/dist가 없어 웹 앱은 서빙하지 않습니다 (API만 실행).")
        return False
    if (dist / "assets").is_dir():
        target.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @target.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        if path:
            candidate = (dist / path).resolve()
            # 경로 조작(../)으로 dist 밖의 파일을 읽지 못하게 한다
            if candidate.is_file() and candidate.is_relative_to(dist):
                return FileResponse(candidate, headers={"Cache-Control": "public, max-age=3600"})
        # index.html은 배포 즉시 새 버전이 보이도록 캐시하지 않는다
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True


mount_frontend(app, FsPath(os.getenv("FRONTEND_DIST") or PROJECT_ROOT / "frontend" / "dist"))
