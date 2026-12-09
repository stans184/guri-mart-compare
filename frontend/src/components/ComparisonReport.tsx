import { useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  BadgePercent,
  ExternalLink,
  FlaskConical,
  Landmark,
  Link2,
  MessageSquareQuote,
  PackageX,
  ThumbsDown,
  ThumbsUp,
  Trophy,
  Wallet,
} from "lucide-react";
import type { Analysis, ChatResponse, Comparison, ReferencePrice, SourceLink } from "../types/api";
import { DATA_ORIGIN_LABEL, hostname, sourceTypeLabel, storeColor, won } from "../lib/format";
import { EXTERNAL_LINK_PROPS, safeHttpUrl } from "../lib/safeUrl";

/* ------------------------------------------------------------------ */
/* Top Pick: 노란 가격표                                                */
/* ------------------------------------------------------------------ */
function TopPickCard({ data }: { data: ChatResponse }) {
  const rec = data.recommendation!;
  const color = storeColor(rec.best_store);
  return (
    <div className="relative animate-rise">
      <div
        className="relative border-2 border-ink bg-tag shadow-tag sm:-rotate-[0.6deg]"
        style={{ clipPath: "polygon(0 0, calc(100% - 22px) 0, 100% 50%, calc(100% - 22px) 100%, 0 100%)" }}
      >
        <div className="flex flex-col gap-4 py-4 pl-4 pr-10 sm:flex-row sm:items-stretch sm:py-5 sm:pl-6 sm:pr-14">
          <div className="min-w-0 flex-1">
            <div className="mb-2 flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center gap-1 bg-ink px-2 py-0.5 font-mono text-[11px] font-semibold tracking-[0.18em] text-tag">
                <Trophy className="h-3 w-3" /> TOP PICK
              </span>
              <span className="rounded-full border-2 border-ink bg-paper px-2.5 py-0.5 text-[12px] font-bold" style={{ color }}>
                {rec.best_store}
              </span>
              {data.category && (
                <span className="min-w-0 truncate font-mono text-[11px] text-ink/70">
                  #{data.category}
                  {data.user_conditions && data.user_conditions !== "없음" ? ` · ${data.user_conditions}` : ""}
                </span>
              )}
            </div>
            <h3 className="break-words font-display text-[22px] leading-tight tracking-tight text-ink sm:text-[26px]">
              {rec.product_name}
            </h3>
            <p className="mt-2.5 text-[13.5px] leading-relaxed text-ink/85">{rec.reason}</p>
          </div>
          <div className="flex shrink-0 flex-col items-start justify-center border-t-2 border-dashed border-ink/40 pt-3 sm:items-end sm:border-l-2 sm:border-t-0 sm:pl-6 sm:pt-0">
            {rec.unit_price_text && (
              <span className="mb-1 inline-block bg-sale px-2 py-0.5 font-mono text-[12px] font-semibold text-white">
                {rec.unit_price_text}
              </span>
            )}
            <span className="font-mono text-[11px] uppercase tracking-widest text-ink/60">배송비 포함 실구매가</span>
            <span className="font-mono text-[32px] font-semibold leading-none tabular-nums tracking-tight">
              {rec.total_price !== null ? rec.total_price.toLocaleString("ko-KR") : "—"}
              <span className="ml-0.5 text-[16px]">원</span>
            </span>
          </div>
        </div>
        <span className="absolute right-[10px] top-1/2 h-3 w-3 -translate-y-1/2 rounded-full border-2 border-ink bg-paper" />
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 구매처별 비교 카드 (모바일에서도 가로가 깨지지 않도록 표 대신 카드)       */
/* ------------------------------------------------------------------ */
function OriginBadge({ origin }: { origin: Comparison["data_origin"] }) {
  if (!origin || !DATA_ORIGIN_LABEL[origin]) return null;
  const meta = DATA_ORIGIN_LABEL[origin];
  const cls =
    meta.tone === "fresh"
      ? "border-fresh/40 bg-fresh-soft text-fresh"
      : meta.tone === "stale"
        ? "border-sale/40 bg-sale-soft text-sale"
        : "border-ink/20 bg-paper-deep text-ink-soft";
  return <span className={`chip ${cls}`}>{meta.text}</span>;
}

export function SourceTypeBadge({ type }: { type: string | null | undefined }) {
  const label = sourceTypeLabel(type);
  if (!label) return null;
  return <span className="chip border-ink/30 bg-[#FFFDF8] font-mono text-ink">출처 · {label}</span>;
}

function StoreCard({ row, index }: { row: Comparison; index: number }) {
  const color = storeColor(row.store);
  const href = safeHttpUrl(row.source_url);
  if (!row.available) {
    return (
      <article
        className="flex animate-rise items-center gap-3 border-2 border-dashed border-ink/25 bg-paper/60 px-4 py-3"
        style={{ animationDelay: `${60 + index * 60}ms` }}
      >
        <PackageX className="h-6 w-6 shrink-0 text-ink/25" strokeWidth={1.6} />
        <div className="min-w-0">
          <span className="flex items-center gap-1.5 text-[14px] font-bold" style={{ color }}>
            <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
            {row.store}
          </span>
          <p className="break-words text-[12.5px] leading-snug text-ink-faint">{row.availability}</p>
        </div>
      </article>
    );
  }
  return (
    <article
      className={`relative flex min-w-0 animate-rise flex-col border-2 border-ink bg-[#FFFDF8] ${
        row.is_top_pick ? "shadow-tag" : "shadow-tag-sm"
      }`}
      style={{ animationDelay: `${60 + index * 60}ms` }}
    >
      <header className="flex flex-wrap items-center gap-1.5 border-b-2 border-ink px-3 py-2" style={{ backgroundColor: `${color}14` }}>
        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
        <span className="text-[14px] font-bold" style={{ color }}>
          {row.store}
        </span>
        <span className="ml-auto flex flex-wrap justify-end gap-1">
          {row.is_lowest_unit_price && (
            <span className="inline-flex items-center gap-1 bg-sale px-1.5 py-px font-mono text-[10.5px] font-semibold text-white">
              <BadgePercent className="h-3 w-3" /> 최저 단가
            </span>
          )}
          {row.is_top_pick && (
            <span className="inline-flex items-center gap-1 bg-tag px-1.5 py-px font-mono text-[10.5px] font-semibold">
              <Trophy className="h-3 w-3" /> 추천
            </span>
          )}
        </span>
      </header>

      <div className="flex flex-1 flex-col gap-2.5 p-3">
        <p className="break-words text-[14px] font-semibold leading-snug">{row.product_name}</p>

        <div className="flex flex-wrap items-end justify-between gap-x-3 gap-y-1.5">
          <div>
            <span className="block font-mono text-[10.5px] uppercase tracking-wider text-ink-faint">실구매가</span>
            <span className="font-mono text-[24px] font-semibold leading-none tabular-nums">
              {(row.total_price ?? row.price)?.toLocaleString("ko-KR") ?? "—"}
              <span className="ml-0.5 text-[12px]">원</span>
            </span>
            <span className="mt-1 block font-mono text-[11px] text-ink-soft">
              판매가 {won(row.price)} + 배송비 {row.shipping_fee ? won(row.shipping_fee) : "무료/미확인"}
            </span>
          </div>
          {row.unit_price_text && (
            <span className="bg-ink px-2 py-1 font-mono text-[12px] font-semibold text-tag">{row.unit_price_text}</span>
          )}
        </div>

        <div className="flex flex-wrap gap-1">
          <OriginBadge origin={row.data_origin} />
          <SourceTypeBadge type={row.source_type} />
        </div>

        <div className="dashed-rule text-ink/25" />
        <dl className="space-y-1.5 text-[12.5px] leading-snug">
          <div className="flex gap-1.5">
            <dt className="shrink-0 text-ink-faint">제조사</dt>
            <dd className="min-w-0 break-words font-medium">{row.maker || "확인 불가"}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt className="shrink-0 pt-px text-fresh">
              <ThumbsUp className="h-3.5 w-3.5" aria-label="리뷰 장점" />
            </dt>
            <dd className="min-w-0 break-words">{row.pros || "—"}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt className="shrink-0 pt-px text-sale">
              <ThumbsDown className="h-3.5 w-3.5" aria-label="리뷰 단점" />
            </dt>
            <dd className="min-w-0 break-words">{row.cons || "—"}</dd>
          </div>
        </dl>

        {href && (
          <a
            href={href}
            {...EXTERNAL_LINK_PROPS}
            className="btn mt-auto min-h-[44px] w-full min-w-0 border-ink bg-paper text-[13px] hover:bg-tag"
          >
            원문 보기 <span className="min-w-0 truncate font-mono text-[11px] text-ink-soft">{hostname(href)}</span>
            <ExternalLink className="h-3.5 w-3.5 shrink-0" />
          </a>
        )}
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* 관점별 분석 탭                                                        */
/* ------------------------------------------------------------------ */
const ANALYSIS_TABS: { key: keyof Analysis; label: string; icon: typeof Wallet }[] = [
  { key: "price", label: "가격", icon: Wallet },
  { key: "spec", label: "스펙·제조사", icon: FlaskConical },
  { key: "review", label: "리뷰", icon: MessageSquareQuote },
];

/** 마크다운 링크도 http(s)만 렌더링하고, 나머지는 일반 텍스트로 둔다. 원시 HTML은 skipHtml로 버린다. */
const MARKDOWN_COMPONENTS: Components = {
  a: ({ href, children }) => {
    const safe = safeHttpUrl(href);
    return safe ? (
      <a href={safe} {...EXTERNAL_LINK_PROPS}>
        {children}
      </a>
    ) : (
      <span>{children}</span>
    );
  },
  img: () => null,
};

function AnalysisTabs({ analysis }: { analysis: Analysis }) {
  const [tab, setTab] = useState<keyof Analysis>("price");
  return (
    <div className="border-2 border-ink bg-[#FFFDF8]">
      <div role="tablist" className="flex border-b-2 border-ink">
        {ANALYSIS_TABS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`flex min-h-[44px] flex-1 items-center justify-center gap-1.5 px-2 text-[13px] font-semibold transition-colors ${
              tab === key ? "bg-ink text-tag" : "hover:bg-paper-deep"
            }`}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" /> {label}
          </button>
        ))}
      </div>
      <div className="md px-4 py-3">
        <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={MARKDOWN_COMPONENTS}>
          {analysis[tab] || "분석 내용이 없습니다."}
        </ReactMarkdown>
      </div>
    </div>
  );
}

function ReferencePrices({ items }: { items: ReferencePrice[] }) {
  if (!items.length) return null;
  return (
    <ul className="divide-y divide-dashed divide-ink/20 border-2 border-ink/20 bg-[#FFFDF8]">
      {items.map((r, i) => (
        <li key={`${r.source}-${r.label}-${i}`} className="flex items-baseline gap-3 px-3 py-2 text-[12.5px]">
          <span className="shrink-0 font-mono text-[10.5px] text-ink-faint">{r.source}</span>
          <span className="min-w-0 flex-1 break-words">
            {r.label}
            {r.note && <span className="ml-1 text-ink-faint">({r.note})</span>}
          </span>
          <span className="shrink-0 font-mono font-semibold tabular-nums">
            {won(r.price)}
            {r.unit && <span className="ml-0.5 text-[10.5px] font-normal text-ink-soft">/{r.unit}</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function SourceChips({ sources }: { sources: SourceLink[] }) {
  const safe = sources
    .map((s) => ({ ...s, href: safeHttpUrl(s.url) }))
    .filter((s): s is SourceLink & { href: string } => s.href !== null);
  if (!safe.length) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {safe.map((s) => (
        <a
          key={s.href}
          href={s.href}
          {...EXTERNAL_LINK_PROPS}
          title={s.href}
          className="group inline-flex min-h-[44px] max-w-full items-center gap-1.5 rounded-full border border-ink/25 bg-[#FFFDF8] px-3 py-1 text-[12px] transition-colors hover:border-ink hover:bg-tag"
        >
          <Link2 className="h-3 w-3 shrink-0 text-ink-faint group-hover:text-ink" />
          <span className="min-w-0 max-w-[200px] truncate">{s.title}</span>
          <span className="shrink-0 font-mono text-[10px] text-ink-faint">{hostname(s.href)}</span>
        </a>
      ))}
    </div>
  );
}

export function SectionLabel({ children }: { children: React.ReactNode }) {
  return (
    <h4 className="mb-2 flex items-center gap-2 font-mono text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-soft">
      {children}
      <span className="dashed-rule flex-1 text-ink/25" />
    </h4>
  );
}

/* ------------------------------------------------------------------ */
export default function ComparisonReport({ data }: { data: ChatResponse }) {
  if (!data.recommendation) return null;
  const carried = data.comparisons.filter((r) => r.available);
  const missing = data.comparisons.filter((r) => !r.available);
  const hasCoupangApi = carried.some((r) => r.source_type === "coupang_api");

  return (
    <div className="space-y-6">
      <TopPickCard data={data} />

      <section>
        <SectionLabel>구매처별 비교</SectionLabel>
        <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-4">
          {carried.map((row, i) => (
            <StoreCard key={`${row.store}-${row.product_name}-${i}`} row={row} index={i} />
          ))}
        </div>
        {missing.length > 0 && (
          <div className="mt-3 grid gap-2 md:grid-cols-2">
            {missing.map((row, i) => (
              <StoreCard key={`${row.store}-missing`} row={row} index={carried.length + i} />
            ))}
          </div>
        )}
        {hasCoupangApi && (
          <p className="mt-2 text-[11px] text-ink-faint">
            쿠팡 링크는 쿠팡 파트너스 API 결과이며, 파트너스 활동의 일환으로 일정액의 수수료를 제공받을 수 있습니다.
          </p>
        )}
      </section>

      {data.reference_prices.length > 0 && (
        <section>
          <SectionLabel>
            <Landmark className="h-3.5 w-3.5" /> 공공 시세 참고
          </SectionLabel>
          <ReferencePrices items={data.reference_prices} />
        </section>
      )}

      {data.analysis && (
        <section>
          <SectionLabel>관점별 분석</SectionLabel>
          <AnalysisTabs analysis={data.analysis} />
        </section>
      )}

      {data.caveats.length > 0 && (
        <section className="flex gap-2 border-l-4 border-sale bg-sale-soft/60 px-3 py-2 text-[12.5px]">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-sale" />
          <ul className="min-w-0 space-y-0.5 break-words">
            {data.caveats.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </section>
      )}

      {data.sources.length > 0 && (
        <section>
          <SectionLabel>참고 출처 {data.sources.length}</SectionLabel>
          <SourceChips sources={data.sources} />
        </section>
      )}
    </div>
  );
}
