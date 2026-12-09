"""SQLite 연결, 스키마 생성, 시연용 시드 데이터."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

# backend/db/database.py → 프로젝트 루트는 세 단계 위
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "prices.db"

# 시각은 모두 UTC 'YYYY-MM-DD HH:MM:SS' 문자열로 저장한다 (SQLite CURRENT_TIMESTAMP와 같은 형식).
TS_FORMAT = "%Y-%m-%d %H:%M:%S"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    store TEXT NOT NULL,
    product_name TEXT NOT NULL,
    price INTEGER NOT NULL,
    shipping_fee INTEGER DEFAULT 0,
    quantity REAL NOT NULL,
    unit TEXT NOT NULL,
    unit_price REAL,
    maker TEXT,
    source_url TEXT,
    source_type TEXT DEFAULT 'web_search',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(category, store, product_name)
);

-- 외부 API 호출 시각 기록 (쿠팡 파트너스 등 호출 한도가 있는 API의 Rate Limiter)
CREATE TABLE IF NOT EXISTS api_call_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    called_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_call_log ON api_call_log(provider, called_at);

-- 외부 API 응답 캐시 (같은 검색어로 한도를 소모하지 않도록)
CREATE TABLE IF NOT EXISTS api_cache (
    provider TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (provider, cache_key)
);
"""

# 데이터 출처 종류 (products.source_type)
SOURCE_TYPES = (
    "web_search", "coupang_api", "coupang_mcp", "daiso_mcp", "champrice", "kamis", "local_price", "sample",
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """테이블을 만들고, 예전 DB에 없는 컬럼을 추가한다 (기존 데이터 유지)."""
    conn.executescript(SCHEMA_SQL)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "source_type" not in cols:
        conn.execute("ALTER TABLE products ADD COLUMN source_type TEXT DEFAULT 'web_search'")
        conn.execute("UPDATE products SET source_type = 'sample' WHERE product_name LIKE '[샘플]%'")


def get_db_path() -> Path:
    """PRICES_DB_PATH 환경 변수가 있으면 그 경로(테스트용), 없으면 data/prices.db."""
    override = os.getenv("PRICES_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(TS_FORMAT)


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value[:19], TS_FORMAT).replace(tzinfo=timezone.utc)


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    path = get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(seed: bool = False) -> None:
    """테이블을 만들고, seed=True면 샘플 레코드를 넣는다 (기존 레코드는 덮어쓰지 않음)."""
    with get_connection() as conn:
        ensure_schema(conn)
    if seed:
        seed_demo_data()


# ---------------------------------------------------------------------------
# 시드 데이터
# ---------------------------------------------------------------------------
# 시연 안정성을 위한 '샘플' 가격이다. 실제 가격이 아니므로 source_url은 각 구매처의
# 검색 결과 페이지로 둔다. hours_ago가 24 이상인 레코드는 일부러 만료 상태로 넣어
# 자동 최신화 분기를 시연할 수 있게 한다.
# (category, store, product_name, price, shipping_fee, quantity, unit, maker, hours_ago)
_SEED_ROWS: list[tuple] = [
    # 키친타월: 모두 최신 상태 → DB 캐시만으로 답하는 경로 시연
    ("키친타월", "쿠팡", "[샘플] 키친타월 150매 x 12롤", 15900, 0, 1800, "매", None, 2),
    ("키친타월", "다이소", "[샘플] 키친타월 120매 x 4롤", 3000, 0, 480, "매", None, 3),
    ("키친타월", "이마트", "[샘플] 노브랜드 키친타월 150매 x 6롤", 5980, 0, 900, "매", None, 5),
    ("키친타월", "롯데마트", "[샘플] 키친타월 140매 x 8롤", 8900, 3000, 1120, "매", None, 6),
    # 주방세제: 전부 만료 → 자동 최신화 경로 시연
    ("주방세제", "쿠팡", "[샘플] 주방세제 1L x 3개", 11900, 0, 3000, "ml", None, 50),
    ("주방세제", "다이소", "[샘플] 주방세제 500ml", 2000, 0, 500, "ml", None, 60),
    ("주방세제", "이마트", "[샘플] 노브랜드 주방세제 1.2L", 3480, 0, 1200, "ml", None, 72),
    ("주방세제", "롯데마트", "[샘플] 주방세제 리필 1.2L x 2개", 8900, 3000, 2400, "ml", None, 49),
    # 물티슈: 일부만 만료 → 부분 갱신 경로 시연
    ("물티슈", "쿠팡", "[샘플] 캡형 물티슈 100매 x 10팩", 12900, 0, 1000, "매", None, 4),
    ("물티슈", "다이소", "[샘플] 캡형 물티슈 70매 x 3팩", 3000, 0, 210, "매", None, 30),
    ("물티슈", "이마트", "[샘플] 노브랜드 물티슈 100매 x 6팩", 6980, 0, 600, "매", None, 8),
]

_STORE_SEARCH_URLS = {
    "쿠팡": "https://www.coupang.com/np/search?q={q}",
    "다이소": "https://www.daisomall.co.kr",
    "이마트": "https://www.ssg.com/search.ssg?query={q}",
    "롯데마트": "https://www.lotteon.com/search/search/search.ecn?render=search&platform=pc&q={q}",
}

def seed_demo_data() -> int:
    """샘플 레코드를 INSERT OR IGNORE로 넣고, 실제로 들어간 행 수를 반환한다."""
    from tools.calc_tools import compute_unit_price

    now = utc_now()
    inserted = 0
    with get_connection() as conn:
        ensure_schema(conn)
        for category, store, name, price, ship, qty, unit, maker, hours_ago in _SEED_ROWS:
            unit_price = compute_unit_price(price, ship, qty, unit)["unit_price"]
            url = _STORE_SEARCH_URLS[store].format(q=category)
            ts = to_ts(now - timedelta(hours=hours_ago))
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO products
                    (category, store, product_name, price, shipping_fee, quantity, unit,
                     unit_price, maker, source_url, source_type, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'sample', ?)
                """,
                (category, store, name, price, ship, qty, unit, unit_price, maker, url, ts),
            )
            inserted += cur.rowcount
    return inserted


def fetch_all_products() -> list[dict]:
    """UI 미리보기용 전체 테이블."""
    with get_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM products ORDER BY category, unit_price IS NULL, unit_price"
        ).fetchall()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    init_db(seed=True)
    print(f"DB ready: {get_db_path()} ({len(fetch_all_products())} rows)")
