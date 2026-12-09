import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  GitBranch,
  Info,
  PackageOpen,
  Search,
  Wrench,
} from "lucide-react";
import type { AgentLog, LogKind } from "../types/api";

const KIND_META: Record<LogKind, { icon: typeof Bot; label: string; className: string }> = {
  agent_start: { icon: Bot, label: "에이전트 시작", className: "text-ink" },
  agent_end: { icon: CheckCircle2, label: "에이전트 완료", className: "text-fresh" },
  tool_call: { icon: Wrench, label: "Tool 호출", className: "text-ink" },
  tool_result: { icon: PackageOpen, label: "Tool 결과", className: "text-ink-soft" },
  web_search: { icon: Search, label: "웹 검색", className: "text-store-lotte" },
  branch: { icon: GitBranch, label: "분기", className: "text-sale" },
  info: { icon: Info, label: "정보", className: "text-ink-soft" },
  error: { icon: AlertTriangle, label: "오류", className: "text-sale" },
};

export const AGENT_STYLE: Record<string, { short: string; color: string }> = {
  Orchestrator: { short: "ORCH", color: "#1B1A17" },
  "Price & DB Agent": { short: "PRICE", color: "#2F7D5B" },
  "Spec & Maker Agent": { short: "SPEC", color: "#1C6FD6" },
  "Review Agent": { short: "REVIEW", color: "#C2255C" },
};

function agentStyle(agent: string) {
  return AGENT_STYLE[agent] ?? { short: agent.slice(0, 6).toUpperCase(), color: "#5A554C" };
}

interface Props {
  logs: AgentLog[];
  live?: boolean;
  defaultOpen?: boolean;
  title?: string;
}

export default function AgentLogsTimeline({ logs, live = false, defaultOpen = false, title }: Props) {
  const [open, setOpen] = useState(defaultOpen || live);
  const [hideResults, setHideResults] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  const counts = useMemo(() => {
    const c = { tool: 0, web: 0, branch: 0, agents: new Set<string>() };
    for (const l of logs) {
      if (l.kind === "tool_call") c.tool += 1;
      if (l.kind === "web_search") c.web += 1;
      if (l.kind === "branch") c.branch += 1;
      c.agents.add(l.agent);
    }
    return c;
  }, [logs]);

  const visible = hideResults ? logs.filter((l) => l.kind !== "tool_result" && l.kind !== "agent_end") : logs;

  useEffect(() => {
    if (live && open) endRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [logs.length, live, open]);

  return (
    <section className="relative overflow-hidden rounded-sm bg-[#FFFDF8] text-ink shadow-[0_1px_0_#D9CEBB,0_8px_24px_-12px_rgba(27,26,23,0.35)]">
      <div className="perforation rotate-180 text-paper" aria-hidden />
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[48px] w-full items-center gap-2 px-3 py-2 text-left sm:gap-3 sm:px-4"
        aria-expanded={open}
      >
        <span className="flex min-w-0 flex-col">
          <span className="font-mono text-[11px] font-semibold tracking-[0.2em] text-ink-soft">
            {title ?? "EXECUTION RECEIPT"}
          </span>
          <span className="text-[12px] text-ink-soft sm:hidden">
            에이전트 {counts.agents.size} · Tool {counts.tool} · 웹검색 {counts.web} · {open ? "접기" : "펼치기"}
          </span>
        </span>
        {live && (
          <span className="relative inline-flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sale opacity-70" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-sale" />
          </span>
        )}
        <span className="ml-auto hidden flex-wrap items-center justify-end gap-1.5 font-mono text-[11px] sm:flex">
          <span className="chip border-ink/20">에이전트 {counts.agents.size}</span>
          <span className="chip border-ink/20">Tool {counts.tool}</span>
          <span className="chip border-store-lotte/40 text-store-lotte">웹검색 {counts.web}</span>
          <span className="chip border-sale/40 text-sale">분기 {counts.branch}</span>
        </span>
        <ChevronDown className={`ml-auto h-5 w-5 shrink-0 transition-transform sm:ml-0 ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <div className="px-3 pb-4 sm:px-4">
          <div className="dashed-rule mb-3 text-ink/30" />
          <div className="mb-2 flex items-center justify-between font-mono text-[10.5px] text-ink-faint">
            <span>{logs.length} STEPS</span>
            <label className="flex min-h-[44px] cursor-pointer items-center gap-1.5 px-1">
              <input
                type="checkbox"
                className="accent-ink"
                checked={hideResults}
                onChange={(e) => setHideResults(e.target.checked)}
              />
              호출만 보기
            </label>
          </div>
          <ol className="scrollbar-thin max-h-[60vh] space-y-0 overflow-y-auto pr-1 sm:max-h-[420px]">
            {visible.map((log, i) => {
              const meta = KIND_META[log.kind] ?? KIND_META.info;
              const Icon = meta.icon;
              const ag = agentStyle(log.agent);
              const emphasized = log.kind === "branch" || log.kind === "error";
              return (
                <li key={`${log.elapsed}-${i}`} className="group relative flex gap-3 pb-2.5 pl-1">
                  {/* 세로 연결선 */}
                  {i < visible.length - 1 && (
                    <span className="absolute left-[15px] top-6 h-[calc(100%-12px)] w-px bg-ink/10" aria-hidden />
                  )}
                  <span
                    className={`relative z-[1] mt-0.5 flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full border bg-[#FFFDF8] ${
                      emphasized ? "border-sale bg-sale-soft" : "border-ink/15"
                    } ${meta.className}`}
                    title={meta.label}
                  >
                    <Icon className="h-3 w-3" strokeWidth={2.4} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                      <span className="font-mono text-[10px] tabular-nums text-ink-faint">
                        {log.elapsed.toFixed(1).padStart(5, " ")}s
                      </span>
                      <span
                        className="rounded-[3px] px-1.5 py-px font-mono text-[9.5px] font-semibold tracking-wider text-white"
                        style={{ backgroundColor: ag.color }}
                      >
                        {ag.short}
                      </span>
                      <span
                        className={`break-all font-mono text-[12px] leading-5 ${
                          emphasized ? "font-semibold text-sale" : log.kind === "tool_result" ? "text-ink-soft" : "text-ink"
                        }`}
                      >
                        {log.action}
                      </span>
                    </div>
                    {log.detail && (
                      <p className="mt-0.5 break-words text-[11.5px] leading-snug text-ink-soft">└ {log.detail}</p>
                    )}
                  </div>
                </li>
              );
            })}
            {live && (
              <li className="flex items-center gap-3 pl-1 pt-1">
                <span className="flex h-[22px] w-[22px] items-center justify-center">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ink/50" />
                </span>
                <span className="relative h-1 w-40 overflow-hidden rounded bg-ink/10">
                  <span className="absolute inset-y-0 w-1/3 animate-scan bg-ink/40" />
                </span>
              </li>
            )}
            <div ref={endRef} />
          </ol>
        </div>
      )}
      <div className="perforation text-paper" aria-hidden />
    </section>
  );
}
