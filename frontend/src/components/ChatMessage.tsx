import { AlertTriangle, CornerDownRight, HelpCircle, ShoppingBasket } from "lucide-react";
import type { AgentLog, ChatResponse } from "../types/api";
import AgentLogsTimeline from "./AgentLogsTimeline";
import ComparisonReport from "./ComparisonReport";

export type ThreadItem =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; response: ChatResponse }
  | { id: string; role: "error"; text: string; retryText?: string }
  | { id: string; role: "pending"; logs: AgentLog[] };

interface Props {
  item: ThreadItem;
  /** 가장 최근 확인 질문일 때만 선택지를 누를 수 있다 */
  interactive?: boolean;
  onOption?: (text: string) => void;
  onRetry?: (text: string) => void;
}

function Avatar() {
  return (
    <div className="hidden h-9 w-9 shrink-0 items-center justify-center border-2 border-ink bg-tag shadow-tag-sm sm:flex">
      <ShoppingBasket className="h-4 w-4" strokeWidth={2.4} />
    </div>
  );
}

function Markdownish({ text }: { text: string }) {
  // reply의 **굵게**만 가볍게 처리 (전체 마크다운은 리포트 영역에서 렌더링)
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("**") && p.endsWith("**") ? (
          <strong key={i} className="font-semibold">
            {p.slice(2, -2)}
          </strong>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}

export default function ChatMessage({ item, interactive = false, onOption, onRetry }: Props) {
  if (item.role === "user") {
    return (
      <div className="flex animate-rise justify-end">
        <div className="max-w-[min(560px,85%)] break-words rounded-sm border-2 border-ink bg-ink px-4 py-2.5 text-[15px] leading-relaxed text-paper shadow-tag-sm">
          {item.text}
        </div>
      </div>
    );
  }

  if (item.role === "error") {
    return (
      <div className="flex animate-rise gap-3">
        <div className="hidden h-9 w-9 shrink-0 items-center justify-center border-2 border-sale bg-sale-soft text-sale sm:flex">
          <AlertTriangle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1 break-words border-2 border-sale bg-sale-soft/70 px-4 py-3 text-[14px]">
          <p className="font-semibold text-sale">요청을 처리하지 못했습니다</p>
          <p className="mt-1 text-ink/80">{item.text}</p>
          {item.retryText && onRetry && (
            <button className="btn-primary mt-3 min-h-[44px] text-[13px]" onClick={() => onRetry(item.retryText!)}>
              다시 시도
            </button>
          )}
        </div>
      </div>
    );
  }

  if (item.role === "pending") {
    const lastBranch = [...item.logs].reverse().find((l) => l.kind === "branch" || l.kind === "agent_start");
    return (
      <div className="flex animate-rise gap-3">
        <Avatar />
        <div className="min-w-0 flex-1 space-y-3">
          <div className="inline-flex max-w-full items-center gap-2 border-2 border-ink bg-[#FFFDF8] px-3 py-2 text-[13.5px] shadow-tag-sm">
            <span className="flex gap-1">
              {[0, 1, 2].map((d) => (
                <span
                  key={d}
                  className="h-1.5 w-1.5 animate-bounce rounded-full bg-ink"
                  style={{ animationDelay: `${d * 120}ms` }}
                />
              ))}
            </span>
            <span className="font-medium">
              {lastBranch ? `${lastBranch.agent} 작업 중…` : "에이전트가 요청을 분석하는 중…"}
            </span>
          </div>
          <AgentLogsTimeline logs={item.logs} live title="LIVE EXECUTION" />
        </div>
      </div>
    );
  }

  const res = item.response;
  const isQuestion = res.status === "needs_clarification";

  return (
    <div className="flex animate-rise gap-3">
      <Avatar />
      <div className="min-w-0 flex-1 space-y-4">
        <div
          className={`max-w-3xl break-words border-2 px-4 py-3 text-[15px] leading-relaxed ${
            isQuestion ? "border-ink bg-tag/40 shadow-tag-sm" : "border-ink/15 bg-[#FFFDF8]"
          }`}
        >
          {isQuestion && (
            <p className="mb-1 flex items-center gap-1.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.2em] text-ink-soft">
              <HelpCircle className="h-3.5 w-3.5" /> 확인 질문 · Human-in-the-loop
            </p>
          )}
          <Markdownish text={res.reply} />
          {isQuestion && res.clarification_options.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {res.clarification_options.map((opt) => (
                <button
                  key={opt}
                  disabled={!interactive}
                  onClick={() => onOption?.(opt)}
                  className="btn-primary min-h-[44px] gap-1 bg-paper px-4 text-[14px] hover:bg-tag"
                >
                  <CornerDownRight className="h-3 w-3" /> {opt}
                </button>
              ))}
            </div>
          )}
        </div>

        {!isQuestion && <ComparisonReport data={res} />}

        {res.agent_logs.length > 0 && (
          <div className="space-y-1">
            <AgentLogsTimeline logs={res.agent_logs} />
            <p className="px-1 font-mono text-[10.5px] text-ink-faint">
              {res.elapsed_seconds.toFixed(1)}s · {res.total_tokens.toLocaleString()} tokens · session{" "}
              {res.session_id.slice(0, 8)}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
