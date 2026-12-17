"""Сквозные тесты API: добавление операций, пересчёт, коды ошибок."""

from __future__ import annotations

import pytest


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_add_sale_recalculates(client):
    """POST продажи меняет сводку и остатки; продажа сверх остатка -> 409."""
    before = client.get("/api/summary").json()
    stock_before = client.get("/api/stock").json()
    assert before["revenue_kop"] == 690000
    assert stock_before["total_value_kop"] == 280000

    response = client.post(
        "/api/sales",
        json={
            "product_id": 2,  # Товар Б
            "marketplace": "wb",
            "sale_date": "2026-12-08",
            "qty": 1,
            "unit_price_kop": 130000,
            "expenses": [
                {"kind": "commission", "amount_kop": 20000},
                {"kind": "logistics", "amount_kop": 5000},
            ],
        },
    )
    assert response.status_code == 201
    detail = response.json()
    assert detail["revenue_kop"] == 130000
    assert detail["cogs_kop"] == 60000  # партия B 04.12: 1×600
    assert detail["expenses_kop"] == 25000
    assert detail["net_profit_kop"] == 45000
    assert detail["margin"] == 34.62
    assert detail["fifo_layers"] == [
        {
            "purchase_id": detail["fifo_layers"][0]["purchase_id"],
            "purchase_date": "2026-12-04",
            "doc_no": "SEED-P-03",
            "qty": 1,
            "unit_cost_kop": 60000,
            "cost_kop": 60000,
        }
    ]

    after = client.get("/api/summary").json()
    assert after["revenue_kop"] == before["revenue_kop"] + 130000
    assert after["cogs_kop"] == before["cogs_kop"] + 60000
    assert after["expenses_kop"] == before["expenses_kop"] + 25000
    assert after["net_profit_kop"] == before["net_profit_kop"] + 45000
    assert after["sales_count"] == before["sales_count"] + 1

    stock_after = client.get("/api/stock").json()
    assert stock_after["total_value_kop"] == stock_before["total_value_kop"] - 60000
    stock_b = next(p for p in stock_after["products"] if p["sku"] == "B")
    assert stock_b["qty"] == 2
    assert stock_b["value_kop"] == 120000

    # Продажа сверх остатка -> 409, состояние не изменилось
    over = client.post(
        "/api/sales",
        json={
            "product_id": 2,
            "marketplace": "ozon",
            "sale_date": "2026-12-09",
            "qty": 99,
            "unit_price_kop": 100000,
        },
    )
    assert over.status_code == 409
    assert "Недостаточно остатка" in over.json()["detail"]
    assert client.get("/api/summary").json() == after
    assert client.get("/api/stock").json() == stock_after
    assert len(client.get("/api/sales").json()) == 4


def test_add_purchase_recalculates_fifo(client):
    """Поступление задним числом пересчитывает слои FIFO и COGS продажи."""
    response = client.post(
        "/api/purchases",
        json={
            "product_id": 1,
            "purchase_date": "2026-12-02",
            "qty": 1,
            "unit_cost_kop": 90000,
            "doc_no": "DOC-RETRO",
        },
    )
    assert response.status_code == 201
    assert response.json()["total_kop"] == 90000

    detail = client.get("/api/sales/1").json()  # 05.12 A 2 шт
    assert [layer["purchase_date"] for layer in detail["fifo_layers"]] == [
        "2026-12-01",
        "2026-12-02",
    ]
    assert [layer["unit_cost_kop"] for layer in detail["fifo_layers"]] == [80000, 90000]
    assert detail["cogs_kop"] == 170000
    assert detail["net_profit_kop"] == 300000 - 170000 - 55000

    summary = client.get("/api/summary").json()
    assert summary["cogs_kop"] == 390000  # было 400 000
    assert summary["net_profit_kop"] == 171000


def test_add_expense_updates_detail_and_summary(client):
    """POST расхода к продаже пересчитывает детализацию и сводку."""
    response = client.post(
        "/api/sales/1/expenses",
        json={"kind": "ads", "amount_kop": 5000},
    )
    assert response.status_code == 201
    expense = response.json()
    assert expense["sale_id"] == 1
    assert expense["kind"] == "ads"
    assert expense["amount_kop"] == 5000

    detail = client.get("/api/sales/1").json()
    assert detail["expenses_kop"] == 60000
    assert len(detail["expenses"]) == 4
    assert detail["net_profit_kop"] == 300000 - 180000 - 60000

    summary = client.get("/api/summary").json()
    assert summary["expenses_kop"] == 134000
    assert summary["net_profit_kop"] == 156000
    assert summary["expenses_by_kind_kop"]["ads"] == 38000


def test_sale_detail_matches_reference(client):
    """Детализация продажи 05.12: слои FIFO, расходы, прибыль, маржа 21.67%."""
    response = client.get("/api/sales/1")
    assert response.status_code == 200
    detail = response.json()
    assert detail["sale_date"] == "2026-12-05"
    assert detail["marketplace"] == "ozon"
    assert detail["revenue_kop"] == 300000
    assert detail["cogs_kop"] == 180000
    assert detail["gross_profit_kop"] == 120000
    assert detail["expenses_kop"] == 55000
    assert detail["net_profit_kop"] == 65000
    assert detail["margin"] == 21.67
    assert [(l["purchase_date"], l["qty"], l["unit_cost_kop"]) for l in detail["fifo_layers"]] == [
        ("2026-12-01", 1, 80000),
        ("2026-12-03", 1, 100000),
    ]
    assert [e["kind"] for e in detail["expenses"]] == ["commission", "logistics", "ads"]


def test_filters(client):
    """Фильтры списков: период, товар, площадка."""
    sales = client.get("/api/sales?from=2026-12-05&to=2026-12-06").json()
    assert {s["sale_date"] for s in sales} == {"2026-12-05", "2026-12-06"}

    ozon_sales = client.get("/api/sales?marketplace=ozon").json()
    assert len(ozon_sales) == 2
    assert all(s["marketplace"] == "ozon" for s in ozon_sales)

    a_purchases = client.get("/api/purchases?product_id=1").json()
    assert len(a_purchases) == 2

    wb_expenses = client.get("/api/expenses?marketplace=wb").json()
    assert len(wb_expenses) == 3
    assert all(e["marketplace"] == "wb" for e in wb_expenses)


@pytest.mark.parametrize(
    "payload",
    [
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": 1, "unit_cost_kop": 100, "hacker": "x"},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": 0, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": -1, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": 1.5, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": True, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": 1, "unit_cost_kop": -1},
        {"product_id": 1, "purchase_date": "08.12.2026", "qty": 1, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-02-30", "qty": 1, "unit_cost_kop": 100},
        {"product_id": 1, "purchase_date": "2026-12-08", "qty": 1},
    ],
)
def test_purchase_validation_400(client, payload):
    response = client.post("/api/purchases", json=payload)
    assert response.status_code == 400
    assert "detail" in response.json()


@pytest.mark.parametrize(
    "payload",
    [
        {"product_id": 1, "marketplace": "ym", "sale_date": "2026-12-08", "qty": 1, "unit_price_kop": 100},
        {"product_id": 1, "marketplace": "ozon", "sale_date": "2026-12-08", "qty": 1, "unit_price_kop": -5},
        {
            "product_id": 1,
            "marketplace": "ozon",
            "sale_date": "2026-12-08",
            "qty": 1,
            "unit_price_kop": 100,
            "expenses": [{"kind": "tax", "amount_kop": 10}],
        },
    ],
)
def test_sale_validation_400(client, payload):
    response = client.post("/api/sales", json=payload)
    assert response.status_code == 400
    assert "detail" in response.json()


def test_bad_query_params_400(client):
    assert client.get("/api/summary?from=xx").status_code == 400
    assert client.get("/api/stock?as_of=2026-13-40").status_code == 400
    assert client.get("/api/sales?marketplace=ym").status_code == 400


def test_not_found_404(client):
    assert client.get("/api/sales/99999").status_code == 404

    response = client.post(
        "/api/purchases",
        json={"product_id": 99999, "purchase_date": "2026-12-08", "qty": 1, "unit_cost_kop": 100},
    )
    assert response.status_code == 404

    response = client.post("/api/sales/99999/expenses", json={"kind": "ads", "amount_kop": 100})
    assert response.status_code == 404


def test_reset_restores_seed(client, monkeypatch):
    """POST /api/reset возвращает демо-данные; вне dev-окружения — 403."""
    client.post(
        "/api/purchases",
        json={"product_id": 1, "purchase_date": "2026-12-08", "qty": 5, "unit_cost_kop": 100},
    )
    assert client.get("/api/summary").json()["stock_value_kop"] != 280000

    monkeypatch.setenv("APP_ENV", "production")
    forbidden = client.post("/api/reset")
    assert forbidden.status_code == 403
    assert "detail" in forbidden.json()

    monkeypatch.setenv("APP_ENV", "dev")
    response = client.post("/api/reset")
    assert response.status_code == 200
    assert response.json()["counts"]["sales"] == 3
    assert client.get("/api/summary").json()["stock_value_kop"] == 280000
