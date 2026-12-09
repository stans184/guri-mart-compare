"""단위 가격 / 배송비 포함 실구매가 계산 Tool.

LLM이 암산하지 않도록 모든 가격 계산은 이 모듈을 거친다.
순수 함수(`compute_unit_price`)와 에이전트용 Tool(`calculate_unit_price`)을 나눠
단위 테스트와 DB 저장 로직에서 같은 계산을 재사용한다.
"""

from __future__ import annotations

import re

from agents import function_tool

# 입력 단위 → (정규화 단위, 배수). 예: 1.2L → 1200ml
UNIT_ALIASES: dict[str, tuple[str, float]] = {
    "ml": ("ml", 1.0),
    "밀리리터": ("ml", 1.0),
    "l": ("ml", 1000.0),
    "리터": ("ml", 1000.0),
    "g": ("g", 1.0),
    "그램": ("g", 1.0),
    "kg": ("g", 1000.0),
    "킬로그램": ("g", 1000.0),
    "매": ("매", 1.0),
    "장": ("매", 1.0),
    "sheet": ("매", 1.0),
    "sheets": ("매", 1.0),
    "롤": ("롤", 1.0),
    "roll": ("롤", 1.0),
    "rolls": ("롤", 1.0),
    "개": ("개", 1.0),
    "개입": ("개", 1.0),
    "입": ("개", 1.0),
    "ea": ("개", 1.0),
    "팩": ("개", 1.0),
}

# 정규화 단위별 기준 묶음: 100ml당, 100g당, 100매당, 1롤당, 1개당
STANDARD_BASE_SIZE: dict[str, float] = {"ml": 100.0, "g": 100.0, "매": 100.0, "롤": 1.0, "개": 1.0}


class UnitPriceError(ValueError):
    """잘못된 가격/수량/단위 입력."""


def normalize_unit(unit: str, quantity: float) -> tuple[str, float]:
    """단위 문자열을 정규화하고 수량을 그 단위로 환산한다."""
    key = unit.strip().lower().replace(" ", "")
    if key not in UNIT_ALIASES:
        raise UnitPriceError(
            f"지원하지 않는 단위 '{unit}'. 사용 가능: ml, L, g, kg, 매, 롤, 개"
        )
    norm_unit, factor = UNIT_ALIASES[key]
    return norm_unit, quantity * factor


_SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ml|mL|ML|l|L|리터|kg|KG|g|G|매|장)(?![a-zA-Z가-힣])")
_COUNT_RE = re.compile(
    r"^\s*(?:[x×X*]\s*(\d+)\s*(?:개입|개|롤|팩|입|병|봉|ea|EA)?|(\d+)\s*(?:개입|개|롤|팩|입|병|봉|ea|EA))"
)


def infer_total_quantity(product_name: str) -> tuple[float, str] | None:
    """상품명에서 '용량 x 묶음수' 표기를 읽어 (총량, 정규화 단위)를 추정한다.

    '1.2L x 2개' → (2400, 'ml'), '150매 x 12롤' → (1800, '매').
    묶음수 표기가 명시적으로 있을 때만 값을 돌려준다 (없으면 None: 판단 보류).
    """
    m = _SIZE_RE.search(product_name)
    if not m:
        return None
    count_m = _COUNT_RE.match(product_name[m.end():])
    if not count_m:
        return None
    count = int(count_m.group(1) or count_m.group(2))
    if count < 1:
        return None
    raw = m.group(1)
    # '1,000ml'은 천 단위 구분, '1,2L'는 소수점으로 본다.
    if "," in raw:
        whole, frac = raw.split(",", 1)
        raw = whole + frac if len(frac) == 3 else f"{whole}.{frac}"
    size = float(raw)
    unit, total = normalize_unit(m.group(2), size)
    return total * count, unit


def _fmt_base(size: float) -> str:
    return str(int(size)) if float(size).is_integer() else f"{size:g}"


def compute_unit_price(
    price: int,
    shipping_fee: int,
    quantity: float,
    unit: str,
    pack_count: int = 1,
    base_unit_size: float | None = None,
) -> dict:
    """총액(판매가+배송비)과 기준 단위당 가격을 계산한다.

    quantity는 한 묶음(팩/롤/병)의 수량, pack_count는 묶음 개수다.
    예) 150매 x 6롤 → quantity=150, unit="매", pack_count=6
    base_unit_size를 생략하면 단위별 표준 기준(100ml, 100g, 100매, 1롤, 1개)을 쓴다.
    """
    if price is None or price < 0:
        raise UnitPriceError("price는 0 이상이어야 합니다.")
    shipping_fee = shipping_fee or 0
    if shipping_fee < 0:
        raise UnitPriceError("shipping_fee는 0 이상이어야 합니다.")
    if quantity is None or quantity <= 0:
        raise UnitPriceError("quantity는 0보다 커야 합니다.")
    if pack_count is None or pack_count < 1:
        raise UnitPriceError("pack_count는 1 이상이어야 합니다.")

    norm_unit, per_pack_qty = normalize_unit(unit, float(quantity))
    total_quantity = per_pack_qty * pack_count
    base = float(base_unit_size) if base_unit_size else STANDARD_BASE_SIZE[norm_unit]
    if base <= 0:
        raise UnitPriceError("base_unit_size는 0보다 커야 합니다.")

    total_price = int(price) + int(shipping_fee)
    unit_price = round(total_price / total_quantity * base, 2)
    unit_price_excl = round(int(price) / total_quantity * base, 2)
    base_label = f"{_fmt_base(base)}{norm_unit}당"

    return {
        "price": int(price),
        "shipping_fee": int(shipping_fee),
        "total_price": total_price,
        "total_quantity": round(total_quantity, 4),
        "unit": norm_unit,
        "base_unit_size": base,
        "unit_price": unit_price,
        "unit_price_excluding_shipping": unit_price_excl,
        "unit_price_label": f"{base_label} {unit_price:,.2f}원",
    }


def check_quantity_consistency(
    product_name: str | None, quantity: float, unit: str, pack_count: int = 1
) -> str | None:
    """상품명에 적힌 '용량 x 묶음수'와 입력한 quantity x pack_count가 다르면 오류 메시지를 돌려준다.

    LLM이 총량을 quantity에 넣고 pack_count까지 곱하는 이중 계산을 막기 위한 검증이다.
    """
    if not product_name:
        return None
    inferred = infer_total_quantity(product_name)
    if inferred is None:
        return None
    expected, exp_unit = inferred
    try:
        norm_unit, per_pack = normalize_unit(unit, float(quantity))
    except UnitPriceError:
        return None
    if norm_unit != exp_unit:
        return None
    given = per_pack * (pack_count or 1)
    if abs(given - expected) <= max(1.0, expected * 0.01):
        return None
    return (
        f"수량 불일치: 상품명 '{product_name}' 기준 총량은 {expected:g}{exp_unit}인데 "
        f"입력은 quantity={quantity:g}{unit} x pack_count={pack_count} = {given:g}{norm_unit}입니다. "
        "quantity에는 한 묶음(1개/1롤/1팩)의 수량만 넣고 pack_count에 묶음 수를 넣으세요."
    )


@function_tool(name_override="calculate_unit_price")
def calculate_unit_price(
    price: int,
    shipping_fee: int,
    quantity: float,
    unit: str,
    pack_count: int = 1,
    base_unit_size: float | None = None,
    product_name: str | None = None,
) -> dict:
    """상품의 배송비 포함 실구매가와 기준 단위당 가격을 정확히 계산한다. 가격 비교 전 반드시 호출할 것.

    quantity는 '한 묶음'의 수량이고 총량은 quantity x pack_count로 계산된다.
    예) '1L x 3개' → quantity=1, unit='L', pack_count=3 / '150매 x 12롤' → quantity=150, unit='매', pack_count=12
        '500ml' 단품 → quantity=500, unit='ml', pack_count=1

    Args:
        price: 판매가(원).
        shipping_fee: 배송비(원). 무료배송이거나 모르면 0.
        quantity: 한 묶음(1개/1롤/1팩)의 수량. 총량이 아님.
        unit: 수량 단위. ml, L, g, kg, 매, 롤, 개 중 하나.
        pack_count: 묶음 개수. 단품이면 1.
        base_unit_size: 비교 기준 크기. 생략(null)하면 100ml/100g/100매/1롤/1개 기준.
        product_name: 상품명. 넣으면 상품명의 '용량 x 묶음수'와 입력 수량이 맞는지 검증한다.
    """
    problem = check_quantity_consistency(product_name, quantity, unit, pack_count)
    if problem:
        return {"error": problem}
    try:
        return compute_unit_price(price, shipping_fee, quantity, unit, pack_count, base_unit_size)
    except UnitPriceError as exc:
        return {"error": str(exc)}
