"""에이전트 실행 근거(로그)와 출처 URL 수집기.

- 함수 Tool / Agent-as-Tool 호출은 RunHooks로 잡는다.
- WebSearchTool은 OpenAI 서버에서 실행되는 hosted tool이라 훅이 불리지 않으므로,
  하위 에이전트 실행 결과(new_items)에서 검색 쿼리와 인용 URL을 꺼내 기록한다.
"""

from __future__ import annotations

import json
from urllib.parse import urlparse
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from agents import Agent, RunContextWrapper, RunHooks, Tool
from agents.items import MessageOutputItem

KIND_ICONS = {
    "agent_start": "🤖",
    "agent_end": "✅",
    "tool_call": "🛠️",
    "tool_result": "📦",
    "web_search": "🔎",
    "branch": "🔀",
    "info": "ℹ️",
    "error": "⚠️",
}


@dataclass
class LogEvent:
    elapsed: float
    agent: str
    kind: str
    action: str
    detail: str = ""

    @property
    def icon(self) -> str:
        return KIND_ICONS.get(self.kind, "•")

    def as_line(self) -> str:
        return f"[{self.elapsed:6.1f}s] {self.icon} {self.agent} | {self.action}"

    def to_dict(self) -> dict:
        return {"elapsed": self.elapsed, "agent": self.agent, "kind": self.kind,
                "action": self.action, "detail": self.detail}


@dataclass
class Source:
    title: str
    url: str
    agent: str


@dataclass
class RunLogger:
    """스레드 안전한 이벤트/출처 저장소. Streamlit 메인 스레드가 실행 중에 읽어 간다."""

    started_at: float = field(default_factory=time.monotonic)
    events: list[LogEvent] = field(default_factory=list)
    sources: dict[str, Source] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def log(self, agent: str, kind: str, action: str, detail: str = "") -> None:
        ev = LogEvent(round(time.monotonic() - self.started_at, 1), agent, kind, action, detail)
        with self._lock:
            self.events.append(ev)

    def add_source(self, url: str, title: str, agent: str) -> None:
        if not url or not url.startswith("http"):
            return
        clean = url.split("?utm_source=openai")[0].split("&utm_source=openai")[0]
        with self._lock:
            if clean not in self.sources:
                self.sources[clean] = Source(title or clean, clean, agent)

    def snapshot(self, start: int = 0) -> list[LogEvent]:
        with self._lock:
            return list(self.events[start:])

    def source_list(self) -> list[Source]:
        with self._lock:
            return list(self.sources.values())

    def counts(self) -> dict[str, int]:
        with self._lock:
            out: dict[str, int] = {}
            for ev in self.events:
                out[ev.kind] = out.get(ev.kind, 0) + 1
            return out


def _short(value: Any, limit: int = 300) -> str:
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False, default=str)
        except TypeError:
            value = str(value)
    value = value.replace("\n", " ")
    return value if len(value) <= limit else value[:limit] + " …"


class LoggingHooks(RunHooks[Any]):
    """오케스트레이터와 모든 하위 에이전트 실행에 공통으로 붙는 훅."""

    def __init__(self, logger: RunLogger):
        self.logger = logger

    async def on_agent_start(self, context: RunContextWrapper[Any], agent: Agent[Any]) -> None:
        self.logger.log(agent.name, "agent_start", "에이전트 실행 시작")

    async def on_agent_end(self, context: RunContextWrapper[Any], agent: Agent[Any], output: Any) -> None:
        self.logger.log(agent.name, "agent_end", "에이전트 응답 완료")

    async def on_llm_end(self, context: RunContextWrapper[Any], agent: Agent[Any], response: Any) -> None:
        # WebSearchTool은 OpenAI 서버에서 실행돼 tool 훅이 불리지 않는다.
        # 모델 응답 직후 출력 항목에서 web_search_call을 찾아 실시간으로 기록한다.
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) != "web_search_call":
                continue
            action = getattr(item, "action", None)
            query = getattr(action, "query", None) or getattr(action, "url", None) or ""
            queries = getattr(action, "queries", None)
            if queries and not query:
                query = " / ".join(queries)
            self.logger.log(agent.name, "web_search", f"web_search(query='{query or '…'}')",
                            f"웹 검색 {getattr(item, 'status', '')}".strip())
            ctx = context.context
            if ctx is not None and hasattr(ctx, "web_search_count"):
                ctx.web_search_count += 1
            sources = [getattr(src, "url", None) for src in (getattr(action, "sources", None) or [])]
            sources = [u for u in sources if u]
            if ctx is not None and hasattr(ctx, "seen_urls"):
                ctx.seen_urls.update(sources)
            if sources:
                self.logger.log(agent.name, "info", f"검색 결과 URL {len(sources)}개 확보",
                                ", ".join(sorted({(urlparse(u).hostname or "") for u in sources}))[:300])

    async def on_tool_start(self, context: RunContextWrapper[Any], agent: Agent[Any], tool: Tool) -> None:
        args = getattr(context, "tool_arguments", "") or ""
        if tool.name == "web_search":
            # Gemini 모드: Google Search Grounding을 감싼 함수 Tool
            query = _as_data(args).get("query", "") if isinstance(_as_data(args), dict) else ""
            self.logger.log(agent.name, "web_search", f"web_search(query='{query or '…'}')", "Google 검색 Grounding")
            return
        detail = SOURCE_TOOL_LABELS.get(tool.name, "")
        if tool.name in SUB_AGENT_TOOLS:
            detail = f"하위 에이전트 위임 → {SUB_AGENT_TOOLS[tool.name]}"
        self.logger.log(agent.name, "tool_call", format_call(tool.name, args), detail)

    async def on_tool_end(
        self, context: RunContextWrapper[Any], agent: Agent[Any], tool: Tool, result: Any
    ) -> None:
        if tool.name == "web_search":
            data = _as_data(result)
            if isinstance(data, dict) and data.get("error"):
                self.logger.log(agent.name, "error", "web_search 실패", str(data["error"]))
                return
            srcs = data.get("sources", []) if isinstance(data, dict) else []
            for src in srcs:
                self.logger.add_source(src.get("url", ""), src.get("title", ""), agent.name)
            hosts = sorted({(urlparse(s.get("url", "")).hostname or "") for s in srcs})
            self.logger.log(agent.name, "info", f"검색 결과 URL {len(srcs)}개 확보", ", ".join(hosts)[:300])
            return
        self.logger.log(agent.name, "tool_result", f"{tool.name} 완료",
                        summarize_tool_result(tool.name, result))


# 정형 데이터 소스 Tool → 타임라인에 보여줄 출처 이름
SOURCE_TOOL_LABELS = {
    "search_coupang_partners": "정형 소스: 쿠팡 파트너스 API",
    "search_champrice": "정형 소스: 한국소비자원 참가격",
    "search_kamis": "정형 소스: KAMIS 농산물유통정보",
    "search_local_price": "정형 소스: 지자체 물가정보",
    "search_daiso_mcp": "MCP: 다이소·올리브영·편의점",
    "search_coupang_mcp": "MCP: 쿠팡",
}

SUB_AGENT_TOOLS = {
    "price_db_agent": "Price & DB Agent",
    "spec_maker_agent": "Spec & Maker Agent",
    "review_agent": "Review Agent",
}


def _as_data(result: Any) -> Any:
    if isinstance(result, str):
        try:
            return json.loads(result)
        except (json.JSONDecodeError, TypeError):
            return result
    return result


def format_call(name: str, raw_args: str) -> str:
    """get_cached_prices(category='키친타월', max_age_hours=24) 형태로 만든다."""
    args = _as_data(raw_args)
    if not isinstance(args, dict):
        return f"{name}({_short(raw_args, 80)})" if raw_args else f"{name}()"
    parts = []
    for k, v in args.items():
        if v is None:
            continue
        text = repr(v) if not isinstance(v, str) else "'" + v.replace("\n", " / ") + "'"
        parts.append(f"{k}={_short(text, 70)}")
    return f"{name}({', '.join(parts)})"


def summarize_tool_result(name: str, result: Any) -> str:
    """로그 타임라인에 보여줄 사람이 읽기 쉬운 결과 요약."""
    data = _as_data(result)
    if isinstance(data, dict) and data.get("error"):
        return f"오류: {data['error']}"
    if name == "get_cached_prices" and isinstance(data, dict):
        verdict = "만료/부재 → 웹 갱신 필요" if data.get("is_stale") else "24시간 이내 → 캐시 사용 가능"
        missing = ", ".join(data.get("missing_stores") or []) or "없음"
        return (f"레코드 {data.get('record_count', 0)}건 · {verdict} ({data.get('stale_reason')}) · "
                f"미등록 구매처: {missing}")
    if name == "upsert_price_record" and isinstance(data, dict):
        if not data.get("ok"):
            return f"저장 실패: {data.get('error')}"
        rec = data.get("record") or {}
        action = "신규 저장" if data.get("action") == "inserted" else "갱신"
        return (f"DB {action}: [{rec.get('store')}] {rec.get('product_name')} · "
                f"{rec.get('price', 0):,}원 · {data.get('unit_price_label')}")
    if name == "save_offer" and isinstance(data, dict):
        if not data.get("ok"):
            return f"저장 실패: {data.get('error')}"
        rec = data.get("record") or {}
        return (f"DB 저장({data.get('source_type')}): [{rec.get('store')}] {rec.get('product_name')} · "
                f"{rec.get('price', 0):,}원 · {data.get('unit_price_label')}")
    if name in SOURCE_TOOL_LABELS and isinstance(data, dict):
        items = data.get("items") or []
        status = data.get("status", "")
        label = {"ok": "조회 성공", "cache": "캐시 사용", "skipped": "미설정 → 건너뜀",
                 "rate_limited": "호출 한도 도달 → 건너뜀", "error": "실패",
                 "duplicate": "중복 검색 차단", "limit": "실행당 호출 한도 → web_search로 보완"}.get(status, status)
        msg = f" · {data.get('message')}" if data.get("message") and status != "ok" else ""
        return f"{label} · 결과 {len(items)}건{msg}"
    if name == "calculate_unit_price" and isinstance(data, dict):
        return f"실구매가 {data.get('total_price', 0):,}원 · {data.get('unit_price_label')}"
    if name == "update_product_maker" and isinstance(data, dict):
        return f"제조사 기록: {data.get('maker')}" if data.get("ok") else f"실패: {data.get('error')}"
    if name == "list_tracked_categories" and isinstance(data, list):
        return f"추적 품목 {len(data)}개: " + ", ".join(str(c.get("category")) for c in data)
    if name in SUB_AGENT_TOOLS:
        text = str(result)
        n_src = text.count("http")
        return f"분석 결과 수신 ({len(text):,}자, 링크 {n_src}개)"
    return _short(result, 300)


def record_hosted_tool_activity(logger: RunLogger, run_result: Any) -> list[tuple[str, str]]:
    """하위 에이전트 실행 결과의 메시지에서 인용(url_citation) URL을 모아 (title, url) 목록을 돌려준다.

    웹 검색 호출 자체는 LoggingHooks.on_llm_end가 실시간으로 기록한다.
    """
    agent_name = getattr(getattr(run_result, "last_agent", None), "name", "SubAgent")
    citations: list[tuple[str, str]] = []
    for item in getattr(run_result, "new_items", []):
        if not isinstance(item, MessageOutputItem):
            continue
        for part in getattr(item.raw_item, "content", []) or []:
            for ann in getattr(part, "annotations", []) or []:
                if getattr(ann, "type", None) == "url_citation":
                    url = getattr(ann, "url", "")
                    title = getattr(ann, "title", "") or url
                    logger.add_source(url, title, agent_name)
                    citations.append((title, url))
    return citations
