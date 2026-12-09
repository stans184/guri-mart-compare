import { useEffect } from "react";
import { Database, Plug, ScanSearch, ShoppingBasket, X } from "lucide-react";
import type { ConfigResponse } from "../types/api";
import { DATA_SOURCE_META } from "../lib/format";

export type MainTab = "analyze" | "db";

export const TABS: { key: MainTab; label: string; icon: typeof ScanSearch }[] = [
  { key: "analyze", label: "장보기 분석", icon: ScanSearch },
  { key: "db", label: "가격 DB 리스트", icon: Database },
];

/* ------------------------------------------------------------------ */
/* 상단 헤더: 타이틀 + LLM 배지 + 데이터 소스 상태 + (데스크톱) 탭        */
/* ------------------------------------------------------------------ */
export function activeSourceCount(config: ConfigResponse | null): [number, number] {
  if (!config) return [0, DATA_SOURCE_META.length];
  const on = DATA_SOURCE_META.filter((m) => {
    const s = config.sources[m.key];
    return s?.configured && s.connected !== false;
  }).length;
  return [on, DATA_SOURCE_META.length];
}

export function LlmBadge({ config }: { config: ConfigResponse | null }) {
  if (!config) return <span className="chip border-ink/20 text-ink-faint">LLM …</span>;
  const { provider, model, configured } = config.llm;
  const isGemini = provider === "gemini";
  return (
    <span
      title={`${provider} · ${model}${configured ? "" : " (API 키 미설정)"}`}
      className={`inline-flex h-7 shrink-0 items-center gap-1.5 border-2 border-ink px-2 font-mono text-[11px] font-semibold ${
        isGemini ? "bg-store-lotte text-white" : "bg-ink text-tag"
      }`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${configured ? "bg-fresh-soft" : "bg-sale"}`} aria-hidden />
      {isGemini ? "Gemini" : "OpenAI"}
    </span>
  );
}

interface HeaderProps {
  config: ConfigResponse | null;
  tab: MainTab;
  onTab: (t: MainTab) => void;
  onOpenSources: () => void;
}

export function AppHeader({ config, tab, onTab, onOpenSources }: HeaderProps) {
  const [on, total] = activeSourceCount(config);
  return (
    <header className="safe-top z-20 shrink-0 border-b-2 border-ink bg-paper/95 backdrop-blur">
      <div className="safe-x mx-auto flex h-14 max-w-6xl items-center gap-2 px-3 sm:px-6">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center border-2 border-ink bg-tag shadow-tag-sm">
          <ShoppingBasket className="h-4 w-4" strokeWidth={2.4} />
        </div>
        <div className="min-w-0">
          <h1 className="truncate font-display text-[20px] leading-none">스마트 장보기</h1>
          <p className="hidden font-mono text-[9.5px] tracking-[0.25em] text-ink-soft sm:block">MULTI-AGENT ADVISOR</p>
        </div>

        <nav className="ml-6 hidden h-full items-stretch md:flex" aria-label="메인 탭">
          {TABS.map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              onClick={() => onTab(key)}
              aria-current={tab === key ? "page" : undefined}
              className={`flex min-h-[44px] items-center gap-1.5 border-b-4 px-4 text-[14px] font-semibold transition-colors ${
                tab === key ? "border-ink text-ink" : "border-transparent text-ink-soft hover:text-ink"
              }`}
            >
              <Icon className="h-4 w-4" /> {label}
            </button>
          ))}
        </nav>

        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          <LlmBadge config={config} />
          <button
            onClick={onOpenSources}
            className="flex h-11 min-w-[44px] items-center justify-center gap-1 border-2 border-ink bg-[#FFFDF8] px-2 font-mono text-[12px] font-semibold shadow-tag-sm active:translate-y-px active:shadow-none"
            aria-label={`데이터 소스 상태 (${on}/${total} 활성)`}
          >
            <Plug className="h-4 w-4" />
            <span>
              {on}/{total}
            </span>
          </button>
        </div>
      </div>
    </header>
  );
}

/* ------------------------------------------------------------------ */
/* 하단 고정 탭바 (모바일)                                              */
/* ------------------------------------------------------------------ */
export function BottomTabBar({ tab, onTab, busy }: { tab: MainTab; onTab: (t: MainTab) => void; busy: boolean }) {
  return (
    <nav className="safe-bottom safe-x z-20 shrink-0 border-t-2 border-ink bg-ink md:hidden" aria-label="메인 탭">
      <div className="flex">
        {TABS.map(({ key, label, icon: Icon }) => {
          const active = tab === key;
          return (
            <button
              key={key}
              onClick={() => onTab(key)}
              aria-current={active ? "page" : undefined}
              className={`relative flex min-h-[56px] flex-1 flex-col items-center justify-center gap-0.5 text-[12px] font-semibold ${
                active ? "text-tag" : "text-paper/60"
              }`}
            >
              {active && <span className="absolute inset-x-6 top-0 h-[3px] bg-tag" aria-hidden />}
              <Icon className="h-5 w-5" />
              {label}
              {key === "analyze" && busy && (
                <span className="absolute right-[calc(50%-34px)] top-2 h-2 w-2 animate-pulse rounded-full bg-sale" />
              )}
            </button>
          );
        })}
      </div>
    </nav>
  );
}

/* ------------------------------------------------------------------ */
/* 데이터 소스 상태 시트 (모바일: 바텀 시트, 데스크톱: 우측 드로어)         */
/* ------------------------------------------------------------------ */
export function SourcesSheet({ open, config, onClose }: { open: boolean; config: ConfigResponse | null; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex items-end justify-center md:items-stretch md:justify-end" role="dialog" aria-modal="true" aria-label="데이터 소스 상태">
      <button className="absolute inset-0 bg-ink/50" aria-label="닫기" onClick={onClose} />
      <div className="safe-bottom relative max-h-[85dvh] w-full animate-rise overflow-y-auto border-t-2 border-ink bg-paper md:h-full md:max-h-none md:w-[400px] md:border-l-2 md:border-t-0">
        <div className="sticky top-0 flex items-center gap-2 border-b-2 border-ink bg-paper px-4 py-2">
          <Plug className="h-4 w-4" />
          <h2 className="font-display text-[18px]">데이터 소스</h2>
          <button onClick={onClose} className="ml-auto flex h-11 w-11 items-center justify-center" aria-label="닫기">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 px-4 py-4">
          <section className="border-2 border-ink bg-[#FFFDF8] p-3">
            <p className="font-mono text-[10.5px] tracking-[0.2em] text-ink-soft">ACTIVE LLM</p>
            <div className="mt-1 flex items-center gap-2">
              <LlmBadge config={config} />
              <span className="min-w-0 truncate font-mono text-[13px]">{config?.llm.model ?? "—"}</span>
            </div>
            {config && !config.llm.configured && (
              <p className="mt-2 text-[12.5px] text-sale">
                {config.llm.provider === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY"}가 서버 .env에 없습니다.
              </p>
            )}
          </section>

          <ul className="space-y-2">
            {DATA_SOURCE_META.map((m) => {
              const s = config?.sources[m.key];
              const state = !s?.configured ? "off" : s.connected === false ? "fail" : "on";
              return (
                <li key={m.key} className="flex items-center gap-3 border-2 border-ink/15 bg-[#FFFDF8] px-3 py-2.5">
                  <span
                    className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                      state === "on" ? "bg-fresh" : state === "fail" ? "bg-sale" : "bg-ink/20"
                    }`}
                    aria-hidden
                  />
                  <div className="min-w-0 flex-1">
                    <p className="text-[13.5px] font-semibold">{m.name}</p>
                    <p className="text-[12px] leading-snug text-ink-soft">{m.desc}</p>
                  </div>
                  <span
                    className={`chip shrink-0 font-mono ${
                      state === "on"
                        ? "border-fresh/40 bg-fresh-soft text-fresh"
                        : state === "fail"
                          ? "border-sale/40 bg-sale-soft text-sale"
                          : "border-ink/20 text-ink-faint"
                    }`}
                  >
                    {state === "on" ? (m.kind === "mcp" ? "연결됨" : "활성") : state === "fail" ? "연결 실패" : "미설정"}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="text-[12px] leading-relaxed text-ink-soft">
            키와 MCP 주소는 서버의 <code className="font-mono">.env</code>에서만 설정합니다. 미설정이거나 호출에 실패한 소스는
            건너뛰고 웹 검색으로 보완합니다. 이 화면은 키 값을 받지 않고 활성 여부만 표시합니다.
          </p>
        </div>
      </div>
    </div>
  );
}
