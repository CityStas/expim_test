"""Отчётные агрегаты: сводка, по товарам, по площадкам, остатки.

Период [date_from, date_to] включительно применяется к дате продажи;
None — без границы. Деньги — целые копейки (int); маржинальность —
проценты с 2 знаками (float) или None при нулевой выручке.

Агрегирующие SQL-запросы хранятся в app/queries/reports.sql и вызываются
отсюда через _query("<имя>").
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from app.services.fifo import stock_batches

REPORTS_SQL_PATH = Path(__file__).resolve().parent.parent / "queries" / "reports.sql"

_QUERIES: dict[str, str] | None = None
_NAME_RE = re.compile(r"^--\s*name:\s*(\w+)\s*$")


def _load_queries() -> dict[str, str]:
    """Разобрать reports.sql на именованные запросы (маркер '-- name: <имя>')."""
    text = REPORTS_SQL_PATH.read_text(encoding="utf-8")
    queries: dict[str, str] = {}
    name: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        match = _NAME_RE.match(line)
        if match:
            if name is not None:
                queries[name] = "\n".join(buf).strip()
            name = match.group(1)
            buf = []
        elif name is not None:
            buf.append(line)
    if name is not None:
        queries[name] = "\n".join(buf).strip()
    return queries


def _query(name: str) -> str:
    global _QUERIES
    if _QUERIES is None:
        _QUERIES = _load_queries()
    return _QUERIES[name]


def _margin_pct(profit_kop: int, revenue_kop: int) -> float | None:
    """Маржинальность в процентах с 2 знаками; None при нулевой выручке."""
    if revenue_kop == 0:
        return None
    return round(profit_kop * 100 / revenue_kop, 2)


def summary(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """KPI за период: выручка, COGS, валовая/чистая прибыль, расходы по видам,
    маржинальность, стоимость остатков на date_to, число продаж и поступлений."""
    row = con.execute(
        _query("summary"), {"date_from": date_from, "date_to": date_to}
    ).fetchone()

    revenue = row["revenue_kop"]
    cogs = row["cogs_kop"]
    expenses = row["expenses_kop"]
    gross_profit = revenue - cogs
    net_profit = gross_profit - expenses
    stock_value = sum(
        batch["value_kop"] for batch in stock_batches(con, as_of=date_to)
    )

    return {
        "date_from": date_from,
        "date_to": date_to,
        "sales_count": row["sales_count"],
        "purchases_count": row["purchases_count"],
        "qty_sold": row["qty_sold"],
        "revenue_kop": revenue,
        "cogs_kop": cogs,
        "gross_profit_kop": gross_profit,
        "gross_margin": _margin_pct(gross_profit, revenue),
        "expenses_kop": expenses,
        "expenses_by_kind_kop": {
            "commission": row["commission_kop"],
            "logistics": row["logistics_kop"],
            "ads": row["ads_kop"],
            "other": row["other_kop"],
        },
        "net_profit_kop": net_profit,
        "net_margin": _margin_pct(net_profit, revenue),
        "stock_value_kop": stock_value,
    }


def by_product(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Показатели по товарам за период + остаток и его стоимость на date_to.

    Сортировка: по прибыли убыв., затем по id (задано в SQL).
    """
    rows = con.execute(
        _query("by_product"), {"date_from": date_from, "date_to": date_to}
    ).fetchall()

    stock_map: dict[int, dict[str, int]] = {}
    for batch in stock_batches(con, as_of=date_to):
        acc = stock_map.setdefault(batch["product_id"], {"qty": 0, "value_kop": 0})
        acc["qty"] += batch["qty"]
        acc["value_kop"] += batch["value_kop"]

    result: list[dict[str, Any]] = []
    for row in rows:
        revenue = row["revenue_kop"]
        stock = stock_map.get(row["product_id"], {"qty": 0, "value_kop": 0})
        result.append(
            {
                "product_id": row["product_id"],
                "sku": row["sku"],
                "name": row["name"],
                "qty_sold": row["qty_sold"],
                "revenue_kop": revenue,
                "cogs_kop": row["cogs_kop"],
                "expenses_kop": row["expenses_kop"],
                "profit_kop": row["profit_kop"],
                "margin": _margin_pct(row["profit_kop"], revenue),
                "stock_qty": stock["qty"],
                "stock_value_kop": stock["value_kop"],
            }
        )
    return result


def by_marketplace(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Показатели по площадкам за период, расходы в разбивке по видам."""
    rows = con.execute(
        _query("by_marketplace"), {"date_from": date_from, "date_to": date_to}
    ).fetchall()

    result: list[dict[str, Any]] = []
    for row in rows:
        revenue = row["revenue_kop"]
        result.append(
            {
                "marketplace": row["marketplace"],
                "qty_sold": row["qty_sold"],
                "revenue_kop": revenue,
                "cogs_kop": row["cogs_kop"],
                "commission_kop": row["commission_kop"],
                "logistics_kop": row["logistics_kop"],
                "ads_kop": row["ads_kop"],
                "other_kop": row["other_kop"],
                "expenses_kop": row["expenses_kop"],
                "profit_kop": row["profit_kop"],
                "margin": _margin_pct(row["profit_kop"], revenue),
            }
        )
    return result


def list_products(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Справочник товаров."""
    rows = con.execute(_query("list_products")).fetchall()
    return [dict(row) for row in rows]


def list_purchases(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
    product_id: int | None = None,
) -> list[dict[str, Any]]:
    """Список поступлений (фильтры по purchase_date и товару), новые сверху."""
    params = {"date_from": date_from, "date_to": date_to, "product_id": product_id}
    return [dict(row) for row in con.execute(_query("list_purchases"), params).fetchall()]


def list_sales(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
    product_id: int | None = None,
    marketplace: str | None = None,
) -> list[dict[str, Any]]:
    """Список продаж с расчётными полями (выручка, COGS, расходы, прибыль, маржа)."""
    params = {
        "date_from": date_from,
        "date_to": date_to,
        "product_id": product_id,
        "marketplace": marketplace,
    }
    result: list[dict[str, Any]] = []
    for row in con.execute(_query("list_sales"), params).fetchall():
        item = dict(row)
        revenue = item["revenue_kop"]
        profit = revenue - item["cogs_kop"] - item["expenses_kop"]
        item["profit_kop"] = profit
        item["margin"] = _margin_pct(profit, revenue)
        result.append(item)
    return result


def list_expenses(
    con: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
    product_id: int | None = None,
    marketplace: str | None = None,
) -> list[dict[str, Any]]:
    """Список расходов (период применяется к дате продажи), новые сверху."""
    params = {
        "date_from": date_from,
        "date_to": date_to,
        "product_id": product_id,
        "marketplace": marketplace,
    }
    return [dict(row) for row in con.execute(_query("list_expenses"), params).fetchall()]


def sale_detail(con: sqlite3.Connection, sale_id: int) -> dict[str, Any] | None:
    """Детализация продажи: поля продажи, слои FIFO, расходы, выручка/COGS/
    валовая прибыль/чистая прибыль/маржа. None — продажа не найдена."""
    row = con.execute(_query("sale_detail"), {"sale_id": sale_id}).fetchone()
    if row is None:
        return None

    expenses = [
        dict(r) for r in con.execute(_query("sale_expenses"), {"sale_id": sale_id}).fetchall()
    ]
    layers = [
        dict(r) for r in con.execute(_query("sale_fifo_layers"), {"sale_id": sale_id}).fetchall()
    ]

    revenue = row["revenue_kop"]
    cogs = sum(layer["cost_kop"] for layer in layers)
    expenses_total = sum(expense["amount_kop"] for expense in expenses)
    gross_profit = revenue - cogs
    net_profit = gross_profit - expenses_total

    detail = dict(row)
    detail.update(
        {
            "cogs_kop": cogs,
            "gross_profit_kop": gross_profit,
            "expenses": expenses,
            "expenses_kop": expenses_total,
            "net_profit_kop": net_profit,
            "margin": _margin_pct(net_profit, revenue),
            "fifo_layers": layers,
        }
    )
    return detail


def stock(
    con: sqlite3.Connection,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Остатки по товарам с раскладкой по партиям на дату as_of (включительно).

    as_of = None — на все данные. Товары без остатка присутствуют с нулями.
    """
    products = con.execute(
        "SELECT id, sku, name FROM products ORDER BY sku, id"
    ).fetchall()
    by_product_map: dict[int, dict[str, Any]] = {
        row["id"]: {
            "product_id": row["id"],
            "sku": row["sku"],
            "name": row["name"],
            "qty": 0,
            "value_kop": 0,
            "batches": [],
        }
        for row in products
    }

    for batch in stock_batches(con, as_of=as_of):
        item = by_product_map[batch["product_id"]]
        item["qty"] += batch["qty"]
        item["value_kop"] += batch["value_kop"]
        item["batches"].append(
            {
                "purchase_id": batch["purchase_id"],
                "purchase_date": batch["purchase_date"],
                "qty": batch["qty"],
                "qty_in": batch["qty_in"],
                "unit_cost_kop": batch["unit_cost_kop"],
                "value_kop": batch["value_kop"],
            }
        )

    items = list(by_product_map.values())
    return {
        "as_of": as_of,
        "products": items,
        "total_qty": sum(item["qty"] for item in items),
        "total_value_kop": sum(item["value_kop"] for item in items),
    }
