"""FIFO-движок: списание партий, остатки и их стоимость.

Инварианты (SPEC.md §2.2, AGENTS.md §5):
  * FIFO ведётся по товару целиком (площадка на порядок списания не влияет);
  * партии списываются в порядке (purchase_date, id), продажи — в порядке (sale_date, id);
  * отрицательный остаток запрещён: нехватка партий -> InsufficientStockError,
    транзакция вызывающего кода откатывается;
  * fifo_consumptions — производная таблица: пересобирается для товара с нуля.

Возвраты (returns) — P1: схема есть, в алгоритме пока не участвуют.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from app.db import transaction


class InsufficientStockError(Exception):
    """Недостаточно остатка товара на дату продажи (бизнес-конфликт, HTTP 409)."""

    def __init__(
        self,
        message: str,
        *,
        product_id: int,
        sale_id: int,
        sale_date: str,
        required: int,
        available: int,
    ) -> None:
        super().__init__(message)
        self.product_id = product_id
        self.sale_id = sale_id
        self.sale_date = sale_date
        self.required = required
        self.available = available


def _recalc_product_in_tx(con: sqlite3.Connection, product_id: int) -> None:
    """Пересчёт FIFO товара внутри уже открытой транзакции."""
    product = con.execute(
        "SELECT id, name FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if product is None:
        raise ValueError(f"Товар id={product_id} не найден")

    # 1. Партии в порядке FIFO: (purchase_date, id).
    batches: list[dict[str, Any]] = [
        {
            "purchase_id": row["id"],
            "remaining": row["qty"],
            "unit_cost_kop": row["unit_cost_kop"],
        }
        for row in con.execute(
            "SELECT id, qty, unit_cost_kop FROM purchases "
            "WHERE product_id = ? ORDER BY purchase_date, id",
            (product_id,),
        ).fetchall()
    ]

    # 2. Продажи товара в порядке (sale_date, id).
    sales = con.execute(
        "SELECT id, sale_date, qty FROM sales WHERE product_id = ? ORDER BY sale_date, id",
        (product_id,),
    ).fetchall()

    # 3. Удаляем прежние списания товара (производные данные).
    con.execute(
        "DELETE FROM fifo_consumptions "
        "WHERE sale_id IN (SELECT id FROM sales WHERE product_id = ?)",
        (product_id,),
    )

    # 4. Распределяем партии по продажам.
    for sale in sales:
        need = sale["qty"]
        taken = 0
        for batch in batches:
            if need == 0:
                break
            if batch["remaining"] <= 0:
                continue
            take = min(batch["remaining"], need)
            con.execute(
                "INSERT INTO fifo_consumptions (sale_id, purchase_id, qty, unit_cost_kop) "
                "VALUES (?, ?, ?, ?)",
                (sale["id"], batch["purchase_id"], take, batch["unit_cost_kop"]),
            )
            batch["remaining"] -= take
            need -= take
            taken += take
        if need > 0:
            raise InsufficientStockError(
                f"Недостаточно остатка товара «{product['name']}» на дату "
                f"{sale['sale_date']}: требуется {sale['qty']} шт., доступно {taken} шт.",
                product_id=product_id,
                sale_id=sale["id"],
                sale_date=sale["sale_date"],
                required=sale["qty"],
                available=taken,
            )


def recalc_product(con: sqlite3.Connection, product_id: int) -> None:
    """Пересчитать FIFO товара. Если транзакция не открыта — открывает свою."""
    if con.in_transaction:
        _recalc_product_in_tx(con, product_id)
    else:
        with transaction(con):
            _recalc_product_in_tx(con, product_id)


def recalc_products(con: sqlite3.Connection, product_ids: Iterable[int]) -> None:
    """Пересчитать FIFO нескольких товаров в одной транзакции."""
    ids = list(dict.fromkeys(product_ids))
    if not ids:
        return
    if con.in_transaction:
        for product_id in ids:
            _recalc_product_in_tx(con, product_id)
    else:
        with transaction(con):
            for product_id in ids:
                _recalc_product_in_tx(con, product_id)


def recalc_all_products(con: sqlite3.Connection) -> None:
    """Пересобрать fifo_consumptions для всех товаров (например, после сида)."""
    ids = [row["id"] for row in con.execute("SELECT id FROM products ORDER BY id")]
    recalc_products(con, ids)


# Остатки по партиям на дату as_of (включительно). as_of = None -> все данные.
# Списания учитываются только по продажам с sale_date <= as_of.
_STOCK_BATCHES_SQL = """
SELECT
    p.id                                AS purchase_id,
    p.product_id                        AS product_id,
    pr.sku                              AS sku,
    pr.name                             AS product_name,
    p.purchase_date                     AS purchase_date,
    p.qty                               AS qty_in,
    p.unit_cost_kop                     AS unit_cost_kop,
    COALESCE(SUM(
        CASE WHEN :as_of IS NULL OR s.sale_date <= :as_of THEN fc.qty ELSE 0 END
    ), 0)                               AS qty_consumed
FROM purchases p
JOIN products pr ON pr.id = p.product_id
LEFT JOIN fifo_consumptions fc ON fc.purchase_id = p.id
LEFT JOIN sales s ON s.id = fc.sale_id
WHERE (:product_id IS NULL OR p.product_id = :product_id)
GROUP BY p.id
ORDER BY p.product_id, p.purchase_date, p.id
"""


def stock_batches(
    con: sqlite3.Connection,
    as_of: str | None = None,
    product_id: int | None = None,
) -> list[dict[str, Any]]:
    """Остатки по партиям на дату as_of (только партии с остатком > 0).

    Возвращает список словарей: purchase_id, product_id, sku, product_name,
    purchase_date, qty (остаток), qty_in, unit_cost_kop, value_kop.
    """
    rows = con.execute(
        _STOCK_BATCHES_SQL, {"as_of": as_of, "product_id": product_id}
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        remaining = row["qty_in"] - row["qty_consumed"]
        if remaining <= 0:
            continue
        result.append(
            {
                "purchase_id": row["purchase_id"],
                "product_id": row["product_id"],
                "sku": row["sku"],
                "product_name": row["product_name"],
                "purchase_date": row["purchase_date"],
                "qty": remaining,
                "qty_in": row["qty_in"],
                "unit_cost_kop": row["unit_cost_kop"],
                "value_kop": remaining * row["unit_cost_kop"],
            }
        )
    return result
