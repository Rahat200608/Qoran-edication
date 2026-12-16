"""Общие фикстуры тестов EDU QUEST."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from app.db import connect  # noqa: E402


# ECOQUEST_TEST_DB=postgres — прогнать все тесты на настоящем PostgreSQL (встроенный сервер pgserver)
USE_POSTGRES = os.environ.get("ECOQUEST_TEST_DB") == "postgres"


@pytest.fixture(scope="session")
def pg_url(tmp_path_factory):
    import pgserver
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata")), cleanup_mode="stop")
    yield server.get_uri()
    from app.db import close_pools
    close_pools()


@pytest.fixture
def database(request, tmp_path):
    """Путь к временной SQLite или адрес чистой схемы PostgreSQL для каждого теста."""
    if not USE_POSTGRES:
        return str(tmp_path / "test.db")
    import psycopg
    url = request.getfixturevalue("pg_url")
    with psycopg.connect(url, autocommit=True) as raw:
        raw.execute("DROP SCHEMA public CASCADE")
        raw.execute("CREATE SCHEMA public")
    return url


@pytest.fixture
def app(database, tmp_path):
    """Приложение с отдельной чистой БД на каждый тест."""
    application = create_app("testing", {"DATABASE": database,
                                          "UPLOAD_FOLDER": str(tmp_path / "uploads")})
    yield application
    from app.game.state import game_manager
    game_manager.reset()


@pytest.fixture
def conn(app):
    connection = connect(app.config["DATABASE"])
    yield connection
    connection.close()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def admin_id(conn):
    return conn.execute("SELECT id FROM admins WHERE username = 'admin'").fetchone()["id"]


@pytest.fixture
def login(client):
    """Выполняет вход администратора в тестовом клиенте."""
    def _login(username: str = "admin", password: str = "admin12345"):
        return client.post("/admin/login", data={"username": username, "password": password})
    return _login


@pytest.fixture
def rebus_set_id(conn, admin_id):
    return conn.execute(
        "SELECT id FROM question_sets WHERE owner_id = ? AND game_type = 'rebus' ORDER BY id", (admin_id,)
    ).fetchone()["id"]


@pytest.fixture
def quiz_set_id(conn, admin_id):
    return conn.execute(
        "SELECT id FROM question_sets WHERE owner_id = ? AND game_type = 'quiz' ORDER BY id", (admin_id,)
    ).fetchone()["id"]
