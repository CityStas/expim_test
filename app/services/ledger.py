"""Журнал финансовых операций (проводки ledger_entries).

Производный слой: пересобирается для затронутой операции в той же
транзакции, что и мутация (ARCHITECTURE.md §6.2).

Знак amount_kop: '+' — увеличение счёта, '-' — уменьшение.
  Поступление (X = qty * unit_cost_kop): inventory +X, cash -X.
  Продажа (R = qty * unit_price_kop):
      revenue +R; cogs -COGS; inventory -COGS; cash +R;
      по каждому расходу: expense -amount и cash -amount
      (вид — в memo 'expense:<kind>');
      profit +(R - COGS - расходы).
  Инварианты: profit = revenue + cogs + Σ expense (по продаже);
              inventory + cash = 0 (по поступлению);
              сальдо inventory = стоимость остатков по FIFO;
              сальдо cash = закупки(-) + выручка(+) + расходы(-).
"""

from __future__ import annotations

import sqlite3

from app.db import transaction


def _delete_entries(con: sqlite3.Connection, ref_type: str, ref_id: int) -> None:
    con.execute(
        "DELETE FROM ledger_entries WHERE ref_type = ? AND ref_id = ?",
        (ref_type, ref_id),
    )


def _insert_entry(
    con: sqlite3.Connection,
    *,
    entry_date: str,
    account: str,
    amount_kop: int,
    ref_type: str,
    ref_id: int,
    memo: str | None = None,
) -> None:
    con.execute(
        "INSERT INTO ledger_entries (entry_date, account, amount_kop, ref_type, ref_id, memo) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (entry_date, account, amount_kop, ref_type, ref_id, memo),
    )


def _rebuild_purchase_in_tx(con: sqlite3.Connection, purchase_id: int) -> None:
    purchase = con.execute(
        "SELECT id, purchase_date, qty, unit_cost_kop, doc_no FROM purchases WHERE id = ?",
        (purchase_id,),
    ).fetchone()
    if purchase is None:
        _delete_entries(con, "purchase", purchase_id)
        return

    _delete_entries(con, "purchase", purchase_id)
    amount = purchase["qty"] * purchase["unit_cost_kop"]
    memo = f"purchase:{purchase['doc_no']}" if purchase["doc_no"] else f"purchase:{purchase_id}"
    _insert_entry(
        con,
        entry_date=purchase["purchase_date"],
        account="inventory",
        amount_kop=amount,
        ref_type="purchase",
        ref_id=purchase_id,
        memo=memo,
    )
    _insert_entry(
        con,
        entry_date=purchase["purchase_date"],
        account="cash",
        amount_kop=-amount,
        ref_type="purchase",
        ref_id=purchase_id,
        memo=memo,
    )


def _rebuild_sale_in_tx(con: sqlite3.Connection, sale_id: int) -> None:
    sale = con.execute(
        "SELECT id, sale_date, qty, unit_price_kop FROM sales WHERE id = ?",
        (sale_id,),
    ).fetchone()
    if sale is None:
        _delete_entries(con, "sale", sale_id)
        return

    revenue = sale["qty"] * sale["unit_price_kop"]
    cogs = con.execute(
        "SELECT COALESCE(SUM(qty * unit_cost_kop), 0) AS cogs "
        "FROM fifo_consumptions WHERE sale_id = ?",
        (sale_id,),
    ).fetchone()["cogs"]
    expenses = con.execute(
        "SELECT kind, amount_kop FROM expenses WHERE sale_id = ? ORDER BY id",
        (sale_id,),
    ).fetchall()
    expenses_total = sum(row["amount_kop"] for row in expenses)
    profit = revenue - cogs - expenses_total

    _delete_entries(con, "sale", sale_id)
    memo = f"sale:{sale_id}"
    _insert_entry(
        con, entry_date=sale["sale_date"], account="revenue", amount_kop=revenue,
        ref_type="sale", ref_id=sale_id, memo=memo,
    )
    _insert_entry(
        con, entry_date=sale["sale_date"], account="cogs", amount_kop=-cogs,
        ref_type="sale", ref_id=sale_id, memo=memo,
    )
    _insert_entry(
        con, entry_date=sale["sale_date"], account="inventory", amount_kop=-cogs,
        ref_type="sale", ref_id=sale_id, memo=memo,
    )
    _insert_entry(
        con, entry_date=sale["sale_date"], account="cash", amount_kop=revenue,
        ref_type="sale", ref_id=sale_id, memo=memo,
    )
    for expense in expenses:
        _insert_entry(
            con, entry_date=sale["sale_date"], account="expense",
            amount_kop=-expense["amount_kop"], ref_type="sale", ref_id=sale_id,
            memo=f"expense:{expense['kind']}",
        )
        _insert_entry(
            con, entry_date=sale["sale_date"], account="cash",
            amount_kop=-expense["amount_kop"], ref_type="sale", ref_id=sale_id,
            memo=f"expense:{expense['kind']}",
        )
    _insert_entry(
        con, entry_date=sale["sale_date"], account="profit", amount_kop=profit,
        ref_type="sale", ref_id=sale_id, memo=memo,
    )


def rebuild_purchase(con: sqlite3.Connection, purchase_id: int) -> None:
    """Пересобрать проводки поступления."""
    if con.in_transaction:
        _rebuild_purchase_in_tx(con, purchase_id)
    else:
        with transaction(con):
            _rebuild_purchase_in_tx(con, purchase_id)


def rebuild_sale(con: sqlite3.Connection, sale_id: int) -> None:
    """Пересобрать проводки продажи (выручка, COGS, расходы, прибыль)."""
    if con.in_transaction:
        _rebuild_sale_in_tx(con, sale_id)
    else:
        with transaction(con):
            _rebuild_sale_in_tx(con, sale_id)


def rebuild_all(con: sqlite3.Connection) -> None:
    """Полная пересборка журнала проводок из доменных операций."""
    if con.in_transaction:
        _rebuild_all_in_tx(con)
    else:
        with transaction(con):
            _rebuild_all_in_tx(con)


def _rebuild_all_in_tx(con: sqlite3.Connection) -> None:
    con.execute("DELETE FROM ledger_entries")
    for row in con.execute("SELECT id FROM purchases ORDER BY id").fetchall():
        _rebuild_purchase_in_tx(con, row["id"])
    for row in con.execute("SELECT id FROM sales ORDER BY id").fetchall():
        _rebuild_sale_in_tx(con, row["id"])
