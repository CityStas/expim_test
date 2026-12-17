"""Тесты сида: идемпотентность повторной загрузки и сброс данных."""

from __future__ import annotations

from app.seed import reset_database, seed_database, table_counts


def _derived_counts(con) -> tuple[int, int]:
    fifo = con.execute("SELECT COUNT(*) FROM fifo_consumptions").fetchone()[0]
    ledger = con.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
    return fifo, ledger


def test_seed_idempotent(con):
    """Повторный сид не удваивает данные и не плодит производные строки."""
    counts_before = table_counts(con)
    derived_before = _derived_counts(con)
    ids_before = [
        tuple(row) for row in con.execute("SELECT id, sku FROM products ORDER BY id").fetchall()
    ]

    seed_database(con)

    assert table_counts(con) == counts_before
    assert _derived_counts(con) == derived_before
    assert [
        tuple(row) for row in con.execute("SELECT id, sku FROM products ORDER BY id").fetchall()
    ] == ids_before


def test_reset_database(empty_con):
    """reset_database на пустой БД загружает сид; после мутаций — возвращает эталон."""
    counts = reset_database(empty_con)
    assert counts == {
        "products": 2,
        "marketplace_listings": 4,
        "purchases": 3,
        "sales": 3,
        "expenses": 9,
    }

    # соединение в автокоммите — вставка сразу видна
    empty_con.execute(
        "INSERT INTO purchases (product_id, purchase_date, qty, unit_cost_kop) "
        "VALUES (1, '2026-12-08', 5, 100000)"
    )
    counts_after_reset = reset_database(empty_con)
    assert counts_after_reset == counts
    stock_value = empty_con.execute(
        "SELECT SUM(unit_cost_kop * qty) FROM purchases"
    ).fetchone()[0]
    assert stock_value == 80000 + 300000 + 300000  # только партии сида
