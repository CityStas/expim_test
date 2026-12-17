"""EXPIM API: FastAPI-приложение, роуты /api/*, раздача статики.

Роуты тонкие: валидация — Pydantic-схемы (app/schemas.py), бизнес-логика —
app/services/*. Ошибки: 400 — валидация, 404 — объект не найден,
409 — недостаточно остатка, 500 — generic без трейсбеков клиенту.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.db import connect, init_db
from app.schemas import (
    ExpenseCreate,
    Marketplace,
    PurchaseCreate,
    SaleCreate,
    validate_date_str,
)
from app.seed import ensure_seeded, reset_database
from app.services import operations, reports
from app.services.fifo import InsufficientStockError
from app.services.operations import NotFoundError

logger = logging.getLogger("expim")

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Гарантировать наличие схемы БД при старте и наполнить пустую БД демо-данными.

    Автозагрузка демо-данных отключается переменной окружения EXPIM_AUTO_SEED=0.
    """
    init_db()
    if os.environ.get("EXPIM_AUTO_SEED", "1") != "0":
        con = connect()
        try:
            if ensure_seeded(con):
                logger.info("Пустая БД: демо-данные загружены автоматически")
        finally:
            con.close()
    yield


app = FastAPI(title="EXPIM API", version="0.1.0", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Обработчики ошибок: единый формат {"detail": "..."} без трейсбеков
# ---------------------------------------------------------------------------


def _format_validation_errors(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = [str(x) for x in err.get("loc", ()) if x not in ("body", "query", "path")]
        field = ".".join(loc) if loc else "запрос"
        parts.append(f"{field}: {err.get('msg', 'некорректное значение')}")
    return "Ошибка валидации: " + "; ".join(parts)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"detail": _format_validation_errors(exc)},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Необработанная ошибка при %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Внутренняя ошибка сервера"},
    )


# ---------------------------------------------------------------------------
# Зависимости и валидаторы query-параметров
# ---------------------------------------------------------------------------


def get_con() -> Iterator[sqlite3.Connection]:
    con = connect()
    try:
        yield con
    finally:
        con.close()


def _check_date(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    try:
        return validate_date_str(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Параметр {name}: {exc}",
        ) from exc


def _check_period(date_from: str | None, date_to: str | None) -> None:
    _check_date(date_from, "from")
    _check_date(date_to, "to")


# ---------------------------------------------------------------------------
# Служебные
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/reset")
def reset(con: sqlite3.Connection = Depends(get_con)) -> dict[str, object]:
    """Пересоздать БД из data/seed.json. Разрешено только при APP_ENV=dev."""
    if os.environ.get("APP_ENV", "dev") != "dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Сброс данных доступен только при APP_ENV=dev",
        )
    counts = reset_database(con)
    return {"status": "ok", "counts": counts}


# ---------------------------------------------------------------------------
# Справочник товаров
# ---------------------------------------------------------------------------


@app.get("/api/products")
def products(con: sqlite3.Connection = Depends(get_con)) -> list[dict]:
    return reports.list_products(con)


# ---------------------------------------------------------------------------
# Поступления
# ---------------------------------------------------------------------------


@app.get("/api/purchases")
def purchases_list(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    product_id: int | None = Query(default=None, gt=0),
    con: sqlite3.Connection = Depends(get_con),
) -> list[dict]:
    _check_period(date_from, date_to)
    return reports.list_purchases(con, date_from, date_to, product_id)


@app.post("/api/purchases", status_code=status.HTTP_201_CREATED)
def purchases_create(
    payload: PurchaseCreate,
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    try:
        return operations.create_purchase(con, payload)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InsufficientStockError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Продажи и расходы
# ---------------------------------------------------------------------------


@app.get("/api/sales")
def sales_list(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    product_id: int | None = Query(default=None, gt=0),
    marketplace: Marketplace | None = Query(default=None),
    con: sqlite3.Connection = Depends(get_con),
) -> list[dict]:
    _check_period(date_from, date_to)
    return reports.list_sales(con, date_from, date_to, product_id, marketplace)


@app.post("/api/sales", status_code=status.HTTP_201_CREATED)
def sales_create(
    payload: SaleCreate,
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    try:
        sale_id = operations.create_sale(con, payload)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InsufficientStockError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    detail = reports.sale_detail(con, sale_id)
    if detail is None:  # защита от гонки: только что созданная продажа исчезла
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Продажа не найдена")
    return detail


@app.get("/api/sales/{sale_id}")
def sales_detail(
    sale_id: int,
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    detail = reports.sale_detail(con, sale_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Продажа не найдена")
    return detail


@app.get("/api/expenses")
def expenses_list(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    product_id: int | None = Query(default=None, gt=0),
    marketplace: Marketplace | None = Query(default=None),
    con: sqlite3.Connection = Depends(get_con),
) -> list[dict]:
    _check_period(date_from, date_to)
    return reports.list_expenses(con, date_from, date_to, product_id, marketplace)


@app.post("/api/sales/{sale_id}/expenses", status_code=status.HTTP_201_CREATED)
def sale_expense_create(
    sale_id: int,
    payload: ExpenseCreate,
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    try:
        return operations.add_expense(con, sale_id, payload.kind, payload.amount_kop)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Отчётность
# ---------------------------------------------------------------------------


@app.get("/api/summary")
def summary(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    _check_period(date_from, date_to)
    return reports.summary(con, date_from, date_to)


@app.get("/api/by-product")
def by_product(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    con: sqlite3.Connection = Depends(get_con),
) -> list[dict]:
    _check_period(date_from, date_to)
    return reports.by_product(con, date_from, date_to)


@app.get("/api/by-marketplace")
def by_marketplace(
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    con: sqlite3.Connection = Depends(get_con),
) -> list[dict]:
    _check_period(date_from, date_to)
    return reports.by_marketplace(con, date_from, date_to)


@app.get("/api/stock")
def stock(
    as_of: str | None = Query(default=None),
    con: sqlite3.Connection = Depends(get_con),
) -> dict:
    _check_date(as_of, "as_of")
    return reports.stock(con, as_of)


# ---------------------------------------------------------------------------
# Статика (монтируется последней, чтобы не перекрывать /api/*)
# ---------------------------------------------------------------------------

app.mount(
    "/",
    StaticFiles(directory=str(STATIC_DIR), html=True, check_dir=False),
    name="static",
)
