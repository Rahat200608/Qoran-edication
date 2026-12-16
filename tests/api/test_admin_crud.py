"""Этап 11: редактирование, перестановка и удаление в панели администратора."""
from app.db import repositories as repo


def test_edit_set(client, login, conn, rebus_set_id):
    login()
    assert client.get(f"/admin/sets/{rebus_set_id}/edit").status_code == 200
    assert client.post(f"/admin/sets/{rebus_set_id}/edit", data={"title": "x"}).status_code == 422
    response = client.post(f"/admin/sets/{rebus_set_id}/edit",
                           data={"title": "Обновлённый", "description": "Новое описание", "game_type": "truth_or_lie"})
    assert response.status_code == 302
    item = repo.get_set(conn, rebus_set_id)
    assert item["title"] == "Обновлённый" and item["game_type"] == "rebus"  # тип не меняется


def test_edit_question(client, login, conn, rebus_set_id):
    login()
    qid = repo.list_questions(conn, rebus_set_id)[0]["id"]
    assert "100Л" in client.get(f"/admin/questions/{qid}/edit").get_data(as_text=True)
    assert client.post(f"/admin/questions/{qid}/edit", data={"prompt": "X", "correct_answer": "",
                                                              "time_limit": "abc"}).status_code == 422
    client.post(f"/admin/questions/{qid}/edit", data={"prompt": "1000Л", "correct_answer": "тысячал",
                                                       "time_limit": "45", "points": "2000"})
    q = repo.get_question(conn, qid)
    assert (q["prompt"], q["time_limit"], q["points"]) == ("1000Л", 45, 2000)


def test_move_and_delete_question(client, login, conn, truth_set_id):
    login()
    first, second = repo.list_questions(conn, truth_set_id)[:2]
    client.post(f"/admin/questions/{first['id']}/move", data={"direction": "down"})
    assert repo.list_questions(conn, truth_set_id)[0]["id"] == second["id"]
    client.post(f"/admin/questions/{first['id']}/delete")
    assert repo.get_question(conn, first["id"]) is None
    assert len(repo.list_questions(conn, truth_set_id)) == 5


def test_delete_set_cascades(client, login, conn, rebus_set_id):
    login()
    client.post(f"/admin/sets/{rebus_set_id}/delete")
    assert repo.get_set(conn, rebus_set_id) is None
    assert conn.execute("SELECT COUNT(*) FROM questions WHERE set_id = ?", (rebus_set_id,)).fetchone()[0] == 0


def test_not_found_pages(client, login):
    login()
    assert client.get("/admin/sets/9999").status_code == 404
    assert client.get("/admin/questions/9999/edit").status_code == 404
    assert client.get("/admin/rooms/9999/host").status_code == 404
    assert client.get("/no-such-page").status_code == 404
    assert client.get("/api/v1/no-such").get_json()["ok"] is False


def test_play_and_rooms_pages(client, login):
    assert client.get("/play/123456").status_code == 200
    assert client.get("/play/abc").status_code == 302
    login()
    # страницы «Игры» и «Наборы» удалены; создание игры (POST /admin/rooms) осталось
    assert client.get("/admin/rooms").status_code == 405
    assert client.get("/admin/sets").status_code == 404
    assert client.post("/admin/rooms", data={"set_id": "abc"}).status_code == 302


def test_security_headers(client):
    headers = client.get("/").headers
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["X-Frame-Options"] == "DENY"
