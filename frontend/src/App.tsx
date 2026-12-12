import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  CheckCircle2,
  Database,
  FlaskConical,
  MessageSquareQuote,
  RotateCcw,
  TriangleAlert,
  Wallet,
  X,
} from "lucide-react";
import { api, ApiError } from "./api/client";
import type { AgentLog, ChatResponse, ConfigResponse, PricesResponse, RefreshResponse } from "./types/api";
import { newSessionId } from "./lib/format";
import ChatMessage, { type ThreadItem } from "./components/ChatMessage";
import PriceDbView from "./components/PriceDbView";
import { AppHeader, BottomTabBar, SourcesSheet, type MainTab } from "./components/AppChrome";

/** 자주 사는 품목 원터치 퀵칩 */
const QUICK_CHIPS = ["키친타월", "주방세제", "계란 30구", "물티슈", "생수 2L"];
const WELCOME_PROMPTS = [
  { text: "키친타월 가성비 비교해줘", hint: "단가 비교" },
  { text: "주방세제 추천해줘", hint: "종합 추천" },
  { text: "계란 30구 어디가 제일 싸?", hint: "최저가 구매처" },
];
const MAX_QUERY_LENGTH = 100;

type Toast = { id: number; kind: "ok" | "error"; text: string };

/** 응답 연결이 끊긴 뒤 서버의 분석 결과를 기다리는 최대 시간 (서버 분석 상한 420초 + 여유) */
const RECOVER_TIMEOUT_MS = 8 * 60 * 1000;
const RECOVER_POLL_MS = 2000;
const RECOVERABLE_STATUS = new Set([0, 409, 502, 504, 524]);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** 화면이 다시 보일 때까지 기다린다 (iOS는 백그라운드에서 타이머·네트워크를 멈춘다) */
function whenVisible(): Promise<void> {
  if (document.visibilityState === "visible") return Promise.resolve();
  return new Promise((resolve) => {
    const on = () => {
      if (document.visibilityState === "visible") {
        document.removeEventListener("visibilitychange", on);
        resolve();
      }
    };
    document.addEventListener("visibilitychange", on);
  });
}

/**
 * POST /api/chat 응답을 받기 전에 연결이 끊긴 경우(모바일 백그라운드 전환·화면 꺼짐 등),
 * 서버는 분석을 계속하므로 끝날 때까지 기다렸다가 결과를 받아 온다.
 * 이 메시지의 결과를 찾지 못하면 null.
 */
async function recoverChatResult(sessionId: string, message: string): Promise<ChatResponse | null> {
  const deadline = Date.now() + RECOVER_TIMEOUT_MS;
  while (Date.now() < deadline) {
    await whenVisible();
    try {
      const r = await api.chatResult(sessionId);
      if (r.message !== message || r.state === "none") return null;
      if (r.state === "completed" && r.result) return r.result;
      if (r.state === "failed") throw new ApiError(r.error_status ?? 500, r.error ?? "분석에 실패했습니다.");
    } catch (e) {
      if (e instanceof ApiError && e.status !== 0) throw e;
      /* 네트워크가 아직 돌아오지 않음 → 다시 시도 */
    }
    await sleep(RECOVER_POLL_MS);
  }
  return null;
}

let idSeq = 0;
const nextId = () => `m${Date.now()}-${idSeq++}`;
const errText = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : String(e));

export default function App() {
  const [tab, setTab] = useState<MainTab>("analyze");
  const [sessionId, setSessionId] = useState(newSessionId);
  const [thread, setThread] = useState<ThreadItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [prices, setPrices] = useState<PricesResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState<"one" | "all" | null>(null);
  const [refreshLogs, setRefreshLogs] = useState<AgentLog[]>([]);
  const [lastRefresh, setLastRefresh] = useState<RefreshResponse | null>(null);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const scrollRef = useRef<HTMLElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const toast = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4500);
  }, []);

  /* ---------------- 설정 · 가격 DB ---------------- */
  const loadConfig = useCallback(async () => {
    try {
      setConfig(await api.config());
    } catch {
      /* 아래 loadPrices가 연결 오류를 표시한다 */
    }
  }, []);

  const loadPrices = useCallback(async () => {
    try {
      const p = await api.prices();
      setPrices(p);
      setBackendError(null);
      setSelected((cur) => cur ?? p.categories[0]?.category ?? null);
    } catch (e) {
      setBackendError(errText(e));
    }
  }, []);

  useEffect(() => {
    void loadConfig();
    void loadPrices();
  }, [loadConfig, loadPrices]);

  const seed = useCallback(async () => {
    try {
      const r = await api.seed();
      await loadPrices();
      toast("ok", r.inserted ? `샘플 레코드 ${r.inserted}건을 넣었습니다.` : "샘플 데이터가 이미 있습니다.");
    } catch (e) {
      toast("error", errText(e));
    }
  }, [loadPrices, toast]);

  const refresh = useCallback(
    async (category: string | null) => {
      setRefreshing(category ? "one" : "all");
      setRefreshLogs([]);
      let since = 0;
      const timer = window.setInterval(async () => {
        try {
          const r = await api.refreshLogs(since);
          if (r.running && r.events.length) {
            since = r.total;
            setRefreshLogs((prev) => [...prev, ...r.events]);
          }
        } catch {
          /* 폴링 실패는 무시 */
        }
      }, 1000);
      try {
        const result = await api.refresh(category);
        setLastRefresh(result);
        setRefreshLogs(result.agent_logs);
        setPrices((p) => (p ? { ...p, products: result.products, categories: result.categories } : p));
        void loadPrices();
        const failed = result.results.filter((r) => !r.ok);
        toast(
          failed.length ? "error" : "ok",
          failed.length
            ? `일부 품목 최신화 실패: ${failed.map((f) => f.category).join(", ")}`
            : `${category ?? "전체 품목"} 최신화 완료 · 저장 ${result.refreshed_count}건`,
        );
      } catch (e) {
        toast("error", errText(e));
      } finally {
        window.clearInterval(timer);
        setRefreshing(null);
      }
    },
    [loadPrices, toast],
  );

  /* ---------------- 분석(채팅) ---------------- */
  const send = useCallback(
    async (raw: string) => {
      const text = raw.trim().slice(0, MAX_QUERY_LENGTH);
      if (!text || sending) return;
      setTab("analyze");
      setInput("");
      setSending(true);
      inputRef.current?.blur(); // iOS: 키보드를 내려 결과를 보이게
      const pendingId = nextId();
      setThread((t) => [...t, { id: nextId(), role: "user", text }, { id: pendingId, role: "pending", logs: [] }]);

      // 실행 중 근거 로그를 1초마다 받아 와 실시간 타임라인을 그린다.
      let since = 0;
      const timer = window.setInterval(async () => {
        try {
          const r = await api.chatLogs(sessionId, since);
          if (r.running && r.events.length) {
            since = r.total;
            setThread((t) =>
              t.map((it) => (it.id === pendingId && it.role === "pending" ? { ...it, logs: [...it.logs, ...r.events] } : it)),
            );
          }
        } catch {
          /* 폴링 실패는 무시 */
        }
      }, 1000);

      const showResponse = (response: ChatResponse) => {
        setThread((t) => t.map((it) => (it.id === pendingId ? { id: pendingId, role: "assistant", response } : it)));
        if (response.status === "completed") void loadPrices();
      };
      const showError = (e: unknown) =>
        setThread((t) =>
          t.map((it) => (it.id === pendingId ? { id: pendingId, role: "error", text: errText(e), retryText: text } : it)),
        );

      try {
        showResponse(await api.chat({ session_id: sessionId, message: text }));
      } catch (e) {
        // 서버는 분석을 계속하므로, 응답만 못 받은 경우엔 끝날 때까지 기다렸다가 결과를 다시 받아 온다.
        //   0 = 응답 전에 연결이 끊김(모바일 백그라운드 전환 등), 409 = 같은 질문의 이전 분석이 아직 진행 중,
        //   502/504/524 = 앞단 프록시(Cloudflare 등)의 응답 대기 시간 초과. 서버 쪽 실패라면 /result가 그 사유를 준다.
        if (e instanceof ApiError && RECOVERABLE_STATUS.has(e.status)) {
          try {
            const recovered = await recoverChatResult(sessionId, text);
            if (recovered) showResponse(recovered);
            else showError(e);
          } catch (e2) {
            showError(e2);
          }
        } else {
          showError(e);
        }
      } finally {
        window.clearInterval(timer);
        setSending(false);
      }
    },
    [sending, sessionId, loadPrices],
  );

  const newChat = useCallback(async () => {
    if (sending) return;
    try {
      await api.resetSession(sessionId);
    } catch {
      /* 서버 세션이 없어도 새로 시작 */
    }
    setSessionId(newSessionId());
    setThread([]);
  }, [sending, sessionId]);

  useEffect(() => {
    if (tab === "analyze") bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [thread.length, tab]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 });
  }, [tab]);

  const lastItem = thread.at(-1);
  const awaitingAnswer = lastItem?.role === "assistant" && lastItem.response.status === "needs_clarification" && !sending;
  const canRun = !backendError && config?.llm.configured !== false;

  return (
    <div className="flex h-[100dvh] flex-col">
      <AppHeader
        config={config}
        tab={tab}
        onTab={setTab}
        onOpenSources={() => {
          void loadConfig();
          setSourcesOpen(true);
        }}
      />

      <main ref={scrollRef} className="safe-x scrollbar-thin min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="mx-auto w-full max-w-6xl px-3 py-4 sm:px-6 sm:py-6">
          {tab === "db" ? (
            <PriceDbView
              prices={prices}
              backendError={backendError}
              selected={selected}
              onSelect={setSelected}
              refreshing={refreshing}
              refreshLogs={refreshLogs}
              lastRefresh={lastRefresh}
              onRefresh={refresh}
              onSeed={seed}
              canRun={canRun}
            />
          ) : thread.length === 0 ? (
            <Welcome onPick={send} disabled={sending || !canRun} backendError={backendError} />
          ) : (
            <div className="space-y-6">
              {thread.map((item) => (
                <ChatMessage
                  key={item.id}
                  item={item}
                  interactive={awaitingAnswer && item === lastItem}
                  onOption={send}
                  onRetry={send}
                />
              ))}
            </div>
          )}
          <div ref={bottomRef} className="h-2" />
        </div>
      </main>

      {tab === "analyze" && (
        <div className="safe-x shrink-0 border-t-2 border-ink bg-paper-deep/95 backdrop-blur md:safe-bottom">
          <div className="mx-auto max-w-6xl px-3 pb-2 pt-2 sm:px-6">
            {awaitingAnswer && (
              <p className="mb-1.5 font-mono text-[11.5px] font-semibold text-sale">↳ 확인 질문에 답해 주세요 (위 선택지를 눌러도 됩니다)</p>
            )}
            {/* 퀵칩: 이 줄만 가로 스크롤 */}
            <div className="-mx-3 mb-2 overflow-x-auto px-3 sm:mx-0 sm:px-0">
              <div className="flex w-max gap-1.5">
                {thread.length > 0 && (
                  <button
                    onClick={newChat}
                    disabled={sending}
                    className="flex min-h-[44px] items-center gap-1 border-2 border-ink bg-ink px-3 text-[13px] font-semibold text-paper disabled:opacity-50"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> 새 분석
                  </button>
                )}
                {QUICK_CHIPS.map((q) => (
                  <button
                    key={q}
                    onClick={() => void send(q)}
                    disabled={sending || !canRun}
                    className="min-h-[44px] border-2 border-ink/70 bg-[#FFFDF8] px-3.5 text-[14px] font-semibold active:bg-tag disabled:opacity-50"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
            <form
              className="flex items-stretch gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void send(input);
              }}
            >
              <input
                ref={inputRef}
                type="search"
                enterKeyHint="search"
                autoComplete="off"
                maxLength={MAX_QUERY_LENGTH}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={sending ? "에이전트가 분석 중입니다…" : "품목이나 제품명 (예: 크리넥스 키친타월)"}
                disabled={sending}
                aria-label="검색어"
                className="min-h-[48px] min-w-0 flex-1 border-2 border-ink bg-[#FFFDF8] px-3.5 text-base shadow-tag-sm outline-none placeholder:text-ink-faint focus:shadow-tag disabled:opacity-60"
              />
              <button
                type="submit"
                disabled={sending || !input.trim() || !canRun}
                className="btn-primary min-h-[48px] w-[52px] shrink-0 p-0"
                aria-label="분석하기"
              >
                <ArrowUp className="h-5 w-5" strokeWidth={2.6} />
              </button>
            </form>
          </div>
        </div>
      )}

      <BottomTabBar tab={tab} onTab={setTab} busy={sending} />
      <SourcesSheet open={sourcesOpen} config={config} onClose={() => setSourcesOpen(false)} />

      {/* 토스트 */}
      <div className="safe-top pointer-events-none fixed inset-x-3 top-2 z-50 flex flex-col items-end gap-2 sm:left-auto sm:right-4 sm:w-[340px]">
        {toasts.map((t) => (
          <div
            key={t.id}
            role="status"
            className={`pointer-events-auto flex w-full animate-toast-in items-start gap-2 border-2 border-ink px-3 py-2.5 text-[13.5px] shadow-tag ${
              t.kind === "ok" ? "bg-tag" : "bg-sale text-white"
            }`}
          >
            {t.kind === "ok" ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" /> : <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />}
            <span className="min-w-0 flex-1 break-words">{t.text}</span>
            <button
              onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}
              aria-label="닫기"
              className="-m-2 flex h-11 w-11 shrink-0 items-center justify-center"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
function Welcome({ onPick, disabled, backendError }: { onPick: (t: string) => void; disabled: boolean; backendError: string | null }) {
  const steps = [
    { icon: Database, title: "캐시 → 정형 API", body: "24시간 캐시, 쿠팡·참가격·MCP 등 설정된 소스 우선", color: "#2F7D5B" },
    { icon: Wallet, title: "Python 단가 계산", body: "배송비 포함 실구매가와 100g·100매·1개당 가격", color: "#1B1A17" },
    { icon: FlaskConical, title: "스펙·제조사", body: "PB 상품의 실제 OEM 제조사까지", color: "#1C6FD6" },
    { icon: MessageSquareQuote, title: "리뷰 분석", body: "후기에서 치명적 단점을 찾아냄", color: "#C2255C" },
  ];
  return (
    <div className="pt-2 sm:pt-8">
      <p className="animate-rise font-mono text-[10.5px] font-semibold uppercase tracking-[0.28em] text-ink-soft">
        쿠팡 · 다이소 · 이마트 · 롯데마트
      </p>
      <h2 className="mt-2 animate-rise font-display text-[38px] leading-[1.05] tracking-tight sm:text-[60px]" style={{ animationDelay: "60ms" }}>
        오늘 장보기,
        <br />
        <span className="relative inline-block">
          <span className="relative z-[1]">어디서 사야 이득?</span>
          <span className="absolute inset-x-[-4px] bottom-1 z-0 h-[38%] -rotate-1 bg-tag" aria-hidden />
        </span>
      </h2>
      <p className="mt-3 max-w-xl animate-rise text-[15px] leading-relaxed text-ink-soft" style={{ animationDelay: "120ms" }}>
        품목을 말하면 4개의 에이전트가 가격·스펙·리뷰를 나눠 조사하고, 근거와 출처를 붙여 최적의 구매처를 골라 드립니다.
      </p>

      {backendError && <p className="mt-4 border-2 border-sale bg-sale-soft px-3 py-2 text-[13px] text-sale">{backendError}</p>}

      <div className="mt-6 grid gap-2.5 sm:grid-cols-3">
        {WELCOME_PROMPTS.map((p, i) => (
          <button
            key={p.text}
            disabled={disabled}
            onClick={() => onPick(p.text)}
            className="group relative min-h-[64px] animate-rise border-2 border-ink bg-[#FFFDF8] px-4 py-3 text-left shadow-tag-sm transition-all hover:-translate-x-0.5 hover:-translate-y-0.5 hover:bg-tag hover:shadow-tag active:bg-tag disabled:opacity-50"
            style={{ animationDelay: `${180 + i * 70}ms` }}
          >
            <span className="font-mono text-[10px] font-semibold text-ink-faint group-hover:text-ink/70">
              0{i + 1} · {p.hint}
            </span>
            <span className="mt-1 block text-[16px] font-semibold">“{p.text}”</span>
            <ArrowUp className="absolute right-3 top-3 h-4 w-4 rotate-45 opacity-40 transition-opacity group-hover:opacity-100" />
          </button>
        ))}
      </div>

      <div className="mt-8 grid grid-cols-2 border-2 border-ink bg-[#FFFDF8] sm:grid-cols-4">
        {steps.map((s, i) => (
          <div
            key={s.title}
            className={`animate-rise p-3 sm:p-4 ${i % 2 === 1 ? "border-l-2 border-dashed border-ink/25" : ""} ${
              i >= 2 ? "border-t-2 border-dashed border-ink/25 sm:border-t-0" : ""
            } ${i === 2 ? "sm:border-l-2" : ""}`}
            style={{ animationDelay: `${420 + i * 60}ms` }}
          >
            <s.icon className="h-5 w-5" style={{ color: s.color }} />
            <p className="mt-1.5 text-[13.5px] font-semibold">{s.title}</p>
            <p className="mt-0.5 text-[12px] leading-snug text-ink-soft">{s.body}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
