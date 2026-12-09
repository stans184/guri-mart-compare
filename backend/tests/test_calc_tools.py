import json

import pytest

from tools.calc_tools import UnitPriceError, calculate_unit_price, compute_unit_price


def test_kitchen_towel_multipack_per_100_sheets():
    # 150매 x 6롤 = 900매, 5,980원 → 100매당 664.44원
    r = compute_unit_price(5980, 0, 150, "매", pack_count=6)
    assert r["total_quantity"] == 900
    assert r["total_price"] == 5980
    assert r["unit_price"] == pytest.approx(664.44, abs=0.01)
    assert r["unit_price_label"].startswith("100매당")


def test_shipping_fee_included_in_unit_price():
    r = compute_unit_price(8900, 3000, 1120, "매")
    assert r["total_price"] == 11900
    assert r["unit_price"] == pytest.approx(11900 / 1120 * 100, abs=0.01)
    assert r["unit_price_excluding_shipping"] == pytest.approx(8900 / 1120 * 100, abs=0.01)


def test_liter_is_normalized_to_ml():
    r = compute_unit_price(3480, 0, 1.2, "L")
    assert r["unit"] == "ml"
    assert r["total_quantity"] == pytest.approx(1200)
    assert r["unit_price"] == pytest.approx(290.0)


def test_kg_is_normalized_to_g():
    r = compute_unit_price(10000, 0, 2, "kg")
    assert r["unit"] == "g"
    assert r["unit_price"] == pytest.approx(500.0)


def test_explicit_base_unit_size():
    r = compute_unit_price(2000, 0, 500, "ml", base_unit_size=1)
    assert r["unit_price"] == pytest.approx(4.0)
    assert r["unit_price_label"].startswith("1ml당")


def test_count_units_default_to_per_one():
    r = compute_unit_price(3000, 0, 5, "개")
    assert r["unit_price"] == pytest.approx(600.0)


@pytest.mark.parametrize(
    "args",
    [
        (1000, 0, 0, "ml"),
        (1000, 0, -1, "ml"),
        (-1, 0, 10, "ml"),
        (1000, -500, 10, "ml"),
        (1000, 0, 10, "갤런"),
    ],
)
def test_invalid_inputs_raise(args):
    with pytest.raises(UnitPriceError):
        compute_unit_price(*args)


def test_function_tool_returns_error_instead_of_raising():
    import asyncio

    from agents.tool_context import ToolContext

    ctx = ToolContext(context=None, tool_name="calculate_unit_price", tool_call_id="t1",
                      tool_arguments="{}")
    out = asyncio.run(calculate_unit_price.on_invoke_tool(
        ctx, json.dumps({"price": 1000, "shipping_fee": 0, "quantity": 10, "unit": "갤런",
                         "pack_count": 1, "base_unit_size": None})
    ))
    assert "error" in str(out)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("[샘플] 주방세제 1L x 3개", (3000, "ml")),
        ("키친타월 150매 x 12롤", (1800, "매")),
        ("캡형 물티슈 100매 10팩", (1000, "매")),
        ("세제 1,000ml x 2개", (2000, "ml")),
        ("주방세제 500ml", None),
        ("키친타월 6롤", None),
    ],
)
def test_infer_total_quantity(name, expected):
    from tools.calc_tools import infer_total_quantity

    assert infer_total_quantity(name) == expected
