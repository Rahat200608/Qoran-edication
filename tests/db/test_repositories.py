"""Тесты слоя данных и ограничений схемы."""
import pytest

from app.db import IntegrityError, migrate
from app.db import repositories as repo


def test_migrations_applied_once(app, conn):
    assert migrate(conn, app.config["MIGRATIONS_DIR"]) == []
    versions = [r["version"] for r in conn.execute("SELECT version FROM schema_migrations")]
    assert "001_init.sql" in versions


def test_admin_and_demo_sets_seeded(conn, admin_id):
    sets = repo.list_sets(conn, admin_id)
    assert {s["game_type"] for s in sets} == {"rebus", "quiz", "reading"}
    assert [t["title"] for t in repo.list_topics(conn)] == ["Куран", "Фикх", "Акыйда"]
    # в каждой теме — ребус (4 вопроса), тест (5 вопросов) и «Тез окуу» (в Куране 2 текста, в других — 1)
    assert sorted((s["topic_id"], s["game_type"], s["question_count"]) for s in sets) == [
        (t, g, n) for t in (1, 2, 3) for g, n in (("quiz", 5), ("reading", 2 if t == 1 else 1), ("rebus", 4))]


def test_password_is_hashed(conn):
    row = conn.execute("SELECT password_hash FROM admins WHERE username = 'admin'").fetchone()
    assert row["password_hash"] != "admin12345"
    assert row["password_hash"].startswith(("scrypt:", "pbkdf2:"))


def test_public_admin_query_hides_hash(conn, admin_id):
    assert "password_hash" not in repo.get_admin(conn, admin_id)


def test_foreign_keys_enforced(conn):
    with pytest.raises(IntegrityError):
        repo.create_room(conn, 99999, 99999, "123456")


def test_check_constraints(conn, rebus_set_id):
    with pytest.raises(IntegrityError):
        repo.create_question(conn, rebus_set_id, {"prompt": "x", "correct_answer": "y", "time_limit": 1})
    with pytest.raises(IntegrityError):
        conn.execute("INSERT INTO question_sets (owner_id, title, game_type) VALUES (1, 't', 'chess')")


def test_active_pin_unique_but_reusable_after_finish(conn, admin_id, rebus_set_id):
    room_id = repo.create_room(conn, rebus_set_id, admin_id, "111111")
    with pytest.raises(IntegrityError):
        repo.create_room(conn, rebus_set_id, admin_id, "111111")
    repo.set_room_status(conn, room_id, "finished")
    assert repo.create_room(conn, rebus_set_id, admin_id, "111111")


def test_question_delete_and_move_keep_positions(conn, rebus_set_id):
    questions = repo.list_questions(conn, rebus_set_id)
    assert repo.move_question(conn, questions[0]["id"], +1)
    moved = repo.list_questions(conn, rebus_set_id)
    assert moved[0]["id"] == questions[1]["id"] and moved[1]["id"] == questions[0]["id"]
    assert not repo.move_question(conn, moved[0]["id"], -1)
    repo.delete_question(conn, moved[2]["id"])
    positions = [q["position"] for q in repo.list_questions(conn, rebus_set_id)]
    assert positions == list(range(1, len(positions) + 1))


def test_record_answer_is_transactional_and_unique(conn, admin_id, rebus_set_id):
    room_id = repo.create_room(conn, rebus_set_id, admin_id, "222222")
    pid = repo.create_player(conn, room_id, "Аня", "a" * 32, "🦊")
    qid = repo.list_questions(conn, rebus_set_id)[0]["id"]
    assert repo.record_answer(conn, pid, qid, answer_text="стол", answer_option=None,
                              is_correct=True, response_time_ms=1500, points=900)
    assert not repo.record_answer(conn, pid, qid, answer_text="стол", answer_option=None,
                                  is_correct=True, response_time_ms=100, points=999)
    player = repo.get_player(conn, pid)
    assert (player["total_score"], player["total_time_ms"], player["correct_count"]) == (900, 1500, 1)


def test_leaderboard_ranks_with_ties(conn, admin_id, rebus_set_id):
    room_id = repo.create_room(conn, rebus_set_id, admin_id, "333333")
    a = repo.create_player(conn, room_id, "A", "1" * 32, "")
    b = repo.create_player(conn, room_id, "B", "2" * 32, "")
    c = repo.create_player(conn, room_id, "C", "3" * 32, "")
    conn.execute("UPDATE players SET total_score = 500, total_time_ms = 100 WHERE id IN (?, ?)", (a, b))
    conn.execute("UPDATE players SET total_score = 900 WHERE id = ?", (c,))
    conn.commit()
    board = repo.leaderboard(conn, room_id)
    assert [(r["nickname"], r["rank"]) for r in board] == [("C", 1), ("A", 2), ("B", 2)]


def test_sql_injection_is_stored_as_text(conn, admin_id, rebus_set_id):
    room_id = repo.create_room(conn, rebus_set_id, admin_id, "444444")
    nasty = "x'); DROP TABLE players;--"[:20]
    repo.create_player(conn, room_id, nasty, "4" * 32, "")
    assert repo.nickname_taken(conn, room_id, nasty)
    assert conn.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 1
