import { useMemo, useState } from "react";
import { Clock, Database, ExternalLink, FlaskConical, Loader2, RefreshCw } from "lucide-react";
import type { AgentLog, PricesResponse, ProductRecord, RefreshResponse } from "../types/api";
import { hostname, kstTime, relativeTime, storeColor, unitPriceLabel, won } from "../lib/format";
import { EXTERNAL_LINK_PROPS, safeHttpUrl } from "../lib/safeUrl";
import AgentLogsTimeline from "./AgentLogsTimeline";
import { SectionLabel, SourceTypeBadge } from "./ComparisonReport";

type Sort = "unit" | "recent" | "store";

interface Props {
  prices: PricesResponse | null;
  backendError: string | null;
  selected: string | null;
  onSelect: (c: string) => void;
  refreshing: "one" | "all" | null;
  refreshLogs: AgentLog[];
  lastRefresh: RefreshResponse | null;
  onRefresh: (category: string | null) => void;
  onSeed: () => void;
  canRun: boolean;
}

function RecordCard({ r }: { r: ProductRecord }) {
  const color = storeColor(r.store);
  const href = safeHttpUrl(r.source_url);
  return (
    <li className="flex min-w-0 flex-col gap-2 border-2 border-ink bg-[#FFFDF8] p-3 shadow-tag-sm">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
        <span className="text-[13px] font-bold" style={{ color }}>
          {r.store}
        </span>
        <span className="ml-auto flex flex-wrap justify-end gap-1">
          <SourceTypeBadge type={r.source_type} />
          <span
            className={`chip ${r.is_stale ? "border-sale/40 bg-sale-soft text-sale" : "border-fresh/40 bg-fresh-soft text-fresh"}`}
          >
            {r.is_stale ? "만료" : "최신"}
          </span>
        </span>
      </div>
      <p className="break-words text-[14px] font-semibold leading-snug">{r.product_name}</p>
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div className="font-mono">
          <span className="text-[20px] font-semibold tabular-nums">{won(r.price + (r.shipping_fee ?? 0))}</span>
          <span className="block text-[11px] text-ink-soft">
            판매가 {won(r.price)} · 배송비 {r.shipping_fee ? won(r.shipping_fee) : "무료/미확인"}
          </span>
        </div>
        <span className="bg-ink px-2 py-1 font-mono text-[12px] font-semibold text-tag">{unitPriceLabel(r.unit_price, r.unit)}</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-ink-soft">
        <span className="inline-flex items-center gap-1">
          <Clock className="h-3 w-3" /> {relativeTime(r.updated_at)} ({kstTime(r.updated_at)})
        </span>
        {r.maker && (
          <span className="inline-flex min-w-0 items-center gap-1">
            <FlaskConical className="h-3 w-3 shrink-0" /> <span className="truncate">{r.maker}</span>
          </span>
        )}
      </div>
      {href && (
        <a
          href={href}
          {...EXTERNAL_LINK_PROPS}
          className="btn min-h-[44px] w-full min-w-0 border-ink/40 bg-paper text-[13px] hover:border-ink hover:bg-tag"
        >
          원문 보기 <span className="min-w-0 truncate font-mono text-[11px] text-ink-soft">{hostname(href)}</span>
          <ExternalLink className="h-3.5 w-3.5 shrink-0" />
        </a>
      )}
    </li>
  );
}

export default function PriceDbView({
  prices,
  backendError,
  selected,
  onSelect,
  refreshing,
  refreshLogs,
  lastRefresh,
  onRefresh,
  onSeed,
  canRun,
}: Props) {
  const [sort, setSort] = useState<Sort>("unit");
  const categories = prices?.categories ?? [];
  const current = selected ?? categories[0]?.category ?? null;

  const rows = useMemo(() => {
    const list = (prices?.products ?? []).filter((p) => p.category === current);
    const sorted = [...list];
    if (sort === "unit") sorted.sort((a, b) => (a.unit_price ?? Infinity) - (b.unit_price ?? Infinity));
    if (sort === "recent") sorted.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    if (sort === "store") sorted.sort((a, b) => a.store.localeCompare(b.store, "ko"));
    return sorted;
  }, [prices, current, sort]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-[10.5px] tracking-[0.25em] text-ink-soft">SQLITE PRICE CACHE · 24H</p>
          <h2 className="font-display text-[26px] leading-tight">가격 DB 리스트</h2>
        </div>
        <span className="font-mono text-[11px] text-ink-faint">
          {prices ? `${prices.products.length} rows · 최근 ${relativeTime(prices.last_updated)}` : ""}
        </span>
      </div>

      {backendError && (
        <p className="border-2 border-sale bg-sale-soft px-3 py-2 text-[13px] text-sale">{backendError}</p>
      )}

      {categories.length === 0 && !backendError ? (
        <div className="border-2 border-dashed border-ink/30 px-4 py-8 text-center">
          <Database className="mx-auto h-8 w-8 text-ink/30" />
          <p className="mt-2 text-[14px]">아직 저장된 가격이 없습니다.</p>
          <p className="text-[12.5px] text-ink-soft">장보기 분석을 하거나, 시연용 샘플 데이터를 넣어 보세요.</p>
          <button onClick={onSeed} className="btn-primary mt-4 min-h-[44px]">
            샘플 데이터 넣기
          </button>
        </div>
      ) : (
        <>
          {/* 품목 칩: 가로 스크롤 (페이지 전체가 아니라 이 줄만 스크롤) */}
          <div className="-mx-3 overflow-x-auto px-3 pb-1 sm:mx-0 sm:px-0">
            <div className="flex w-max gap-2">
              {categories.map((c) => (
                <button
                  key={c.category}
                  onClick={() => onSelect(c.category)}
                  aria-pressed={current === c.category}
                  className={`flex min-h-[44px] items-center gap-2 border-2 border-ink px-3 text-[14px] font-semibold ${
                    current === c.category ? "bg-tag shadow-tag-sm" : "bg-[#FFFDF8]"
                  }`}
                >
                  {c.category}
                  <span className="font-mono text-[11px] text-ink-soft">{c.product_count}</span>
                  {c.is_stale && <span className="h-2 w-2 rounded-full bg-sale" aria-label="갱신 필요" />}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
            <button
              onClick={() => current && onRefresh(current)}
              disabled={!canRun || !!refreshing || !current}
              className="btn-primary min-h-[44px]"
            >
              {refreshing === "one" ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
              <span className="truncate">{current ?? "품목"} 최신화</span>
            </button>
            <button
              onClick={() => onRefresh(null)}
              disabled={!canRun || !!refreshing}
              className="btn min-h-[44px] bg-[#FFFDF8] hover:bg-paper-deep"
            >
              {refreshing === "all" ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
              전체 최신화
            </button>
            <label className="col-span-2 flex min-h-[44px] items-center gap-2 border-2 border-ink/20 bg-[#FFFDF8] px-3 text-[13px] sm:ml-auto">
              정렬
              <select
                value={sort}
                onChange={(e) => setSort(e.target.value as Sort)}
                className="min-h-[44px] flex-1 bg-transparent text-base outline-none sm:text-[14px]"
              >
                <option value="unit">단위가격 낮은 순</option>
                <option value="recent">최근 갱신 순</option>
                <option value="store">구매처 순</option>
              </select>
            </label>
          </div>

          {(refreshing || refreshLogs.length > 0) && (
            <AgentLogsTimeline logs={refreshLogs} live={!!refreshing} title="REFRESH RECEIPT" />
          )}
          {!refreshing && lastRefresh && (
            <div className="flex flex-wrap gap-1.5 text-[12px]">
              {lastRefresh.results.map((x) => (
                <span key={x.category} className={`chip ${x.ok ? "border-fresh/50 text-fresh" : "border-sale/50 text-sale"}`}>
                  {x.category}: {x.ok ? `저장 ${x.refreshed_records}건` : "실패"}
                </span>
              ))}
              <span className="font-mono text-[11px] text-ink-faint">{lastRefresh.elapsed_seconds}s</span>
            </div>
          )}

          <section>
            <SectionLabel>
              {current} · {rows.length}건
            </SectionLabel>
            <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {rows.map((r) => (
                <RecordCard key={r.id} r={r} />
              ))}
            </ul>
          </section>

          <button onClick={onSeed} className="min-h-[44px] text-[12.5px] text-ink-soft underline underline-offset-2">
            시연용 샘플 데이터 다시 넣기 (기존 레코드는 유지)
          </button>
        </>
      )}
    </div>
  );
}
