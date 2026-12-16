"""Проверка, на какой СУБД идут тесты (ECOQUEST_TEST_DB=postgres — PostgreSQL)."""
import os

from app.db import is_postgres


def test_backend_matches_environment(conn):
    assert is_postgres(conn) == (os.environ.get("ECOQUEST_TEST_DB") == "postgres")


def test_returning_ids_and_rows(conn, admin_id):
    from app.db import repositories as repo
    set_id = repo.create_set(conn, admin_id, "Проверка", None, "rebus")
    row = conn.execute("SELECT id, title FROM question_sets WHERE id = ?", (set_id,)).fetchone()
    assert row["id"] == row[0] == set_id and row["title"] == "Проверка"
