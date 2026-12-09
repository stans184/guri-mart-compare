"""공공 Open API 가격 Tool: 한국소비자원 참가격 · aT KAMIS · 서울시/경기도 물가.

공통 원칙
- 키는 서버 `.env`에서만 읽는다. 키가 없으면 도구를 에이전트에 붙이지 않고(sources.py), 직접 호출돼도 skipped.
- 이 API들은 인증키를 **URL(쿼리 또는 경로)**에 담는다. httpx 예외 메시지에는 요청 URL이 들어가므로
  예외를 그대로 출력하지 않고 `describe_http_error()`(상태 코드·예외 종류만)로 바꾼다.
- 응답은 SQLite api_cache에 캐시한다 (조사 주기가 하루~일주일이라 자주 부를 필요가 없다).
- 대상 구매처(이마트·롯데마트) 상품은 offer로 등록해 save_offer로 저장할 수 있고,
  그 밖의 값(KAMIS 평균 시세, 홈플러스·전통시장 가격 등)은 참고 시세(reference_prices)로만 쓴다.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx
from agents import RunContextWrapper, function_tool

from db.api_usage import cache_get, cache_put
from security import describe_http_error

log = logging.getLogger("smart_mart.public_api")
KST = timezone(timedelta(hours=9))
HTTP_TIMEOUT = 12.0
MAX_ITEMS = 12

# ---------------------------------------------------------------------------
# 엔드포인트 (공식 명세·실응답으로 확인, 2026-12)
# ---------------------------------------------------------------------------
# 참가격: 공공데이터포털 GW. XML만 제공. 가격 조회만 경로에 .do가 없다.
CHAMPRICE_BASE = "https://apis.data.go.kr/B551919/ProductPriceInfoService"
CHAMPRICE_SOURCE_URL = "https://www.data.go.kr/data/15158701/openapi.do"
KAMIS_URL = "https://www.kamis.or.kr/service/price/xml.do"
# 서울 열린데이터광장: 인증키가 URL '경로'에 들어간다. https(8088)는 TLS가 실패해 http만 가능.
SEOUL_BASE = "http://openapi.seoul.go.kr:8088"
SEOUL_SERVICE = "ListNecessariesPricesService"
SEOUL_PAGE_SIZE = 1000  # 1회 최대 1,000행 (공개 샘플 키는 5행)
SEOUL_SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-1170/S/1/datasetView.do"
# 경기데이터드림에는 상품별 판매가 API가 없다. 품목별 소비자물가지수(2020=100)를 추세 참고용으로만 쓴다.
GG_SERVICE = "TBGGPRODLSTCPIM"
GG_URL = f"https://openapi.gg.go.kr/{GG_SERVICE}"


def public_api_status() -> dict[str, bool]:
    return {
        "champrice": bool(os.getenv("CHAMPRICE_API_KEY")),
        "kamis": bool(os.getenv("KAMIS_API_KEY") and os.getenv("KAMIS_CERT_ID")),
        "local_price": bool(os.getenv("SEOUL_PRICE_API_KEY") or os.getenv("GG_PRICE_API_KEY")),
    }


def _store_of(entp_name: str) -> str | None:
    """참가격·지자체 조사 판매점 이름 → 비교 대상 구매처 (해당 없으면 None)."""
    name = entp_name.replace(" ", "")
    if "롯데마트" in name:
        return "롯데마트"
    if "이마트" in name and "이마트24" not in name and "에브리데이" not in name:
        return "이마트"
    return None


def _to_int(value: Any) -> int | None:
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


def _matches(keyword: str, text: str) -> bool:
    words = [w for w in keyword.split() if w]
    target = text.replace(" ", "")
    return bool(words) and all(w.replace(" ", "") in target for w in words)


async def _get(url: str, params: dict[str, Any], source: str) -> tuple[httpx.Response | None, str | None]:
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp, None
    except Exception as exc:  # noqa: BLE001 - 요청 URL(인증키 포함)을 메시지에 넣지 않는다
        msg = describe_http_error(exc, source)
        log.warning(msg)
        return None, msg


def _xml_records(text: str) -> list[dict[str, str]]:
    """참가격 XML: <response><resultCode>00</resultCode><result><iros...VO>...</iros...VO></result>.

    레코드 태그 이름이 오퍼레이션마다 달라(item / ...entpInfoVO / ...goodPriceVO) <result>의 자식을 모두 읽는다.
    """
    root = ET.fromstring(text)
    code = root.findtext("resultCode") or root.findtext(".//returnReasonCode")
    if code not in (None, "00"):
        raise ValueError(f"resultCode {code}")
    result = root.find("result")
    nodes = list(result) if result is not None else list(root.iter("item"))
    return [{c.tag: (c.text or "").strip() for c in node} for node in nodes if len(node)]


def _register(ctx: Any, offer: dict[str, Any]) -> str | None:
    return ctx.register_offer(offer) if hasattr(ctx, "register_offer") else None


def _reference(ctx: Any, ref: dict[str, Any]) -> None:
    if hasattr(ctx, "reference_prices"):
        ctx.reference_prices.append(ref)


def _skipped(source: str, env: str) -> dict[str, Any]:
    return {"source": source, "status": "skipped", "items": [], "message": f"{env} 미설정 → web_search로 보완하세요."}


# ---------------------------------------------------------------------------
# 1) 한국소비자원 참가격
# ---------------------------------------------------------------------------
async def _champrice_catalog(key: str) -> tuple[dict[str, Any] | None, str | None]:
    """상품 목록(약 600개)·판매점 목록(약 630곳). 키워드 검색 API가 없어 받아 두고 로컬에서 찾는다 (하루 캐시)."""
    cached = cache_get("champrice", "catalog", 24)
    if cached is not None:
        return cached["payload"], None
    goods_resp, err = await _get(f"{CHAMPRICE_BASE}/getProductInfoSvc.do", {"ServiceKey": key}, "참가격 상품 목록")
    if err or goods_resp is None:
        return None, err
    store_resp, err = await _get(f"{CHAMPRICE_BASE}/getStoreInfoSvc.do", {"ServiceKey": key}, "참가격 판매점 목록")
    if err or store_resp is None:
        return None, err
    try:
        goods = _xml_records(goods_resp.text)
        stores = _xml_records(store_resp.text)
    except (ET.ParseError, ValueError):
        return None, "참가격 응답 오류 (인증키 또는 형식 확인)"
    catalog = {
        "goods": [{"goodId": g.get("goodId"), "goodName": g.get("goodName", "")} for g in goods if g.get("goodId")],
        "stores": {s.get("entpId"): s.get("entpName", "") for s in stores if s.get("entpId")},
    }
    cache_put("champrice", "catalog", catalog)
    return catalog, None


def _recent_fridays(n: int = 8) -> list[str]:
    """조사일(goodInspectDay)은 금요일, 실제로는 약 2주 간격이고 공표까지 약 6일 걸린다."""
    today = datetime.now(KST).date()
    last = today - timedelta(days=(today.weekday() - 4) % 7)
    return [(last - timedelta(weeks=i)).strftime("%Y%m%d") for i in range(n)]


async def _champrice_prices(key: str, good_id: str) -> tuple[list[dict[str, str]], str | None]:
    """가장 최근 조사일의 판매점별 가격. 조사일이 아니면 빈 결과가 오므로 금요일을 거슬러 찾는다."""
    known = cache_get("champrice", "survey_day", 24)
    days = ([known["payload"]] if known else []) + [d for d in _recent_fridays() if not known or d != known["payload"]]
    for day in days:
        resp, err = await _get(f"{CHAMPRICE_BASE}/getProductPriceInfoSvc",
                               {"serviceKey": key, "goodInspectDay": day, "goodId": good_id}, "참가격 가격")
        if err or resp is None:
            return [], err
        try:
            rows = _xml_records(resp.text)
        except (ET.ParseError, ValueError):
            return [], "참가격 가격 응답 오류"
        if rows:
            cache_put("champrice", "survey_day", day)
            return rows, None
    return [], None


async def search_champrice_impl(ctx: Any, keyword: str) -> dict[str, Any]:
    blocked = ctx.source_call_blocked("champrice", " ".join(keyword.split())) if hasattr(ctx, "source_call_blocked") else None
    if blocked:
        return blocked
    key = os.getenv("CHAMPRICE_API_KEY")
    if not key:
        return _skipped("champrice", "CHAMPRICE_API_KEY")
    keyword = " ".join(keyword.split())[:50]
    cache_key = f"search:{keyword}"
    cached = cache_get("champrice", cache_key, 24)
    if cached is not None:
        rows, status = cached["payload"], "cache"
    else:
        catalog, err = await _champrice_catalog(key)
        if err or catalog is None:
            return {"source": "champrice", "status": "error", "items": [], "message": f"{err} → web_search로 보완하세요."}
        goods = [g for g in catalog["goods"] if _matches(keyword, g["goodName"])][:4]
        rows = []
        for good in goods:
            prices, err = await _champrice_prices(key, good["goodId"])
            if err:
                return {"source": "champrice", "status": "error", "items": [], "message": f"{err} → web_search로 보완하세요."}
            for p in prices:
                price = _to_int(p.get("goodPrice"))
                if price:
                    rows.append({"good_name": good["goodName"], "store_name": catalog["stores"].get(p.get("entpId"), ""),
                                 "price": price, "sale": p.get("goodDcYn") == "Y", "one_plus_one": p.get("plusoneYn") == "Y",
                                 "day": p.get("goodInspectDay", "")})
        cache_put("champrice", cache_key, rows)
        status = "ok"

    items, refs = [], 0
    best: dict[tuple[str, str], dict] = {}
    for r in rows:
        store = _store_of(r["store_name"])
        if store:
            k = (store, r["good_name"])
            if k not in best or r["price"] < best[k]["price"]:
                best[k] = r
        elif refs < 6:
            refs += 1
            note = "할인" if r["sale"] else ("1+1" if r["one_plus_one"] else "")
            _reference(ctx, {"source": "참가격", "label": f"{r['good_name']} · {r['store_name']}",
                             "price": r["price"], "unit": "", "note": note})
    for (store, name), r in list(best.items())[:MAX_ITEMS]:
        offer_id = _register(ctx, {"store": store, "product_name": name, "price": r["price"], "shipping_fee": 0,
                                   "maker": None, "source_url": CHAMPRICE_SOURCE_URL, "source_type": "champrice"})
        items.append({"offer_id": offer_id, "store": store, "product_name": name, "price": r["price"],
                      "sale": r["sale"], "one_plus_one": r["one_plus_one"], "survey_day": r["day"],
                      "branch": r["store_name"], "channel": "오프라인 매장 조사가"})
    return {"source": "champrice", "status": status, "items": items,
            "message": "" if items else "참가격 조사 품목에서 이마트·롯데마트 가격을 찾지 못했습니다."}


@function_tool(name_override="search_champrice")
async def search_champrice(ctx: RunContextWrapper[Any], keyword: str) -> dict:
    """한국소비자원 참가격 Open API로 이마트·롯데마트 등 대형마트·백화점·슈퍼의 생필품 오프라인 조사가와 할인·1+1 여부를 조회한다.

    이마트·롯데마트 상품은 offer_id가 있어 save_offer로 저장할 수 있다. 다른 마트 가격은 참고 시세로 기록된다.

    Args:
        keyword: 상품 키워드. 짧게. 예) "키친타월", "주방세제", "계란".
    """
    return await search_champrice_impl(ctx.context, keyword)


# ---------------------------------------------------------------------------
# 2) aT KAMIS 농산물유통정보 (일별 소매 시세)
# ---------------------------------------------------------------------------
async def search_kamis_impl(ctx: Any, keyword: str) -> dict[str, Any]:
    blocked = ctx.source_call_blocked("kamis", " ".join(keyword.split())) if hasattr(ctx, "source_call_blocked") else None
    if blocked:
        return blocked
    key, cert_id = os.getenv("KAMIS_API_KEY"), os.getenv("KAMIS_CERT_ID")
    if not (key and cert_id):
        return _skipped("kamis", "KAMIS_API_KEY/KAMIS_CERT_ID")
    keyword = " ".join(keyword.split())[:50]
    cached = cache_get("kamis", "dailySalesList", 12)
    if cached is not None:
        rows, status = cached["payload"], "cache"
    else:
        resp, err = await _get(KAMIS_URL, {"action": "dailySalesList", "p_cert_key": key, "p_cert_id": cert_id,
                                           "p_returntype": "json"}, "KAMIS")
        if err or resp is None:
            return {"source": "kamis", "status": "error", "items": [], "message": (err or "") + " → web_search로 보완하세요."}
        try:
            data = resp.json()
        except ValueError:
            return {"source": "kamis", "status": "error", "items": [], "message": "KAMIS 응답 형식 오류"}
        rows = data.get("price") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return {"source": "kamis", "status": "error", "items": [], "message": "KAMIS 응답에 가격 목록이 없습니다 (인증 실패 가능)."}
        cache_put("kamis", "dailySalesList", rows)
        status = "ok"
    # "계란 30구"처럼 단어가 모두 맞는 항목이 없으면 첫 단어로 다시 찾는다
    if keyword and not any(_matches(keyword, str(r.get("item_name") or "")) for r in rows):
        keyword = keyword.split()[0]

    items = []
    for r in rows:
        if str(r.get("product_cls_code")) != "01":  # 01 = 소매
            continue
        name = str(r.get("item_name") or r.get("productName") or "")
        if not _matches(keyword, name):
            continue
        price = _to_int(r.get("dpr1")) if isinstance(r.get("dpr1"), (str, int, float)) else None
        if not price:
            continue
        unit = str(r.get("unit") or "")
        items.append({"item": name, "price": price, "unit": unit, "date": r.get("lastest_day") or r.get("day1")})
        _reference(ctx, {"source": "KAMIS 소매 평균", "label": name, "price": price, "unit": unit,
                         "note": str(r.get("lastest_day") or "")})
        if len(items) >= MAX_ITEMS:
            break
    return {"source": "kamis", "status": status, "items": items, "reference_only": True,
            "message": "" if items else "KAMIS 일별 소매 시세에 해당 품목이 없습니다 (농축수산물만 제공)."}


@function_tool(name_override="search_kamis")
async def search_kamis(ctx: RunContextWrapper[Any], keyword: str) -> dict:
    """aT KAMIS Open API로 채소·과일·계란·육류·수산물의 전국 평균 일별 소매 시세를 조회한다 (참고 시세, 저장하지 않음).

    Args:
        keyword: 품목명. 예) "계란", "양파", "사과", "돼지고기".
    """
    return await search_kamis_impl(ctx.context, keyword)


# ---------------------------------------------------------------------------
# 3) 지자체 물가 (서울시 생필품 농수축산물 가격 / 경기도 품목별 소비자물가지수)
# ---------------------------------------------------------------------------
async def _seoul_rows(key: str, item: str) -> tuple[list[dict] | None, str | None]:
    """서울시 생필품 농수축산물 가격. ITEM_NAME(부분 일치)·YM 필터는 경로의 위치 인자다."""
    ym = datetime.now(KST).strftime("%Y-%m")
    cache_key = f"{ym}:{item}"
    cached = cache_get("seoul_price", cache_key, 24)
    if cached is not None:
        return cached["payload"], None
    rows: list[dict] = []
    for month in (ym, (datetime.now(KST).replace(day=1) - timedelta(days=1)).strftime("%Y-%m")):
        url = f"{SEOUL_BASE}/{quote(key, safe='')}/json/{SEOUL_SERVICE}/1/{SEOUL_PAGE_SIZE}/{quote(item, safe='')}/{month}"
        resp, err = await _get(url, {}, "서울시 물가")
        if err or resp is None:
            return None, err
        if not resp.text.lstrip().startswith("{"):
            # 일부 오류는 json을 요청해도 XML로 온다 (예: ERROR-335)
            m = re.search(r"<CODE>([A-Z]+-\d+)</CODE>", resp.text)
            return None, f"서울시 물가 오류 코드 {m.group(1) if m else '알 수 없음'}"
        data = resp.json()
        body = data.get(SEOUL_SERVICE)
        if body is None:
            code = (data.get("RESULT") or {}).get("CODE", "")
            if code == "INFO-200":  # 해당 월 데이터 없음 → 지난달
                continue
            return None, f"서울시 물가 오류 코드 {code or '알 수 없음'}"
        rows = body.get("row") or []
        if rows:
            break
    cache_put("seoul_price", cache_key, rows)
    return rows, None


async def _gg_cpi(key: str, item: str) -> tuple[list[dict] | None, str | None]:
    """경기도 품목별 소비자물가지수 (판매가가 아니라 2020=100 지수)."""
    cached = cache_get("gg_price", "cpi", 24)
    if cached is None:
        rows: list[dict] = []
        for page in range(1, 8):  # 약 5,800행 / 1,000행
            resp, err = await _get(GG_URL, {"KEY": key, "Type": "json", "pIndex": page, "pSize": 1000}, "경기도 물가지수")
            if err or resp is None:
                return None, err
            try:
                data = resp.json()
            except ValueError:
                return None, "경기도 물가지수 응답 형식 오류"
            parts = data.get(GG_SERVICE)
            if not isinstance(parts, list):
                code = (data.get("RESULT") or {}).get("CODE", "")
                if code == "INFO-200":
                    break
                return None, f"경기도 물가지수 오류 코드 {code or '알 수 없음'}"
            chunk = next((x["row"] for x in parts if isinstance(x, dict) and "row" in x), [])
            rows.extend(chunk)
            if len(chunk) < 1000:
                break
        cache_put("gg_price", "cpi", rows)
    else:
        rows = cached["payload"]
    hits = [r for r in rows if _matches(item, str(r.get("PRODLST_NM", "")))]
    hits.sort(key=lambda r: str(r.get("AGRGT_MT", "")), reverse=True)
    return hits[:3], None


async def search_local_price_impl(ctx: Any, keyword: str) -> dict[str, Any]:
    blocked = ctx.source_call_blocked("local_price", " ".join(keyword.split())) if hasattr(ctx, "source_call_blocked") else None
    if blocked:
        return blocked
    seoul, gg = os.getenv("SEOUL_PRICE_API_KEY"), os.getenv("GG_PRICE_API_KEY")
    if not (seoul or gg):
        return _skipped("local_price", "SEOUL_PRICE_API_KEY/GG_PRICE_API_KEY")
    keyword = " ".join(keyword.split())[:50]
    item = keyword.split()[0] if keyword else ""
    items: list[dict[str, Any]] = []
    errors: list[str] = []

    if seoul:
        rows, err = await _seoul_rows(seoul, item)
        if err:
            errors.append(err)
        latest: dict[tuple[str, str], dict] = {}
        for row in rows or []:
            price = _to_int(row.get("PRC"))
            if not price:
                continue
            k = (str(row.get("MRKT_MART_NM", "")), str(row.get("ITEM_NAME", "")))
            if k not in latest or str(row.get("CHCK_YMD", "")) > str(latest[k].get("CHCK_YMD", "")):
                latest[k] = row
        for (market, name), row in list(latest.items())[:40]:
            price, day = _to_int(row.get("PRC")), str(row.get("CHCK_YMD", ""))
            note = " ".join(x for x in (day, str(row.get("RMRK") or "")) if x)
            store = _store_of(market)
            if store and len(items) < MAX_ITEMS:
                offer_id = _register(ctx, {"store": store, "product_name": name, "price": price, "shipping_fee": 0,
                                           "source_url": SEOUL_SOURCE_URL, "source_type": "local_price"})
                items.append({"offer_id": offer_id, "store": store, "product_name": name, "price": price,
                              "branch": market, "date": day, "source": "서울시 물가", "channel": "오프라인 매장 조사가"})
            elif not store and sum(1 for i in items if i.get("reference_only")) < 6:
                _reference(ctx, {"source": "서울시 물가", "label": f"{name} · {market}", "price": price,
                                 "unit": str(row.get("UNIT") or ""), "note": note})
                items.append({"product_name": name, "market": market, "price": price, "date": day,
                              "source": "서울시 물가", "reference_only": True})

    if gg:
        cpi, err = await _gg_cpi(gg, item)
        if err:
            errors.append(err)
        for r in cpi or []:
            items.append({"product_name": r.get("PRODLST_NM"), "month": r.get("AGRGT_MT"),
                          "cpi_2020_100": r.get("CPL_VL"), "source": "경기도 품목별 소비자물가지수",
                          "reference_only": True, "note": "판매가가 아닌 물가지수 (가격 추세 참고용)"})

    status = "error" if errors and not items else "ok"
    return {"source": "local_price", "status": status, "items": items,
            "message": "; ".join(errors) if errors else ("" if items else "지자체 물가 조사 품목에 없습니다.")}


@function_tool(name_override="search_local_price")
async def search_local_price(ctx: RunContextWrapper[Any], keyword: str) -> dict:
    """서울시 생필품 농수축산물 가격(대형마트·전통시장 조사가)과 경기도 품목별 소비자물가지수 중 설정된 쪽을 조회한다.

    서울시 이마트·롯데마트 지점 가격은 offer_id로 save_offer 저장 가능, 나머지는 참고 시세.
    경기도는 판매가가 아닌 물가지수(2020=100)라 추세 참고용이다.

    Args:
        keyword: 품목명. 예) "계란", "두부", "우유".
    """
    return await search_local_price_impl(ctx.context, keyword)
