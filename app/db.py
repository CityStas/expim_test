"""Подключение к SQLite, PRAGMA и применение схемы БД.

Все соединения открываются с включёнными внешними ключами (PRAGMA
foreign_keys = ON — настройка per-connection) и журналом WAL.
Путь к БД по умолчанию — data/expim.db; переопределяется переменной
окружения EXPIM_DB_PATH (используется тестами).
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SCHEMA_PATH = Path(__file__).resolve().parent / "db" / "schema.sql"
DEFAULT_DB_PATH = DATA_DIR / "expim.db"


def get_db_path() -> Path:
    """Путь к файлу БД: EXPIM_DB_PATH, на Vercel — /tmp/expim.db, иначе data/expim.db."""
    override = os.environ.get("EXPIM_DB_PATH")
    if override:
        return Path(override)
    if os.environ.get("VERCEL"):
        # На Vercel файловая система функции доступна на запись только в /tmp.
        return Path("/tmp/expim.db")
    return DEFAULT_DB_PATH


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Открыть соединение с БД и выставить PRAGMA.

    isolation_level=None — автокоммит; транзакции открываются явно
    через transaction() (BEGIN IMMEDIATE ... COMMIT/ROLLBACK).
    """
    path = Path(db_path) if db_path is not None else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI выполняет sync-зависимость и sync-роут
    # в разных потоках threadpool. Соединение принадлежит одному запросу
    # (открывается в get_con и закрывается после ответа), между запросами
    # не разделяется — гонок нет.
    con = sqlite3.connect(path, timeout=5.0, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA busy_timeout = 5000")
    return con


def init_db(con: sqlite3.Connection | None = None, db_path: str | Path | None = None) -> None:
    """Применить app/db/schema.sql (идемпотентно: IF NOT EXISTS)."""
    own = con is None
    if own:
        con = connect(db_path)
    try:
        con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    finally:
        if own:
            con.close()


@contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Явная транзакция: всё или ничего. При ошибке — откат и проброс."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")
