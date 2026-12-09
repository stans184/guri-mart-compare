from datetime import timedelta

import pytest

from db.database import fetch_all_products, get_connection, init_db, seed_demo_data, to_ts, utc_now
from tools.db_tools import (
    get_cached_prices_impl,
    list_tracked_categories_impl,
    normalize_store,
    update_product_maker_impl,
    upsert_price_record_impl,
)


def _set_age(category: str, store: str, hours: float) -> None:
    ts = to_ts(utc_now() - timedelta(hours=hours))
    with get_connection() as conn:
        conn.execute(
            "UPDATE products SET updated_at = ? WHERE category = ? AND store = ?",
            (ts, category, store),
        )


def test_empty_db_reports_stale_with_all_stores_missing():
    r = get_cached_prices_impl("키친타월")
    assert r["record_count"] == 0
    assert r["is_stale"] is True
    assert r["missing_stores"] == ["쿠팡", "다이소", "이마트", "롯데마트"]


def test_upsert_inserts_then_updates_and_computes_unit_price():
    r1 = upsert_price_record_impl("키친타월", "쿠팡", "테스트 타월 150매 x 6롤", 6000, 150, "매",
                                  pack_count=6, source_url="https://www.coupang.com/vp/products/1")
    assert r1["ok"] and r1["action"] == "inserted"
    assert r1["record"]["quantity"] == 900
    assert r1["record"]["unit_price"] == pytest.approx(666.67, abs=0.01)

    r2 = upsert_price_record_impl("키친타월", "쿠팡", "테스트 타월 150매 x 6롤", 5400, 150, "매",
                                  pack_count=6)
    assert r2["action"] == "updated"
    assert r2["record"]["price"] == 5400
    # source_url을 안 넘기면 기존 값 유지
    assert r2["record"]["source_url"] == "https://www.coupang.com/vp/products/1"
    assert len(fetch_all_products()) == 1


def test_store_and_category_normalization():
    assert normalize_store("SSG.com") == "이마트"
    assert normalize_store("롯데온") == "롯데마트"
    assert normalize_store(" Coupang ") == "쿠팡"
    upsert_price_record_impl("주방 세제", "롯데온", "세제 500ml", 2000, 500, "ml")
    r = get_cached_prices_impl("주방세제")
    assert r["record_count"] == 1
    assert r["records"][0]["store"] == "롯데마트"
    assert r["records"][0]["category"] == "주방세제"


def test_stale_detection_after_24_hours():
    upsert_price_record_impl("물티슈", "쿠팡", "물티슈 100매 x 10팩", 12900, 100, "매", pack_count=10)
    upsert_price_record_impl("물티슈", "다이소", "물티슈 70매 x 3팩", 3000, 70, "매", pack_count=3)
    assert get_cached_prices_impl("물티슈")["is_stale"] is False

    _set_age("물티슈", "다이소", 25)
    r = get_cached_prices_impl("물티슈")
    assert r["is_stale"] is True
    assert r["stale_stores"] == ["다이소"]
    assert r["missing_stores"] == ["이마트", "롯데마트"]
    # max_age_hours를 늘리면 다시 신선한 데이터
    assert get_cached_prices_impl("물티슈", max_age_hours=48)["is_stale"] is False


def test_records_sorted_by_unit_price():
    upsert_price_record_impl("주방세제", "쿠팡", "비싼 세제", 5000, 500, "ml")
    upsert_price_record_impl("주방세제", "이마트", "싼 세제", 3000, 1000, "ml")
    names = [r["product_name"] for r in get_cached_prices_impl("주방세제")["records"]]
    assert names == ["싼 세제", "비싼 세제"]


def test_partial_category_match():
    upsert_price_record_impl("키친타월", "쿠팡", "타월", 6000, 900, "매")
    r = get_cached_prices_impl("타월")
    assert r["match_type"] == "partial"
    assert r["matched_categories"] == ["키친타월"]


def test_update_maker_keeps_updated_at():
    upsert_price_record_impl("물티슈", "다이소", "물티슈 70매", 1000, 70, "매")
    _set_age("물티슈", "다이소", 30)
    before = get_cached_prices_impl("물티슈")["records"][0]["updated_at"]
    assert update_product_maker_impl("물티슈", "다이소", "물티슈 70매", "OEM제조사")["ok"]
    rec = get_cached_prices_impl("물티슈")["records"][0]
    assert rec["maker"] == "OEM제조사"
    assert rec["updated_at"] == before
    assert update_product_maker_impl("물티슈", "쿠팡", "없는 상품", "X")["ok"] is False


def test_invalid_upsert_returns_error():
    r = upsert_price_record_impl("키친타월", "쿠팡", "타월", 6000, 0, "매")
    assert r["ok"] is False
    assert fetch_all_products() == []


def test_seed_data_and_tracked_categories():
    init_db(seed=True)
    cats = {c["category"]: c for c in list_tracked_categories_impl()}
    assert set(cats) == {"키친타월", "주방세제", "물티슈"}
    assert cats["키친타월"]["is_stale"] is False
    assert cats["주방세제"]["is_stale"] is True
    assert cats["물티슈"]["is_stale"] is True  # 다이소만 30시간 경과
    # 다시 시드해도 중복으로 들어가지 않는다
    assert seed_demo_data() == 0


# ---------------------------------------------------------------------------
# LLM 실수 방지 가드
# ---------------------------------------------------------------------------
def _invoke(tool, args: dict, context=None):
    import asyncio
    import json

    from agents.tool_context import ToolContext

    ctx = ToolContext(context=context, tool_name=tool.name, tool_call_id="t", tool_arguments="{}")
    out = asyncio.run(tool.on_invoke_tool(ctx, json.dumps(args, ensure_ascii=False)))
    return out if isinstance(out, dict) else json.loads(out) if isinstance(out, str) and out.startswith("{") else out


_UPSERT_ARGS = {"category": "주방세제", "store": "쿠팡", "product_name": "세제 1L x 3개", "price": 9000,
                "quantity": 1, "unit": "L", "shipping_fee": 0, "pack_count": 3, "maker": None,
                "source_url": "https://www.coupang.com/vp/products/1"}


def test_upsert_tool_rejects_without_web_search():
    from agents_core.context import AgentRunContext
    from tools.db_tools import upsert_price_record

    ctx = AgentRunContext()
    out = _invoke(upsert_price_record, _UPSERT_ARGS, ctx)
    assert "웹 검색" in str(out) and fetch_all_products() == []
    ctx.web_search_count = 1
    # 검색은 했지만 결과 URL 목록이 비어 있으면 출처를 검증할 수 없어 거부
    assert "검증할 수 없습니다" in str(_invoke(upsert_price_record, _UPSERT_ARGS, ctx))
    ctx.seen_urls.add("https://www.coupang.com/vp/products/1?utm_source=openai")
    out = _invoke(upsert_price_record, _UPSERT_ARGS, ctx)
    assert '"ok": true' in str(out).lower() or "'ok': True" in str(out)
    assert fetch_all_products()[0]["quantity"] == 3000


def test_upsert_rejects_sample_records_and_double_counted_quantity():
    r = upsert_price_record_impl("주방세제", "쿠팡", "[샘플] 주방세제 1L x 3개", 11900, 1, "L", pack_count=3)
    assert r["ok"] is False and "샘플" in r["error"]
    r = upsert_price_record_impl("주방세제", "쿠팡", "세제 1L x 3개", 11900, 3000, "ml", pack_count=3)
    assert r["ok"] is False and "수량 불일치" in r["error"]
    assert fetch_all_products() == []


def test_update_maker_rejects_placeholder_and_matches_partial_name():
    upsert_price_record_impl("주방세제", "다이소", "[다이소] 주방세제 500ml", 2000, 500, "ml")
    assert update_product_maker_impl("주방세제", "다이소", "주방세제 500ml", "확인 불가")["ok"] is False
    r = update_product_maker_impl("주방세제", "다이소", "주방세제 500ml", "제조사A")
    assert r["ok"] is True and r["product_name"] == "[다이소] 주방세제 500ml"


def test_calc_tool_checks_product_name_quantity():
    from tools.calc_tools import calculate_unit_price

    args = {"price": 11900, "shipping_fee": 0, "quantity": 3000, "unit": "ml", "pack_count": 3,
            "base_unit_size": None, "product_name": "세제 1L x 3개"}
    assert "수량 불일치" in str(_invoke(calculate_unit_price, args))
    args.update(quantity=1, unit="L")
    assert "396.67" in str(_invoke(calculate_unit_price, args))


def test_upsert_rejects_non_target_store_and_mismatched_domain():
    r = upsert_price_record_impl("주방세제", "G마켓", "세제 500ml", 2000, 500, "ml")
    assert r["ok"] is False and "대상 구매처" in r["error"]
    r = upsert_price_record_impl("주방세제", "쿠팡", "세제 500ml", 2000, 500, "ml",
                                 source_url="https://shinsegaemall.ssg.com/item/1")
    assert r["ok"] is False and "도메인" in r["error"]
    r = upsert_price_record_impl("주방세제", "SSG", "세제 500ml", 2000, 500, "ml",
                                 source_url="https://emart.ssg.com/item/1")
    assert r["ok"] is True and r["record"]["store"] == "이마트"


def test_get_cached_prices_next_step_hint():
    r = get_cached_prices_impl("키친타월")
    assert r["refresh_targets"] == ["쿠팡", "다이소", "이마트", "롯데마트"]
    assert "web_search" in r["next_step"]


def test_sample_rows_are_never_fresh_cache():
    init_db(seed=True)
    r = get_cached_prices_impl("키친타월")          # 샘플은 방금 넣었어도
    assert r["is_stale"] is True and "샘플" in r["stale_reason"]
    assert all(rec["is_sample"] and rec["is_stale"] for rec in r["records"])


def test_url_was_seen_matching():
    from tools.db_tools import url_was_seen

    seen = {"https://www.ssg.com/item/itemView.ssg?itemId=1000123&siteNo=6001&utm_source=openai",
            "https://m.coupang.com/vp/products/777"}
    assert url_was_seen("https://www.ssg.com/item/itemView.ssg?itemId=1000123", seen)
    assert url_was_seen("https://www.coupang.com/vp/products/777/", seen)
    assert not url_was_seen("https://www.ssg.com/item/itemView.ssg?itemId=9999999", seen)
    assert not url_was_seen("https://www.coupang.com/vp/products/123456789", seen)


def test_upsert_tool_rejects_url_not_in_search_results():
    from agents_core.context import AgentRunContext
    from tools.db_tools import upsert_price_record

    ctx = AgentRunContext(web_search_count=1, seen_urls={"https://www.coupang.com/vp/products/1"})
    args = dict(_UPSERT_ARGS, source_url="https://www.coupang.com/vp/products/123456789")
    assert "검색 결과에 없는" in str(_invoke(upsert_price_record, args, ctx))
    args["source_url"] = "https://www.coupang.com/vp/products/1"
    out = _invoke(upsert_price_record, args, ctx)
    assert "'ok': True" in str(out) or '"ok": true' in str(out).lower()


def test_upsert_rejects_homepage_url():
    r = upsert_price_record_impl("주방세제", "다이소", "세제 500ml", 2000, 500, "ml",
                                 source_url="https://www.daisomall.co.kr")
    assert r["ok"] is False and "홈페이지" in r["error"]
