"""Точка запуска приложения: слушает порт из переменной окружения PORT.

Используется для локального запуска и для хостинга, где порт задаётся через PORT:
    python run.py
По умолчанию порт 8000, хост 0.0.0.0 (доступно с других машин/через прокси).
"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
