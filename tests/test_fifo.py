"""Тесты FIFO-движка: порядок списания партий, остатки, запрет отрицательного остатка."""

from __future__ import annotations

import pytest

from app.db import transaction
from app.services.fifo import (
    InsufficientStockError,
    recalc_product,
    stock_batches,
)

_LAYERS_SQL = """
SELECT s.sale_date, pu.purchase_date, fc.qty, fc.unit_cost_kop
FROM fifo_consumptions fc
JOIN sales s ON s.id = fc.sale_id
JOIN purchases pu ON pu.id = fc.purchase_id
ORDER BY s.sale_date, s.id, pu.purchase_date, pu.id
"""


def _layers(con) -> list[tuple]:
    return [tuple(row) for row in con.execute(_LAYERS_SQL).fetchall()]


def test_fifo_consumption_order(con):
    """Продажи A: 2 шт (1×800 + 1×1 000) и 1 шт (1×1 000); остаток A = 1×1 000."""
    assert _layers(con) == [
        ("2026-12-05", "2026-12-01", 1, 80000),
        ("2026-12-05", "2026-12-03", 1, 100000),
        ("2026-12-06", "2026-12-03", 1, 100000),
        ("2026-12-07", "2026-12-04", 2, 60000),
    ]

    a_id = con.execute("SELECT id FROM products WHERE sku = 'A'").fetchone()["id"]
    batches = stock_batches(con, product_id=a_id)
    assert [(b["purchase_date"], b["qty"], b["unit_cost_kop"]) for b in batches] == [
        ("2026-12-03", 1, 100000),
    ]
    assert sum(b["value_kop"] for b in batches) == 100000


def test_insufficient_stock_rolls_back(con):
    """Продажа сверх остатка: ошибка FIFO и откат транзакции."""
    a_id = con.execute("SELECT id FROM products WHERE sku = 'A'").fetchone()["id"]

    with pytest.raises(InsufficientStockError) as exc_info:
        with transaction(con):
            con.execute(
                "INSERT INTO sales (product_id, marketplace, sale_date, qty, unit_price_kop) "
                "VALUES (?, 'ozon', '2026-12-08', 2, 150000)",
                (a_id,),
            )
            recalc_product(con, a_id)

    err = exc_info.value
    assert err.product_id == a_id
    assert err.required == 2
    assert err.available == 1
    assert "Недостаточно остатка" in str(err)

    # откат: ни продажи, ни изменений в слоях FIFO
    assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 3
    assert len(_layers(con)) == 4


def test_recalc_after_retroactive_purchase(con):
    """Поступление задним числом (02.12) меняет порядок списания партий."""
    a_id = con.execute("SELECT id FROM products WHERE sku = 'A'").fetchone()["id"]

    with transaction(con):
        con.execute(
            "INSERT INTO purchases (product_id, purchase_date, qty, unit_cost_kop) "
            "VALUES (?, '2026-12-02', 1, 90000)",
            (a_id,),
        )
        recalc_product(con, a_id)

    a_layers = [
        row for row in _layers(con) if row[0] in ("2026-12-05", "2026-12-06")
    ]
    assert a_layers == [
        ("2026-12-05", "2026-12-01", 1, 80000),
        ("2026-12-05", "2026-12-02", 1, 90000),
        ("2026-12-06", "2026-12-03", 1, 100000),
    ]
