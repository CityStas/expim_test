"""Тесты сида: идемпотентность повторной загрузки и сброс данных."""

from __future__ import annotations

from app.seed import ensure_seeded, reset_database, seed_database, table_counts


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


def test_ensure_seeded_only_when_empty(empty_con):
    """Автосид срабатывает на пустой БД один раз и не трогает заполненную."""
    assert ensure_seeded(empty_con) is True
    assert table_counts(empty_con)["sales"] == 3

    empty_con.execute(
        "INSERT INTO purchases (product_id, purchase_date, qty, unit_cost_kop) "
        "VALUES (1, '2026-12-08', 5, 100000)"
    )
    assert ensure_seeded(empty_con) is False
    purchases = empty_con.execute("SELECT COUNT(*) FROM purchases").fetchone()[0]
    assert purchases == 4  # ручная вставка сохранилась


def test_startup_autoseeds_empty_db(db_path):
    """При старте приложения пустая БД наполняется демо-данными (эталон)."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        summary = client.get("/api/summary").json()
    assert summary["revenue_kop"] == 690000
    assert summary["net_profit_kop"] == 161000
    assert summary["stock_value_kop"] == 280000


def test_db_path_on_vercel_uses_tmp(monkeypatch):
    """На Vercel (файловая система только для чтения) БД уходит в /tmp."""
    from pathlib import Path

    from app.db import get_db_path

    monkeypatch.delenv("EXPIM_DB_PATH", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    assert get_db_path() == Path("/tmp/expim.db")

    monkeypatch.setenv("EXPIM_DB_PATH", "/custom/x.db")
    assert get_db_path() == Path("/custom/x.db")
