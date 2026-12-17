"""Общие фикстуры тестов: изолированная БД на tmp_path + сид из data/seed.json."""

from __future__ import annotations

import sqlite3
from typing import Iterator

import pytest

from app.db import connect, init_db
from app.seed import seed_database


@pytest.fixture
def db_path(tmp_path, monkeypatch) -> str:
    """Перенаправить приложение на временную БД (EXPIM_DB_PATH)."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("EXPIM_DB_PATH", str(path))
    return str(path)


@pytest.fixture
def empty_con(db_path: str) -> Iterator[sqlite3.Connection]:
    """Соединение с пустой БД (схема применена, данных нет)."""
    con = connect(db_path)
    init_db(con)
    try:
        yield con
    finally:
        con.close()


@pytest.fixture
def con(empty_con: sqlite3.Connection) -> sqlite3.Connection:
    """Соединение с БД, заполненной демо-данными из data/seed.json."""
    seed_database(empty_con)
    return empty_con


@pytest.fixture
def client(db_path: str) -> Iterator:
    """TestClient FastAPI на изолированной БД с загруженным сидом."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        response = test_client.post("/api/reset")
        assert response.status_code == 200
        yield test_client
