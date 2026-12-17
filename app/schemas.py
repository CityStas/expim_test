"""Pydantic-схемы входа API.

Валидация на границе: extra="forbid" (неизвестные поля отвергаются),
qty > 0, *_kop >= 0 (только int — StrictInt, без float/bool/строк),
даты строго 'YYYY-MM-DD', marketplace и kind — из фиксированных enum.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt

Marketplace = Literal["ozon", "wb"]
ExpenseKind = Literal["commission", "logistics", "ads", "other"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_date_str(value: str) -> str:
    """Проверить, что строка — реальная календарная дата 'YYYY-MM-DD'."""
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise ValueError("дата должна быть в формате YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("некорректная календарная дата") from exc
    return value


DateStr = Annotated[str, AfterValidator(validate_date_str)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpenseItem(StrictModel):
    kind: ExpenseKind
    amount_kop: StrictInt = Field(ge=0)


class PurchaseCreate(StrictModel):
    product_id: StrictInt = Field(gt=0)
    purchase_date: DateStr
    qty: StrictInt = Field(gt=0)
    unit_cost_kop: StrictInt = Field(ge=0)
    doc_no: str | None = Field(default=None, max_length=128)


class SaleCreate(StrictModel):
    product_id: StrictInt = Field(gt=0)
    marketplace: Marketplace
    sale_date: DateStr
    qty: StrictInt = Field(gt=0)
    unit_price_kop: StrictInt = Field(ge=0)
    expenses: list[ExpenseItem] = Field(default_factory=list, max_length=50)


class ExpenseCreate(StrictModel):
    kind: ExpenseKind
    amount_kop: StrictInt = Field(ge=0)
