"""Идемпотентная загрузка демо-данных из data/seed.json.

Запуск: python -m app.seed
Повторный запуск не создаёт дублей: строки сопоставляются по естественным
ключам (products.sku, marketplace_listings(marketplace, external_sku),
external_id операций) и обновляются через ON CONFLICT DO UPDATE.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.db import DATA_DIR, connect, init_db, transaction
from app.services import ledger as ledger_service
from app.services.fifo import recalc_all_products

SEED_PATH = DATA_DIR / "seed.json"

# Статические запросы подсчёта (идентификаторы таблиц не подставляются извне).
_COUNT_SQL: dict[str, str] = {
    "products": "SELECT COUNT(*) FROM products",
    "marketplace_listings": "SELECT COUNT(*) FROM marketplace_listings",
    "purchases": "SELECT COUNT(*) FROM purchases",
    "sales": "SELECT COUNT(*) FROM sales",
    "expenses": "SELECT COUNT(*) FROM expenses",
}

# Полная очистка таблиц (для сброса демо-данных); порядок не важен —
# удаление идёт в одной транзакции, но дочерние таблицы идут первыми.
_CLEAR_SQL: tuple[str, ...] = (
    "DELETE FROM ledger_entries",
    "DELETE FROM fifo_consumptions",
    "DELETE FROM expenses",
    "DELETE FROM returns",
    "DELETE FROM sales",
    "DELETE FROM purchases",
    "DELETE FROM marketplace_listings",
    "DELETE FROM products",
    "DELETE FROM raw_event_history",
    "DELETE FROM raw_events",
    "DELETE FROM sync_runs",
    "DELETE FROM sqlite_sequence",
)


def load_seed(path: Path | None = None) -> dict[str, Any]:
    """Прочитать data/seed.json."""
    seed_path = path if path is not None else SEED_PATH
    with seed_path.open(encoding="utf-8") as fh:
        return json.load(fh)


def table_counts(con: sqlite3.Connection) -> dict[str, int]:
    """Количество строк в доменных таблицах (для отчёта и тестов)."""
    return {
        table: con.execute(sql).fetchone()[0]
        for table, sql in _COUNT_SQL.items()
    }


def _seed_in_tx(con: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Загрузка сида внутри уже открытой транзакции (upsert + пересчёт)."""
    # 1. Товары: естественный ключ — sku.
    product_ids: dict[str, int] = {}
    for product in payload.get("products", []):
        con.execute(
            "INSERT INTO products (sku, name) VALUES (?, ?) "
            "ON CONFLICT(sku) DO UPDATE SET name = excluded.name",
            (product["sku"], product["name"]),
        )
        row = con.execute(
            "SELECT id FROM products WHERE sku = ?", (product["sku"],)
        ).fetchone()
        product_ids[product["sku"]] = row["id"]

    # 2. Привязки к площадкам: ключ — (marketplace, external_sku).
    for listing in payload.get("marketplace_listings", []):
        con.execute(
            "INSERT INTO marketplace_listings (product_id, marketplace, external_sku) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(marketplace, external_sku) DO UPDATE SET "
            "product_id = excluded.product_id",
            (
                product_ids[listing["product_sku"]],
                listing["marketplace"],
                listing["external_sku"],
            ),
        )

    # 3. Поступления (партии FIFO): ключ идемпотентности — external_id.
    for purchase in payload.get("purchases", []):
        con.execute(
            "INSERT INTO purchases "
            "(product_id, purchase_date, qty, unit_cost_kop, doc_no, external_id) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(external_id) WHERE external_id IS NOT NULL DO UPDATE SET "
            "product_id = excluded.product_id, "
            "purchase_date = excluded.purchase_date, "
            "qty = excluded.qty, "
            "unit_cost_kop = excluded.unit_cost_kop, "
            "doc_no = excluded.doc_no",
            (
                product_ids[purchase["product_sku"]],
                purchase["purchase_date"],
                purchase["qty"],
                purchase["unit_cost_kop"],
                purchase.get("doc_no"),
                purchase.get("external_id"),
            ),
        )

    # 4. Продажи: ключ идемпотентности — (marketplace, external_id).
    sale_ids: dict[str, int] = {}
    for sale in payload.get("sales", []):
        con.execute(
            "INSERT INTO sales "
            "(product_id, marketplace, sale_date, qty, unit_price_kop, external_id) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(marketplace, external_id) WHERE external_id IS NOT NULL DO UPDATE SET "
            "product_id = excluded.product_id, "
            "sale_date = excluded.sale_date, "
            "qty = excluded.qty, "
            "unit_price_kop = excluded.unit_price_kop",
            (
                product_ids[sale["product_sku"]],
                sale["marketplace"],
                sale["sale_date"],
                sale["qty"],
                sale["unit_price_kop"],
                sale.get("external_id"),
            ),
        )
        row = con.execute(
            "SELECT id FROM sales WHERE marketplace = ? AND external_id = ?",
            (sale["marketplace"], sale.get("external_id")),
        ).fetchone()
        sale_ids[sale["external_id"]] = row["id"]

    # 5. Расходы: ключ идемпотентности — external_id; ссылка на продажу
    #    резолвится через sale_external_id из сида.
    for expense in payload.get("expenses", []):
        con.execute(
            "INSERT INTO expenses (sale_id, kind, amount_kop, external_id) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(external_id) WHERE external_id IS NOT NULL DO UPDATE SET "
            "sale_id = excluded.sale_id, "
            "kind = excluded.kind, "
            "amount_kop = excluded.amount_kop",
            (
                sale_ids[expense["sale_external_id"]],
                expense["kind"],
                expense["amount_kop"],
                expense.get("external_id"),
            ),
        )

    # 6. Производные слои: FIFO-списания и журнал проводок
    #    (в той же транзакции; нехватка остатка -> откат всего сида).
    recalc_all_products(con)
    ledger_service.rebuild_all(con)


def seed_database(
    con: sqlite3.Connection,
    data: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Идемпотентно загрузить демо-данные в одной транзакции."""
    payload = data if data is not None else load_seed()
    with transaction(con):
        _seed_in_tx(con, payload)
    return table_counts(con)


def ensure_seeded(con: sqlite3.Connection) -> bool:
    """Загрузить демо-данные, если справочник товаров пуст (первый запуск).

    Возвращает True, если сид был выполнен. Не трогает БД с данными.
    """
    row = con.execute("SELECT COUNT(*) AS n FROM products").fetchone()
    if row["n"] > 0:
        return False
    seed_database(con)
    return True


def clear_database(con: sqlite3.Connection) -> None:
    """Удалить все данные из всех таблиц (включая счётчики AUTOINCREMENT)."""
    with transaction(con):
        for sql in _CLEAR_SQL:
            con.execute(sql)


def reset_database(
    con: sqlite3.Connection,
    data: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Пересоздать данные из сида: очистка + загрузка в одной транзакции."""
    payload = data if data is not None else load_seed()
    with transaction(con):
        for sql in _CLEAR_SQL:
            con.execute(sql)
        _seed_in_tx(con, payload)
    return table_counts(con)


def main() -> int:
    con = connect()
    try:
        init_db(con)
        counts = seed_database(con)
    finally:
        con.close()

    print("Демо-данные загружены (идемпотентно):")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
