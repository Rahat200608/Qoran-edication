"""Управление историей: очистка игр и статистики, защита активных комнат и вопросов."""
import pytest

from app.db import repositories as repo
from app.auth import hash_password


def _room(conn, admin_id, set_id, status, pin, players=1, finished_at=None):
    room_id = repo.create_room(conn, set_id, admin_id, pin)
    conn.execute("UPDATE rooms SET status = ?, finished_at = ? WHERE id = ?", (status, finished_at, room_id))
    conn.commit()
    qid = repo.list_questions(conn, set_id)[0]["id"]
    for i in range(players):
        pid = repo.create_player(conn, room_id, f"P{pin}{i}", f"{pin}{i}".ljust(32, "x"), "")
        repo.record_answer(conn, pid, qid, answer_text="x", answer_option=None, is_correct=False,
                           response_time_ms=100, points=0)
    return room_id


@pytest.fixture
def data(conn, admin_id, rebus_set_id, login):
    login()
    return {
        "finished": _room(conn, admin_id, rebus_set_id, "finished", "100001", 2),
        "aborted": _room(conn, admin_id, rebus_set_id, "aborted", "100002", 1),
        "old": _room(conn, admin_id, rebus_set_id, "finished", "100003", 1, "2020-01-01 10:00:00"),
        "lobby": _room(conn, admin_id, rebus_set_id, "lobby", "100004", 1),
        "running": _room(conn, admin_id, rebus_set_id, "running", "100005", 1),
    }


def counts(conn):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("admins", "topics", "question_sets", "questions", "rooms", "players", "player_answers")}


def test_history_page(client, data):
    page = client.get("/admin/history").get_data(as_text=True)
    assert "Оюндардын тарыхын тазалоо" in page and "Маалыматты толук тазалоо" in page
    assert "data-confirm-items" in page  # описание удаляемого для окна подтверждения
    # в истории — только завершённые соревнования (2 из 5), со ссылкой на подробные результаты
    assert page.count("Толук жыйынтык") == 2
    for key in ("finished", "old"):
        assert f"/admin/rooms/{data[key]}/results" in page
    for key in ("aborted", "lobby", "running"):
        assert f"/admin/rooms/{data[key]}/results" not in page


def test_clear_games_keeps_active_and_content(client, conn, data):
    before = counts(conn)
    client.post("/admin/history/clear-games")
    after = counts(conn)
    statuses = sorted(r["status"] for r in conn.execute("SELECT status FROM rooms"))
    assert statuses == ["lobby", "running"]
    assert after["players"] == 2 and after["player_answers"] == 2
    for table in ("admins", "question_sets", "questions"):
        assert after[table] == before[table]


def test_clear_participant_stats_keeps_rooms(client, conn, data):
    client.post("/admin/history/clear-stats")
    assert counts(conn)["rooms"] == 5
    left = {r["room_id"] for r in conn.execute("SELECT room_id FROM players")}
    assert left == {data["lobby"], data["running"]}


def test_delete_old_records(client, conn, data):
    client.post("/admin/history/delete-old", data={"days": "30"})
    ids = {r["id"] for r in conn.execute("SELECT id FROM rooms")}
    assert data["old"] not in ids and data["finished"] in ids and data["aborted"] in ids
    response = client.post("/admin/history/delete-old", data={"days": "3"}, follow_redirects=True)
    assert "Мөөнөттү тандаңыз" in response.get_data(as_text=True)


def test_full_cleanup_requires_confirmation_word(client, conn, data):
    client.post("/admin/history/full-cleanup", data={"confirm_word": "да"})
    assert counts(conn)["rooms"] == 5
    client.post("/admin/history/full-cleanup", data={"confirm_word": "өчүрүү"})
    after = counts(conn)
    assert after["rooms"] == 2 and after["admins"] == 1 and after["questions"] == 27


def test_cannot_delete_active_room(client, conn, data):
    for key in ("lobby", "running"):
        response = client.post(f"/admin/rooms/{data[key]}/delete", follow_redirects=True)
        assert "Жүрүп жаткан оюнду өчүрүүгө болбойт" in response.get_data(as_text=True)
        assert repo.get_room(conn, data[key]) is not None
    client.post(f"/admin/rooms/{data['finished']}/delete")
    assert repo.get_room(conn, data["finished"]) is None
    assert conn.execute("SELECT COUNT(*) FROM players WHERE room_id = ?", (data["finished"],)).fetchone()[0] == 0


def test_active_room_protected_in_sql_layer(conn, data):
    assert repo.delete_inactive_room(conn, data["running"]) is False
    assert repo.get_room(conn, data["running"]) is not None


def test_other_admin_history_untouched(app, conn, data, rebus_set_id):
    repo.create_admin(conn, "teacher2", hash_password("password123"))
    other = app.test_client()
    other.post("/admin/login", data={"username": "teacher2", "password": "password123"})
    other.post("/admin/history/clear-games")
    other.post("/admin/history/full-cleanup", data={"confirm_word": "УДАЛИТЬ"})
    assert counts(conn)["rooms"] == 5
    assert other.post(f"/admin/rooms/{data['finished']}/delete").status_code == 403


def test_history_requires_login(app, data):
    anonymous = app.test_client()
    assert anonymous.post("/admin/history/clear-games").status_code == 302
    assert anonymous.get("/admin/history").status_code == 302
