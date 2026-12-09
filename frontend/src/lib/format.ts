export const STORES = ["쿠팡", "다이소", "이마트", "롯데마트"] as const;

export const STORE_COLOR: Record<string, string> = {
  쿠팡: "#D9480F",
  다이소: "#C2255C",
  이마트: "#D99E00",
  롯데마트: "#1C6FD6",
};

export function storeColor(store: string): string {
  return STORE_COLOR[store] ?? "#5A554C";
}

export function won(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${v.toLocaleString("ko-KR")}원`;
}

/** 백엔드 UTC 문자열("YYYY-MM-DD HH:MM:SS") → Date */
export function parseUtc(ts: string): Date {
  return new Date(`${ts.replace(" ", "T")}Z`);
}

export function relativeTime(ts: string | null | undefined): string {
  if (!ts) return "기록 없음";
  const diff = (Date.now() - parseUtc(ts).getTime()) / 1000;
  if (diff < 60) return "방금 전";
  if (diff < 3600) return `${Math.floor(diff / 60)}분 전`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}시간 전`;
  return `${Math.floor(diff / 86400)}일 전`;
}

export function kstTime(ts: string | null | undefined): string {
  if (!ts) return "—";
  return parseUtc(ts).toLocaleString("ko-KR", {
    timeZone: "Asia/Seoul",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** DB unit_price의 기준 단위 (백엔드 calc_tools.STANDARD_BASE_SIZE와 동일) */
export function unitPriceLabel(unitPrice: number | null, unit: string): string {
  if (unitPrice === null) return "—";
  const base = ["ml", "g", "매"].includes(unit) ? 100 : 1;
  return `${base}${unit}당 ${unitPrice.toLocaleString("ko-KR", { maximumFractionDigits: 2 })}원`;
}

export function hostname(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function newSessionId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `s-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export const DATA_ORIGIN_LABEL: Record<string, { text: string; tone: "fresh" | "cache" | "stale" }> = {
  web_refreshed: { text: "방금 웹 갱신", tone: "fresh" },
  db_cache: { text: "DB 캐시", tone: "cache" },
  stale_cache: { text: "만료 캐시", tone: "stale" },
};

/** 가격 데이터가 어디서 왔는지 (products.source_type) */
export const SOURCE_TYPE_LABEL: Record<string, string> = {
  web_search: "웹 검색",
  coupang_api: "쿠팡 API",
  coupang_mcp: "쿠팡 MCP",
  daiso_mcp: "다이소 MCP",
  champrice: "참가격",
  kamis: "KAMIS",
  local_price: "지자체 물가",
  sample: "샘플",
};

export function sourceTypeLabel(t: string | null | undefined): string | null {
  if (!t) return null;
  return SOURCE_TYPE_LABEL[t] ?? t;
}

/** /api/config의 sources 키 → 화면 표기 */
export const DATA_SOURCE_META: { key: string; name: string; desc: string; kind: "llm" | "api" | "mcp" }[] = [
  { key: "web_search", name: "웹 검색", desc: "누락 구매처·온라인 할인가 보완 (Fallback)", kind: "llm" },
  { key: "coupang_partners", name: "쿠팡 파트너스 API", desc: "쿠팡 상품·판매가 (시간당 9회 제한)", kind: "api" },
  { key: "champrice", name: "참가격 (한국소비자원)", desc: "이마트·롯데마트 등 대형마트 생필품 가격", kind: "api" },
  { key: "kamis", name: "KAMIS 농산물유통정보", desc: "채소·과일·축수산물 일별 소매 시세", kind: "api" },
  { key: "local_price", name: "지자체 물가정보", desc: "서울시·경기도 생필품 가격 조사", kind: "api" },
  { key: "daiso_mcp", name: "다이소·올리브영·편의점 MCP", desc: "공개 MCP, 키 불필요", kind: "mcp" },
  { key: "coupang_mcp", name: "쿠팡 MCP (선택)", desc: "COUPANG_MCP_URL 설정 시", kind: "mcp" },
];
