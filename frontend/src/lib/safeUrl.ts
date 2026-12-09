/**
 * 에이전트·DB가 돌려준 링크를 렌더링하기 전에 검증한다.
 * http(s)만 허용하고 javascript:, data:, 상대 경로 등은 모두 버린다.
 */
export function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw || typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!/^https?:\/\//i.test(trimmed)) return null;
  try {
    const url = new URL(trimmed);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    if (url.username || url.password) return null;
    return url.toString();
  } catch {
    return null;
  }
}

/** 외부 링크 공통 속성 (새 탭 + opener/referrer 차단) */
export const EXTERNAL_LINK_PROPS = { target: "_blank", rel: "noopener noreferrer" } as const;
