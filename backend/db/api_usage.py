"""외부 API 호출 한도(Rate Limiter)와 응답 캐시. 모두 SQLite에 기록해 서버를 재시작해도 유지된다."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from db.database import ensure_schema, get_connection, to_ts, utc_now


def calls_in_window(provider: str, window_seconds: int = 3600) -> int:
    since = to_ts(utc_now() - timedelta(seconds=window_seconds))
    with get_connection() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT COUNT(*) FROM api_call_log WHERE provider = ? AND called_at > ?", (provider, since)
        ).fetchone()
    return int(row[0])


def try_acquire(provider: str, max_calls: int, window_seconds: int = 3600) -> tuple[bool, int]:
    """최근 window_seconds 동안 호출이 max_calls 미만이면 1회를 기록하고 (True, 남은 횟수)를 돌려준다.

    BEGIN IMMEDIATE로 쓰기 잠금을 먼저 잡아, 동시에 들어온 요청이 함께 한도를 넘지 못하게 한다.
    """
    now = utc_now()
    since = to_ts(now - timedelta(seconds=window_seconds))
    with get_connection() as conn:
        ensure_schema(conn)
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        used = int(conn.execute(
            "SELECT COUNT(*) FROM api_call_log WHERE provider = ? AND called_at > ?", (provider, since)
        ).fetchone()[0])
        if used >= max_calls:
            conn.rollback()
            return False, 0
        conn.execute("INSERT INTO api_call_log (provider, called_at) VALUES (?, ?)", (provider, to_ts(now)))
        # 하루 지난 기록은 정리
        conn.execute("DELETE FROM api_call_log WHERE called_at < ?", (to_ts(now - timedelta(days=1)),))
    return True, max_calls - used - 1


def cache_get(provider: str, key: str, max_age_hours: float) -> dict[str, Any] | None:
    since = to_ts(utc_now() - timedelta(hours=max_age_hours))
    with get_connection() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT payload, fetched_at FROM api_cache WHERE provider = ? AND cache_key = ? AND fetched_at > ?",
            (provider, key, since),
        ).fetchone()
    if row is None:
        return None
    try:
        return {"payload": json.loads(row["payload"]), "fetched_at": row["fetched_at"]}
    except json.JSONDecodeError:
        return None


def cache_put(provider: str, key: str, payload: Any) -> None:
    with get_connection() as conn:
        ensure_schema(conn)
        conn.execute(
            """
            INSERT INTO api_cache (provider, cache_key, payload, fetched_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(provider, cache_key) DO UPDATE SET payload = excluded.payload, fetched_at = excluded.fetched_at
            """,
            (provider, key, json.dumps(payload, ensure_ascii=False), to_ts(utc_now())),
        )
