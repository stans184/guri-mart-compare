"""로그·에러 메시지에서 인증키가 새지 않도록 하는 공통 유틸.

공공 API(참가격·KAMIS·지자체)는 인증키를 URL 쿼리(serviceKey, p_cert_key …)나
URL 경로(서울 열린데이터광장)에 담는다. httpx 예외 메시지와 디버그 로그는 요청 URL을
그대로 포함하므로, 외부 호출 오류는 반드시 `describe_http_error()`로 바꿔서 기록한다.
"""

from __future__ import annotations

import logging
import os
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

REDACTED = "***"

# 값이 인증 정보로 취급되는 쿼리 파라미터 이름 (소문자 비교)
SENSITIVE_PARAMS = {
    "servicekey", "service_key", "p_cert_key", "p_cert_id", "key", "apikey", "api_key",
    "access_key", "accesskey", "secret", "secret_key", "token", "access_token", "signature",
    "cert_key", "authkey", "auth_key", "crtfc_key",
}
SENSITIVE_HEADERS = {"authorization", "x-api-key", "x-goog-api-key", "cookie", "set-cookie"}

# 서버가 읽는 비밀 환경 변수. 값이 설정돼 있으면 어떤 문자열에서든 지운다.
SECRET_ENV_VARS = (
    "OPENAI_API_KEY", "GEMINI_API_KEY", "CHAMPRICE_API_KEY", "KAMIS_API_KEY", "KAMIS_CERT_ID",
    "GG_PRICE_API_KEY", "SEOUL_PRICE_API_KEY", "COUPANG_ACCESS_KEY", "COUPANG_SECRET_KEY",
    "COUPANG_MCP_TOKEN",
)

# 흔한 키 형태 (환경 변수에 없더라도 로그에 찍히면 지운다)
_KEY_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"(?i)(signature=)[0-9a-f]{32,}"),
    re.compile(r"(?i)(access-key=)[0-9a-z\-]{8,}"),
]


def redact_url(url: str) -> str:
    """민감 쿼리 값을 ***로 바꾸고, 경로에 박힌 키(서울시 API)도 지운다."""
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return redact_text(str(url))
    query = urlencode(
        [(k, REDACTED if k.lower() in SENSITIVE_PARAMS else v)
         for k, v in parse_qsl(parts.query, keep_blank_values=True)],
        safe="*",
    )
    redacted = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
    return redact_text(redacted)


def redact_headers(headers: dict[str, str] | httpx.Headers) -> dict[str, str]:
    return {k: (REDACTED if k.lower() in SENSITIVE_HEADERS else v) for k, v in dict(headers).items()}


def redact_text(text: str) -> str:
    """설정된 비밀 값과 알려진 키 형태를 문자열에서 지운다."""
    out = str(text)
    for name in SECRET_ENV_VARS:
        value = os.getenv(name)
        if value and len(value) >= 6:
            out = out.replace(value, REDACTED)
    for pat in _KEY_PATTERNS:
        out = pat.sub(lambda m: (m.group(1) if m.groups() else "") + REDACTED, out)
    return out


def describe_http_error(exc: Exception, source: str) -> str:
    """외부 HTTP 호출 실패를 URL·헤더·키 없이 설명한다 (로그와 에이전트 응답용)."""
    if isinstance(exc, httpx.TimeoutException):
        return f"{source} 응답 시간 초과"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{source} HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.HTTPError):
        return f"{source} 연결 실패 ({type(exc).__name__})"
    return f"{source} 처리 실패 ({type(exc).__name__})"


class RedactingFilter(logging.Filter):
    """모든 로그 레코드의 메시지에서 비밀 값을 지운다."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - 포맷 실패는 원본 유지
            return True
        clean = redact_text(msg)
        clean = re.sub(r"https?://\S+", lambda m: redact_url(m.group(0)), clean)
        if clean != msg:
            record.msg, record.args = clean, None
        if record.exc_info and not record.exc_text:
            # 트레이스백 안의 URL·키도 지운다
            record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
            record.exc_text = re.sub(r"https?://\S+", lambda m: redact_url(m.group(0)), record.exc_text)
        return True


def install_log_redaction() -> None:
    """httpx/httpcore의 요청 URL 로그를 끄고, 루트·uvicorn 로거에 마스킹 필터를 단다."""
    for name in ("httpx", "httpcore", "openai", "google_genai", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
    flt = RedactingFilter()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "smart_mart", "openai.agents"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in lg.filters):
            lg.addFilter(flt)
        for h in lg.handlers:
            if not any(isinstance(f, RedactingFilter) for f in h.filters):
                h.addFilter(flt)
