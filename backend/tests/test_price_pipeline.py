"""Price & DB Agent 결과 검증·확정 로직 테스트 (LLM 호출 없음)."""

from datetime import timedelta
from types import SimpleNamespace

from agents_core.context import AgentRunContext
from agents_core.price_pipeline import (
    NOT_CARRIED,
    PriceSelection,
    SelectedProduct,
    UnavailableStore,
    finalize,
    needs_retry,
)
from db.database import init_db, to_ts, utc_now
from tools.db_tools import upsert_price_record_impl

EMPTY_RUN = SimpleNamespace(new_items=[])


def _sel(category, picks, unavailable=()):
    return PriceSelection(
        category=category,
        selected=[SelectedProduct(store=s, product_name=n, reason="test") for s, n in picks],
        unavailable_stores=[UnavailableStore(store=s, reason=r) for s, r in unavailable],
        notes="",
    )


def test_retry_when_stale_and_nothing_saved():
    init_db(seed=True)
    sel = _sel("주방세제", [("쿠팡", "[샘플] 주방세제 1L x 3개")])
    problem = needs_retry(sel, EMPTY_RUN, force_refresh=False)
    assert problem and "저장한 가격이 0건" in problem


FRESH = [("쿠팡", "섬유유연제 2L", 9900, "https://www.coupang.com/vp/products/11"),
         ("다이소", "섬유유연제 1L", 3000, "https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo=22"),
         ("이마트", "섬유유연제 2.5L", 8980, "https://emart.ssg.com/item/itemView.ssg?itemId=33"),
         ("롯데마트", "섬유유연제 3L", 11900, "https://www.lotteon.com/p/product/44")]


def _seed_fresh_real():
    init_db(seed=True)
    for store, name, price, url in FRESH:
        qty = float(name.split()[-1].rstrip("L")) * 1000
        r = upsert_price_record_impl("섬유유연제", store, name, price, qty, "ml", source_url=url)
        assert r["ok"], r


def test_retry_when_sample_cache_even_if_recent():
    init_db(seed=True)
    sel = _sel("키친타월", [("쿠팡", "[샘플] 키친타월 150매 x 12롤")])
    problem = needs_retry(sel, EMPTY_RUN, force_refresh=False)
    assert problem and "저장한 가격이 0건" in problem


def test_retry_when_force_refresh_even_if_fresh():
    _seed_fresh_real()
    sel = _sel("섬유유연제", [("쿠팡", "섬유유연제 2L")])
    assert needs_retry(sel, EMPTY_RUN, force_refresh=False) is None
    assert needs_retry(sel, EMPTY_RUN, force_refresh=True) is not None


def test_retry_when_selected_product_not_in_db():
    _seed_fresh_real()
    sel = _sel("섬유유연제", [("쿠팡", "지어낸 상품 200매")])
    problem = needs_retry(sel, EMPTY_RUN, force_refresh=False)
    assert problem and "DB에 없는 상품" in problem


def test_retry_when_no_structured_output():
    assert needs_retry(None, EMPTY_RUN, force_refresh=False) is not None


def test_finalize_uses_db_numbers_and_fills_missing_stores():
    init_db(seed=True)
    ctx = AgentRunContext(run_started_at=to_ts(utc_now() - timedelta(minutes=1)))
    # 이번 실행에서 웹 검색으로 저장한 상품 (run_started_at 이후 갱신 → web_refreshed)
    upsert_price_record_impl("물티슈", "롯데마트", "물티슈 100매 x 5팩", 6000, 100, "매", pack_count=5,
                             source_url="https://www.lotteon.com/p/product/1")
    sel = _sel("물티슈", [("롯데마트", "물티슈 100매 x 5팩"), ("쿠팡", "가짜 물티슈")])
    f = finalize(sel, ctx, [EMPTY_RUN], None)

    by_store = {c.store: c for c in f.candidates}
    assert set(by_store) == {"쿠팡", "다이소", "이마트", "롯데마트"}
    lotte = by_store["롯데마트"]
    assert lotte.data_origin == "web_refreshed"
    assert lotte.total_price == 6000 and lotte.unit_price_label == "100매당 1,200.00원"
    # '가짜 물티슈'는 DB에 없으므로 버려지고, 쿠팡은 DB 최저가 상품으로 채워진다
    assert by_store["쿠팡"].product_name.startswith("[샘플]")
    assert by_store["다이소"].data_origin == "stale_cache"
    assert by_store["이마트"].data_origin == "stale_cache"   # 샘플은 최근이어도 캐시로 인정하지 않음
    assert f.data_status == "partially_refreshed"
    assert [c.unit_price for c in f.candidates] == sorted(c.unit_price for c in f.candidates)


def test_finalize_marks_missing_store_not_carried():
    init_db(seed=True)
    sel = _sel("물티슈", [], unavailable=[("SSG", "검색 결과 없음")])
    f = finalize(sel, AgentRunContext(), [EMPTY_RUN], None)
    stores = {c.store for c in f.candidates}
    assert "이마트" not in stores
    reasons = {u.store: u.reason for u in f.unavailable_stores}
    assert reasons["이마트"] == "검색 결과 없음"
    assert reasons["롯데마트"] == NOT_CARRIED


def test_finalize_no_data():
    init_db()
    f = finalize(_sel("섬유유연제", []), AgentRunContext(), [EMPTY_RUN], None)
    assert f.data_status == "no_data" and f.candidates == []
    assert len(f.unavailable_stores) == 4


def test_finalize_ranks_only_same_unit_candidates():
    """단위가 다른 후보(1롤당)는 100매당 후보와 단가 순위를 매기지 않는다."""
    init_db()
    url = {"쿠팡": "https://www.coupang.com/vp/products/1", "다이소": "https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo=2",
           "이마트": "https://emart.ssg.com/item/itemView.ssg?itemId=3"}
    assert upsert_price_record_impl("키친타월", "쿠팡", "키친타월 150매 x 12롤", 15900, 150, "매", pack_count=12,
                                    source_url=url["쿠팡"])["ok"]
    assert upsert_price_record_impl("키친타월", "이마트", "키친타월 150매 x 6롤", 5980, 150, "매", pack_count=6,
                                    source_url=url["이마트"])["ok"]
    # 롤 단위로 저장된 다이소 상품: 1롤당 750원 → 숫자로는 100매당 가격보다 '싸 보인다'
    assert upsert_price_record_impl("키친타월", "다이소", "키친타월 4롤", 3000, 1, "롤", pack_count=4,
                                    source_url=url["다이소"])["ok"]
    sel = _sel("키친타월", [("쿠팡", "키친타월 150매 x 12롤"), ("이마트", "키친타월 150매 x 6롤"),
                          ("다이소", "키친타월 4롤")])
    f = finalize(sel, AgentRunContext(run_started_at=to_ts(utc_now() - timedelta(minutes=1))), [EMPTY_RUN], None)
    assert f.comparison_unit == "매"
    assert [c.store for c in f.candidates][-1] == "다이소"
    daiso = next(c for c in f.candidates if c.store == "다이소")
    assert daiso.comparable is False and daiso.unit == "롤"
    assert all(c.comparable for c in f.candidates if c.store != "다이소")
    assert "단위가 달라" in f.notes
