// backend/schemas.py 와 1:1로 대응하는 API 타입

export type LogKind =
  | "agent_start"
  | "agent_end"
  | "tool_call"
  | "tool_result"
  | "web_search"
  | "branch"
  | "info"
  | "error";

export interface AgentLog {
  elapsed: number;
  agent: string;
  kind: LogKind;
  action: string;
  detail: string;
}

export interface SourceLink {
  title: string;
  url: string;
}

export interface Recommendation {
  best_store: string;
  product_name: string;
  reason: string;
  total_price: number | null;
  unit_price_text: string | null;
}

export interface Comparison {
  store: string;
  product_name: string | null;
  price: number | null;
  shipping_fee: number | null;
  total_price: number | null;
  unit_price_text: string | null;
  maker: string | null;
  pros: string;
  cons: string;
  source_url: string | null;
  available: boolean;
  availability: string;
  data_origin: "db_cache" | "web_refreshed" | "stale_cache" | string | null;
  source_type: SourceType | null;
  unit_price: number | null;
  is_lowest_unit_price: boolean;
  is_top_pick: boolean;
}

export type SourceType =
  | "web_search"
  | "coupang_api"
  | "coupang_mcp"
  | "daiso_mcp"
  | "champrice"
  | "kamis"
  | "local_price"
  | "sample"
  | string;

export interface ReferencePrice {
  source: string;
  label: string;
  price: number;
  unit: string;
  note: string;
}

export interface Analysis {
  price: string;
  spec: string;
  review: string;
}

export interface ChatRequest {
  session_id: string;
  message: string;
}

export interface ChatResponse {
  session_id: string;
  status: "needs_clarification" | "completed";
  reply: string;
  clarification_options: string[];
  category: string | null;
  user_conditions: string | null;
  recommendation: Recommendation | null;
  comparisons: Comparison[];
  analysis: Analysis | null;
  caveats: string[];
  agent_logs: AgentLog[];
  sources: SourceLink[];
  reference_prices: ReferencePrice[];
  total_tokens: number;
  elapsed_seconds: number;
}

/** GET /api/chat/{id}/result — 응답 연결이 끊겼을 때 마지막 분석 결과를 다시 받는다 */
export interface ChatResultResponse {
  session_id: string;
  state: "none" | "running" | "completed" | "failed";
  message: string | null;
  result: ChatResponse | null;
  error: string | null;
  error_status: number | null;
}

export interface LiveLogsResponse {
  session_id: string;
  running: boolean;
  total: number;
  events: AgentLog[];
}

export interface ProductRecord {
  id: number;
  category: string;
  store: string;
  product_name: string;
  price: number;
  shipping_fee: number | null;
  quantity: number;
  unit: string;
  unit_price: number | null;
  maker: string | null;
  source_url: string | null;
  source_type: SourceType | null;
  updated_at: string; // UTC "YYYY-MM-DD HH:MM:SS"
  age_hours: number;
  is_stale: boolean;
}

export interface CategorySummary {
  category: string;
  product_count: number;
  stores: string[];
  last_updated: string;
  oldest_updated: string;
  oldest_age_hours: number;
  is_stale: boolean;
}

export interface PricesResponse {
  products: ProductRecord[];
  categories: CategorySummary[];
  last_updated: string | null;
  max_age_hours: number;
}

export interface RefreshCategoryResult {
  category: string;
  ok: boolean;
  data_status: string | null;
  refreshed_records: number;
  unavailable_stores: string[];
  error: string | null;
}

export interface RefreshResponse {
  refreshed_count: number;
  results: RefreshCategoryResult[];
  agent_logs: AgentLog[];
  products: ProductRecord[];
  categories: CategorySummary[];
  elapsed_seconds: number;
}

export interface SeedResponse {
  inserted: number;
  categories: CategorySummary[];
}

export type LlmProvider = "openai" | "gemini";

export interface HealthResponse {
  status: string;
  provider: LlmProvider;
  model: string;
  llm_configured: boolean;
}

/** GET /api/config — 키 값 없이 불리언 상태와 모델명만 */
export interface ConfigResponse {
  llm: { provider: LlmProvider; model: string; configured: boolean };
  sources: Record<string, { configured: boolean; connected: boolean | null }>;
}
