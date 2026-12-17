"""Тесты отчётности: эталонные итоги, разбивки, фильтр периода, остатки."""

from __future__ import annotations

from app.services import reports


def test_report_totals(con):
    """Итоги по seed: 6 900 / 4 000 / 1 290 / 1 610 ₽, маржа 23.33%, остатки 2 800 ₽."""
    summary = reports.summary(con)

    assert summary["revenue_kop"] == 690000
    assert summary["cogs_kop"] == 400000
    assert summary["gross_profit_kop"] == 290000
    assert summary["gross_margin"] == 42.03
    assert summary["expenses_kop"] == 129000
    assert summary["expenses_by_kind_kop"] == {
        "commission": 69000,
        "logistics": 27000,
        "ads": 33000,
        "other": 0,
    }
    assert summary["net_profit_kop"] == 161000
    assert summary["net_margin"] == 23.33
    assert summary["stock_value_kop"] == 280000
    assert summary["sales_count"] == 3
    assert summary["purchases_count"] == 3

    stock = reports.stock(con)
    assert stock["total_value_kop"] == 280000
    assert stock["total_qty"] == 4
    by_sku = {p["sku"]: p for p in stock["products"]}
    assert (by_sku["A"]["qty"], by_sku["A"]["value_kop"]) == (1, 100000)
    assert (by_sku["B"]["qty"], by_sku["B"]["value_kop"]) == (3, 180000)


def test_breakdowns_by_product_and_marketplace(con):
    """Разбивка по товарам и площадкам совпадает с эталоном SPEC.md §7."""
    by_product = {row["sku"]: row for row in reports.by_product(con)}
    assert by_product["A"]["qty_sold"] == 3
    assert by_product["A"]["revenue_kop"] == 450000
    assert by_product["A"]["cogs_kop"] == 280000
    assert by_product["A"]["expenses_kop"] == 85000
    assert by_product["A"]["profit_kop"] == 85000
    assert by_product["A"]["margin"] == 18.89
    assert by_product["A"]["stock_qty"] == 1
    assert by_product["A"]["stock_value_kop"] == 100000

    assert by_product["B"]["qty_sold"] == 2
    assert by_product["B"]["revenue_kop"] == 240000
    assert by_product["B"]["cogs_kop"] == 120000
    assert by_product["B"]["expenses_kop"] == 44000
    assert by_product["B"]["profit_kop"] == 76000
    assert by_product["B"]["margin"] == 31.67
    assert by_product["B"]["stock_qty"] == 3
    assert by_product["B"]["stock_value_kop"] == 180000

    by_mp = {row["marketplace"]: row for row in reports.by_marketplace(con)}
    assert by_mp["ozon"]["qty_sold"] == 4
    assert by_mp["ozon"]["revenue_kop"] == 540000
    assert by_mp["ozon"]["cogs_kop"] == 300000
    assert by_mp["ozon"]["commission_kop"] == 54000
    assert by_mp["ozon"]["logistics_kop"] == 22000
    assert by_mp["ozon"]["ads_kop"] == 23000
    assert by_mp["ozon"]["expenses_kop"] == 99000
    assert by_mp["ozon"]["profit_kop"] == 141000
    assert by_mp["ozon"]["margin"] == 26.11

    assert by_mp["wb"]["revenue_kop"] == 150000
    assert by_mp["wb"]["cogs_kop"] == 100000
    assert by_mp["wb"]["expenses_kop"] == 30000
    assert by_mp["wb"]["profit_kop"] == 20000
    assert by_mp["wb"]["margin"] == 13.33


def test_period_filter(con):
    """Период 05.12–06.12 исключает продажу 07.12; COGS учитывает поступления до даты продажи."""
    summary = reports.summary(con, "2026-12-05", "2026-12-06")

    assert summary["sales_count"] == 2
    assert summary["revenue_kop"] == 450000
    # 05.12: 1×800 (пост. 01.12, вне периода) + 1×1 000; 06.12: 1×1 000
    assert summary["cogs_kop"] == 280000
    assert summary["expenses_kop"] == 85000
    assert summary["net_profit_kop"] == 85000
    assert summary["net_margin"] == 18.89
    # остатки на 06.12: A 1×1 000 + B 5×600 (продажа B от 07.12 ещё не списана)
    assert summary["stock_value_kop"] == 400000

    sales = reports.list_sales(con, "2026-12-05", "2026-12-06")
    assert {sale["sale_date"] for sale in sales} == {"2026-12-05", "2026-12-06"}
    assert all(sale["product_id"] != 2 or sale["sale_date"] != "2026-12-07" for sale in sales)

    # товар B в периоде не продавался: выручка 0, маржа None, остаток на 06.12 — 5 шт
    by_product = {row["sku"]: row for row in reports.by_product(con, "2026-12-05", "2026-12-06")}
    assert by_product["B"]["qty_sold"] == 0
    assert by_product["B"]["revenue_kop"] == 0
    assert by_product["B"]["margin"] is None
    assert by_product["B"]["stock_qty"] == 5
    assert by_product["B"]["stock_value_kop"] == 300000
    assert by_product["A"]["profit_kop"] == 85000

    # пустой период: нули и None вместо маржи
    empty = reports.summary(con, "2027-01-01", "2027-01-31")
    assert empty["revenue_kop"] == 0
    assert empty["cogs_kop"] == 0
    assert empty["net_profit_kop"] == 0
    assert empty["net_margin"] is None
    assert empty["gross_margin"] is None
    assert empty["sales_count"] == 0
