"""가격 DB 조회/갱신 Tool.

순수 함수(`*_impl`)는 단위 테스트와 UI에서 직접 쓰고,
같은 이름의 `@function_tool` 래퍼는 Price & DB Agent가 호출한다.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlparse

from agents import RunContextWrapper, function_tool

from db.database import SOURCE_TYPES, ensure_schema, get_connection, parse_ts, to_ts, utc_now
from tools.calc_tools import UnitPriceError, check_quantity_consistency, compute_unit_price

SAMPLE_MARKER = "[샘플]"
PLACEHOLDER_MAKERS = {"확인 불가", "확인불가", "정보 없음", "정보없음", "미상", "알 수 없음", "unknown", "n/a", "-"}

TARGET_STORES: tuple[str, ...] = ("쿠팡", "다이소", "이마트", "롯데마트")

# 검색 결과에 섞여 나오는 구매처 표기 → 표준 이름
STORE_ALIASES: dict[str, str] = {
    "쿠팡": "쿠팡",
    "coupang": "쿠팡",
    "로켓배송": "쿠팡",
    "다이소": "다이소",
    "daiso": "다이소",
    "다이소몰": "다이소",
    "이마트": "이마트",
    "emart": "이마트",
    "ssg": "이마트",
    "ssg.com": "이마트",
    "쓱": "이마트",
    "이마트몰": "이마트",
    "노브랜드": "이마트",
    "롯데마트": "롯데마트",
    "lottemart": "롯데마트",
    "롯데온": "롯데마트",
    "lotteon": "롯데마트",
    "롯데마트몰": "롯데마트",
}


# 구매처별로 인정하는 출처 도메인 (다른 쇼핑몰 가격이 섞여 들어오는 것을 막는다)
STORE_DOMAINS: dict[str, tuple[str, ...]] = {
    "쿠팡": ("coupang.com",),
    "다이소": ("daisomall.co.kr", "daiso.co.kr"),
    "이마트": ("ssg.com", "emart.com", "emartmall.com"),
    "롯데마트": ("lotteon.com", "lottemart.com"),
}


# 정형 공공 API 출처로 인정하는 도메인 (참가격·KAMIS·지자체 데이터 포털)
PUBLIC_DATA_DOMAINS: tuple[str, ...] = (
    "price.go.kr", "data.go.kr", "kamis.or.kr", "data.seoul.go.kr", "seoul.go.kr", "gg.go.kr",
)
PUBLIC_SOURCE_TYPES = {"champrice", "kamis", "local_price"}


def _host_in(url: str, domains: tuple[str, ...]) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return bool(host) and any(host == d or host.endswith("." + d) for d in domains)


def source_matches_store(store: str, url: str) -> bool:
    """URL 호스트가 구매처의 허용 도메인(또는 그 하위 도메인)인지 확인한다. 신세계몰은 이마트로 보지 않는다."""
    host = (urlparse(url).hostname or "").lower()
    if not host or host.startswith("shinsegaemall."):
        return False
    return any(host == d or host.endswith("." + d) for d in STORE_DOMAINS.get(store, ()))


def _url_key(url: str) -> tuple[str, str, dict[str, str]]:
    u = urlparse(url.strip())
    host = (u.hostname or "").lower()
    if host.startswith("m."):
        host = "www." + host[2:]
    path = u.path.rstrip("/") or "/"
    params = {k: v for k, v in parse_qsl(u.query) if not k.startswith("utm_")}
    return host, path, params


def url_was_seen(source_url: str, seen_urls: set[str]) -> bool:
    """source_url이 이번 웹 검색 결과 URL과 같은 페이지인지 (호스트·경로가 같고 쿼리가 부분집합) 확인한다."""
    host, path, params = _url_key(source_url)
    for seen in seen_urls:
        s_host, s_path, s_params = _url_key(seen)
        if s_host == host and s_path == path and all(s_params.get(k) == v for k, v in params.items()):
            return True
    return False


def normalize_category(category: str) -> str:
    """'주방 세제' → '주방세제'처럼 공백을 없애 같은 품목으로 묶는다."""
    return "".join(category.split())


def normalize_store(store: str) -> str:
    key = "".join(store.split()).lower()
    return STORE_ALIASES.get(key, store.strip())


def _age_hours(updated_at: str) -> float:
    return round((utc_now() - parse_ts(updated_at)).total_seconds() / 3600, 1)


# ---------------------------------------------------------------------------
# 순수 함수
# ---------------------------------------------------------------------------
def get_cached_prices_impl(category: str, max_age_hours: int = 24) -> dict:
    cat = normalize_category(category)
    with get_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM products WHERE REPLACE(category, ' ', '') = ? "
            "ORDER BY unit_price IS NULL, unit_price",
            (cat,),
        ).fetchall()
        match_type = "exact"
        if not rows and cat:
            # '키친타올'처럼 정확히 일치하지 않으면 부분 일치로 한 번 더 찾는다.
            rows = conn.execute(
                "SELECT * FROM products WHERE REPLACE(category, ' ', '') LIKE ? "
                "OR ? LIKE '%' || REPLACE(category, ' ', '') || '%' "
                "ORDER BY unit_price IS NULL, unit_price",
                (f"%{cat}%", cat),
            ).fetchall()
            match_type = "partial" if rows else "none"

    records = []
    for r in rows:
        rec = dict(r)
        rec["age_hours"] = _age_hours(rec["updated_at"])
        # 시연용 [샘플] 레코드는 실제 가격이 아니므로 시간과 무관하게 항상 갱신 대상이다.
        rec["is_sample"] = rec.get("source_type") == "sample" or str(rec["product_name"]).startswith(SAMPLE_MARKER)
        rec["is_stale"] = rec["is_sample"] or rec["age_hours"] >= max_age_hours
        records.append(rec)

    stores_present = sorted({r["store"] for r in records})
    stale_stores = sorted({r["store"] for r in records if r["is_stale"]})
    missing_stores = [s for s in TARGET_STORES if s not in stores_present]

    if not records:
        is_stale, reason = True, "DB에 해당 품목 데이터가 없음"
    elif stale_stores:
        sample_stores = sorted({r["store"] for r in records if r["is_sample"]})
        old_stores = sorted(set(stale_stores) - set(sample_stores))
        parts = []
        if old_stores:
            parts.append(f"{max_age_hours}시간 경과 데이터 존재: {', '.join(old_stores)}")
        if sample_stores:
            parts.append(f"시연용 샘플 데이터만 있음: {', '.join(sample_stores)}")
        is_stale, reason = True, " / ".join(parts)
    else:
        is_stale, reason = False, f"모든 데이터가 {max_age_hours}시간 이내"

    refresh_targets = list(TARGET_STORES) if not records else sorted(set(stale_stores) | set(missing_stores))
    if is_stale:
        next_step = ("이 도구를 다시 부르지 말고, 활성화된 정형 소스(API/MCP)를 먼저 조회한 뒤 "
                     "빠진 구매처를 web_search로 보완하세요: " + ", ".join(refresh_targets))
    else:
        next_step = "캐시가 최신입니다. 웹 검색 없이 records로 calculate_unit_price를 호출하세요."

    return {
        "category": cat,
        "match_type": match_type,
        "matched_categories": sorted({r["category"] for r in records}),
        "max_age_hours": max_age_hours,
        "record_count": len(records),
        "is_stale": is_stale,
        "stale_reason": reason,
        "stores_present": stores_present,
        "stale_stores": stale_stores,
        "missing_stores": missing_stores,
        "refresh_targets": refresh_targets if is_stale else [],
        "next_step": next_step,
        "records": records,
    }


def upsert_price_record_impl(
    category: str,
    store: str,
    product_name: str,
    price: int,
    quantity: float,
    unit: str,
    shipping_fee: int = 0,
    pack_count: int = 1,
    maker: str | None = None,
    source_url: str | None = None,
    source_type: str = "web_search",
) -> dict:
    cat = normalize_category(category)
    store_name = normalize_store(store)
    name = product_name.strip()
    if not cat or not name:
        return {"ok": False, "error": "category와 product_name은 비어 있을 수 없습니다."}
    if store_name not in TARGET_STORES:
        return {"ok": False, "error": f"'{store}'는 대상 구매처가 아닙니다. 쿠팡/다이소/이마트/롯데마트 가격만 저장합니다."}
    if source_url and (urlparse(source_url).path or "/") == "/":
        return {"ok": False, "error": "source_url이 쇼핑몰 홈페이지입니다. 가격을 확인한 상품 페이지 URL을 넣으세요."}
    if source_type not in SOURCE_TYPES or source_type == "sample":
        return {"ok": False, "error": f"알 수 없는 source_type: {source_type}"}
    public_ok = source_type in PUBLIC_SOURCE_TYPES and bool(source_url) and _host_in(source_url, PUBLIC_DATA_DOMAINS)
    if source_url and not public_ok and not source_matches_store(store_name, source_url):
        return {"ok": False, "error": f"source_url 도메인이 {store_name}와 다릅니다. 다른 쇼핑몰(신세계몰, G마켓 등)의 "
                f"가격은 저장하지 않습니다. 허용 도메인: {', '.join(STORE_DOMAINS[store_name])}"}
    if SAMPLE_MARKER in name:
        return {"ok": False, "error": "샘플 데이터는 최신 가격으로 저장할 수 없습니다. "
                "web_search로 찾은 실제 상품명과 가격을 저장하세요."}
    problem = check_quantity_consistency(name, quantity, unit, pack_count)
    if problem:
        return {"ok": False, "error": problem}

    try:
        calc = compute_unit_price(price, shipping_fee, quantity, unit, pack_count)
    except UnitPriceError as exc:
        return {"ok": False, "error": str(exc)}

    now = to_ts(utc_now())
    with get_connection() as conn:
        ensure_schema(conn)
        existed = conn.execute(
            "SELECT 1 FROM products WHERE category = ? AND store = ? AND product_name = ?",
            (cat, store_name, name),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO products
                (category, store, product_name, price, shipping_fee, quantity, unit,
                 unit_price, maker, source_url, source_type, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(category, store, product_name) DO UPDATE SET
                price = excluded.price,
                shipping_fee = excluded.shipping_fee,
                quantity = excluded.quantity,
                unit = excluded.unit,
                unit_price = excluded.unit_price,
                maker = COALESCE(excluded.maker, products.maker),
                source_url = COALESCE(excluded.source_url, products.source_url),
                source_type = excluded.source_type,
                updated_at = excluded.updated_at
            """,
            (
                cat,
                store_name,
                name,
                calc["price"],
                calc["shipping_fee"],
                calc["total_quantity"],
                calc["unit"],
                calc["unit_price"],
                (maker or None),
                (source_url or None),
                source_type,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM products WHERE category = ? AND store = ? AND product_name = ?",
            (cat, store_name, name),
        ).fetchone()

    return {
        "ok": True,
        "action": "updated" if existed else "inserted",
        "record": dict(row),
        "unit_price_label": calc["unit_price_label"],
    }


def update_product_maker_impl(category: str, store: str, product_name: str, maker: str) -> dict:
    """제조사만 갱신한다. updated_at(가격 기준 시각)은 건드리지 않는다."""
    maker = (maker or "").strip()
    if not maker or maker.lower() in PLACEHOLDER_MAKERS:
        return {"ok": False, "error": "확인된 제조사만 기록합니다. 모르면 이 도구를 호출하지 마세요."}
    cat, store_name, name = normalize_category(category), normalize_store(store), product_name.strip()
    with get_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, product_name FROM products WHERE REPLACE(category, ' ', '') = ? AND store = ?",
            (cat, store_name),
        ).fetchall()
        # 정확히 일치 → 없으면 한쪽이 다른 쪽을 포함하는 상품이 '하나'일 때만 인정
        targets = [r for r in rows if r["product_name"] == name]
        if not targets:
            targets = [r for r in rows if name and (name in r["product_name"] or r["product_name"] in name)]
        if len(targets) != 1:
            candidates = [r["product_name"] for r in rows]
            return {"ok": False, "error": "일치하는 상품을 하나로 특정하지 못했습니다. "
                    "아래 상품명 중 하나를 그대로 넣으세요.", "db_products": candidates}
        conn.execute("UPDATE products SET maker = ? WHERE id = ?", (maker, targets[0]["id"]))
    return {"ok": True, "product_name": targets[0]["product_name"], "maker": maker}


def list_tracked_categories_impl(max_age_hours: int = 24) -> list[dict]:
    with get_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            """
            SELECT category,
                   COUNT(*) AS product_count,
                   GROUP_CONCAT(DISTINCT store) AS stores,
                   MAX(updated_at) AS last_updated,
                   MIN(updated_at) AS oldest_updated
            FROM products
            GROUP BY category
            ORDER BY category
            """
        ).fetchall()

    result = []
    for r in rows:
        rec = dict(r)
        rec["stores"] = sorted((rec["stores"] or "").split(","))
        rec["oldest_age_hours"] = _age_hours(rec["oldest_updated"])
        rec["is_stale"] = rec["oldest_age_hours"] >= max_age_hours
        result.append(rec)
    return result


# ---------------------------------------------------------------------------
# 에이전트용 Tool
# ---------------------------------------------------------------------------
@function_tool(name_override="get_cached_prices")
def get_cached_prices(category: str, max_age_hours: int = 24) -> dict:
    """DB에 저장된 품목(카테고리)의 구매처별 가격을 단위가격 오름차순으로 조회하고 만료 여부를 알려준다.

    Args:
        category: 품목/카테고리 이름. 예) 키친타월, 주방세제, 물티슈.
        max_age_hours: 이 시간(시간 단위)보다 오래된 레코드를 만료(is_stale)로 본다. 기본 24.

    Returns:
        is_stale(갱신 필요 여부), stale_reason, stale_stores, missing_stores, records 등을 담은 dict.
    """
    return get_cached_prices_impl(category, max_age_hours)


@function_tool(name_override="upsert_price_record")
def upsert_price_record(
    ctx: RunContextWrapper[Any],
    category: str,
    store: str,
    product_name: str,
    price: int,
    quantity: float,
    unit: str,
    shipping_fee: int = 0,
    pack_count: int = 1,
    maker: str | None = None,
    source_url: str | None = None,
) -> dict:
    """web_search로 이번에 확인한 최신 상품 가격을 DB에 저장하거나 갱신한다. 단위당 가격은 내부에서 Python으로 계산해 함께 저장한다.

    이번 실행에서 웹 검색을 한 번도 하지 않았거나, 기존 [샘플] 레코드를 다시 저장하려 하면 거부된다.

    Args:
        category: 품목/카테고리 이름. 예) 키친타월.
        store: 구매처. 쿠팡, 다이소, 이마트, 롯데마트 중 하나.
        product_name: 검색 결과에 나온 상품명 그대로 (용량/수량 표기 포함).
        price: 판매가(원).
        quantity: 한 묶음(1개/1롤/1팩)의 수량. 총량이 아님. 예) '1L x 3개'면 1, '150매 x 6롤'이면 150.
        unit: 수량 단위. ml, L, g, kg, 매, 롤, 개 중 하나.
        shipping_fee: 배송비(원). 무료배송이거나 모르면 0.
        pack_count: 묶음 개수. 예) 6롤 묶음이면 6. 단품이면 1.
        maker: 제조사. 모르면 null.
        source_url: 가격을 확인한 상품/검색 페이지 URL.
    """
    if not source_url:
        return {"ok": False, "error": "source_url이 필요합니다. 검색 결과에서 확인한 해당 구매처 상품 페이지 URL을 넣으세요."}
    searches = getattr(ctx.context, "web_search_count", None)
    if searches == 0:
        return {"ok": False, "error": "아직 이번 실행에서 웹 검색을 하지 않았습니다. 먼저 web_search로 "
                f"'{store} {category} 가격'을 검색해 실제 가격을 확인한 뒤 저장하세요."}
    seen = getattr(ctx.context, "seen_urls", None)
    if seen is not None and not seen:
        return {"ok": False, "error": "이번 웹 검색 결과에서 URL을 확인하지 못해 출처를 검증할 수 없습니다. "
                f"web_search로 '{store} {product_name}'을(를) 다시 검색한 뒤, 결과에 나온 URL로 저장하세요."}
    if seen and not url_was_seen(source_url, seen):
        store_name = normalize_store(store)
        same_store = sorted(u for u in seen if source_matches_store(store_name, u))[:8]
        return {"ok": False, "error": "source_url이 이번 웹 검색 결과에 없는 주소입니다. URL을 지어내지 말고 "
                "검색 결과에 나온 해당 구매처 URL을 그대로 쓰세요. 맞는 URL이 없으면 저장하지 말고 "
                "unavailable_stores에 넣으세요.", "seen_urls_for_store": same_store}
    return upsert_price_record_impl(
        category, store, product_name, price, quantity, unit,
        shipping_fee, pack_count, maker, source_url,
    )


@function_tool(name_override="update_product_maker")
def update_product_maker(category: str, store: str, product_name: str, maker: str) -> dict:
    """웹 검색으로 확인한 상품의 실제 제조사(OEM 포함)를 DB에 기록한다. 확인되지 않은 제조사는 기록하지 않는다.

    Args:
        category: 품목/카테고리 이름.
        store: 구매처 (쿠팡, 다이소, 이마트, 롯데마트).
        product_name: DB에 저장된 상품명 그대로.
        maker: 확인된 제조사 이름.
    """
    return update_product_maker_impl(category, store, product_name, maker)


@function_tool(name_override="list_tracked_categories")
def list_tracked_categories() -> list[dict]:
    """DB에 등록된(추적 중인) 품목 목록과 품목별 상품 수, 구매처, 마지막 갱신 시각, 만료 여부를 반환한다."""
    return list_tracked_categories_impl()


@function_tool(name_override="save_offer")
def save_offer(
    ctx: RunContextWrapper[Any],
    category: str,
    offer_id: str,
    quantity: float,
    unit: str,
    pack_count: int = 1,
) -> dict:
    """정형 API·MCP 검색 도구(쿠팡 파트너스, 참가격, 지자체 물가, 다이소 MCP 등)가 돌려준 상품을 offer_id로 DB에 저장한다.

    상품명·가격·배송비·구매처·URL·출처 종류는 서버가 확인한 값을 그대로 쓰므로, 수량 정보만 넣으면 된다.

    Args:
        category: 품목/카테고리 이름. 예) 키친타월.
        offer_id: 검색 도구 결과의 offer_id 그대로. 예) coupang_api-1.
        quantity: 한 묶음(1개/1롤/1팩)의 수량. 총량이 아님. 예) '1L x 3개'면 1.
        unit: 수량 단위. ml, L, g, kg, 매, 롤, 개 중 하나.
        pack_count: 묶음 개수. 단품이면 1.
    """
    offers = getattr(ctx.context, "verified_offers", None) or {}
    offer = offers.get(offer_id.strip())
    if offer is None:
        return {"ok": False, "error": "이번 실행의 검색 도구 결과에 없는 offer_id입니다. 결과에 나온 offer_id를 그대로 쓰세요.",
                "known_offer_ids": sorted(offers)[:20]}
    result = upsert_price_record_impl(
        category, offer["store"], offer["product_name"], offer["price"], quantity, unit,
        offer.get("shipping_fee") or 0, pack_count, offer.get("maker"), offer.get("source_url"),
        source_type=offer["source_type"],
    )
    if result.get("ok"):
        result["source_type"] = offer["source_type"]
    return result
