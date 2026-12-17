"""Мутации доменных операций: поступление, продажа (с расходами), расход.

Каждая мутация выполняется в одной транзакции: вставка + пересчёт FIFO
затронутого товара + пересборка проводок затронутой операции.
Нехватка остатка -> InsufficientStockError (FIFO) -> откат транзакции.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.db import transaction
from app.schemas import PurchaseCreate, SaleCreate
from app.services import ledger
from app.services.fifo import recalc_product


class NotFoundError(Exception):
    """Объект не найден (маппится в HTTP 404)."""


_PURCHASE_BY_ID_SQL = """
SELECT
    pu.id, pu.product_id, pr.sku, pr.name AS product_name,
    pu.purchase_date, pu.qty, pu.unit_cost_kop,
    pu.qty * pu.unit_cost_kop AS total_kop,
    pu.doc_no, pu.external_id, pu.created_at
FROM purchases pu
JOIN products pr ON pr.id = pu.product_id
WHERE pu.id = ?
"""

_EXPENSE_BY_ID_SQL = """
SELECT id, sale_id, kind, amount_kop, external_id, created_at
FROM expenses
WHERE id = ?
"""


def _require_product(con: sqlite3.Connection, product_id: int) -> None:
    row = con.execute("SELECT id FROM products WHERE id = ?", (product_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Товар id={product_id} не найден")


def create_purchase(con: sqlite3.Connection, data: PurchaseCreate) -> dict[str, Any]:
    """Добавить поступление (партию FIFO), пересчитать FIFO и проводки."""
    with transaction(con):
        _require_product(con, data.product_id)
        cur = con.execute(
            "INSERT INTO purchases (product_id, purchase_date, qty, unit_cost_kop, doc_no) "
            "VALUES (?, ?, ?, ?, ?)",
            (data.product_id, data.purchase_date, data.qty, data.unit_cost_kop, data.doc_no),
        )
        purchase_id = cur.lastrowid
        recalc_product(con, data.product_id)
        ledger.rebuild_purchase(con, purchase_id)
    return dict(con.execute(_PURCHASE_BY_ID_SQL, (purchase_id,)).fetchone())


def create_sale(con: sqlite3.Connection, data: SaleCreate) -> int:
    """Добавить продажу с расходами, пересчитать FIFO и проводки.

    Возвращает id созданной продажи. При нехватке остатка FIFO поднимает
    InsufficientStockError — транзакция откатывается, продажа не создаётся.
    """
    with transaction(con):
        _require_product(con, data.product_id)
        cur = con.execute(
            "INSERT INTO sales (product_id, marketplace, sale_date, qty, unit_price_kop) "
            "VALUES (?, ?, ?, ?, ?)",
            (data.product_id, data.marketplace, data.sale_date, data.qty, data.unit_price_kop),
        )
        sale_id = cur.lastrowid
        for expense in data.expenses:
            con.execute(
                "INSERT INTO expenses (sale_id, kind, amount_kop) VALUES (?, ?, ?)",
                (sale_id, expense.kind, expense.amount_kop),
            )
        recalc_product(con, data.product_id)
        ledger.rebuild_sale(con, sale_id)
    return sale_id


def add_expense(
    con: sqlite3.Connection,
    sale_id: int,
    kind: str,
    amount_kop: int,
) -> dict[str, Any]:
    """Добавить расход к продаже и пересобрать проводки продажи."""
    with transaction(con):
        sale = con.execute("SELECT id FROM sales WHERE id = ?", (sale_id,)).fetchone()
        if sale is None:
            raise NotFoundError(f"Продажа id={sale_id} не найдена")
        cur = con.execute(
            "INSERT INTO expenses (sale_id, kind, amount_kop) VALUES (?, ?, ?)",
            (sale_id, kind, amount_kop),
        )
        expense_id = cur.lastrowid
        ledger.rebuild_sale(con, sale_id)
    return dict(con.execute(_EXPENSE_BY_ID_SQL, (expense_id,)).fetchone())
