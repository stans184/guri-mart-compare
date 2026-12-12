import type {
  ConfigResponse,
  ChatRequest,
  ChatResponse,
  ChatResultResponse,
  HealthResponse,
  LiveLogsResponse,
  PricesResponse,
  RefreshResponse,
  SeedResponse,
} from "../types/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "백엔드 서버에 연결할 수 없습니다. 네트워크 연결이나 서버 상태를 확인하세요.");
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") message = body.detail;
      else if (Array.isArray(body?.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join(", ");
    } catch {
      /* 본문이 JSON이 아니면 상태 코드만 */
    }
    if (res.status === 502 || res.status === 504) {
      // Vite 프록시가 백엔드에 못 붙은 경우에도 502가 온다
      if (message.startsWith("502") || message.startsWith("504")) {
        message = "백엔드 응답이 없습니다. FastAPI 서버 상태를 확인하세요.";
      }
    }
    throw new ApiError(res.status, message);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<HealthResponse>("/api/health"),

  config: () => request<ConfigResponse>("/api/config"),

  chat: (body: ChatRequest) =>
    request<ChatResponse>("/api/chat", { method: "POST", body: JSON.stringify(body) }),

  chatResult: (sessionId: string) =>
    request<ChatResultResponse>(`/api/chat/${encodeURIComponent(sessionId)}/result`),

  chatLogs: (sessionId: string, since: number) =>
    request<LiveLogsResponse>(`/api/chat/${encodeURIComponent(sessionId)}/logs?since=${since}`),

  resetSession: (sessionId: string) =>
    request<{ reset: boolean }>(`/api/chat/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),

  prices: (category?: string) =>
    request<PricesResponse>(
      category ? `/api/prices?category=${encodeURIComponent(category)}` : "/api/prices",
    ),

  refresh: (category: string | null) =>
    request<RefreshResponse>("/api/prices/refresh", {
      method: "POST",
      body: JSON.stringify({ category }),
    }),

  refreshLogs: (since: number) => request<LiveLogsResponse>(`/api/prices/refresh/logs?since=${since}`),

  seed: () => request<SeedResponse>("/api/prices/seed", { method: "POST" }),
};
