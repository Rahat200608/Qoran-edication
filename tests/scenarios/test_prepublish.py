"""Сквозная проверка перед публикацией (13 пунктов из задания), на той СУБД, на которой идут тесты.

«Перезапуск Flask» = новое приложение create_app на той же базе + сброс всего состояния в памяти.
Внешнее хранилище изображений — имитация Cloudinary: файлы живут вне сервера и выдаются по https-ссылке.
"""
import io
import time

import pytest

from app import create_app
from app.db import repositories as repo
from app.game.state import game_manager
from tests.api.test_cloudinary import FakeUploader
from tests.sockets.helpers import Client, create_room, host_client, join_player

PNG1 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PNG2 = b"\xff\xd8\xff\xe0" + b"\x02" * 64


@pytest.fixture
def cloud(monkeypatch):
    from app import helpers
    fake = FakeUploader()
    monkeypatch.setattr(helpers, "_cloudinary", lambda _config: fake)
    return fake


def boot(database, tmp_path):
    """Запуск (или перезапуск) сервера: всё, что было в памяти, пропадает."""
    game_manager.reset()
    return create_app("testing", {"DATABASE": database, "UPLOAD_FOLDER": str(tmp_path / "uploads"),
                                  "CLOUDINARY_URL": "cloudinary://key:secret@demo",
                                  # вопрос 10 с → 2 с: запас, чтобы на загруженной машине ответы успевали
                                  "GAME_TIME_SCALE": 0.2})


def admin_client(app):
    client = app.test_client()
    client.post("/admin/login", data={"username": "admin", "password": "admin12345"})
    return client


def fetch_external(cloud, url):
    """«Открыть ссылку в браузере»: файл выдаёт внешнее хранилище, а не наш сервер."""
    assert url.startswith("https://res.cloudinary.com/")
    public_id = url.split("/image/upload/", 1)[1].split("/", 1)[1].rsplit(".", 1)[0]
    return cloud.uploaded[public_id]


def snapshot(conn, set_id):
    return [(q["prompt"], q["image_url"], q["image_public_id"]) for q in repo.list_questions(conn, set_id)]


def test_prepublish_checklist(database, tmp_path, cloud):
    app = boot(database, tmp_path)
    client = admin_client(app)

    # 1. Создать новую игру
    response = client.post("/admin/sets/new", data={"title": "Лес и его жители", "game_type": "rebus", "topic_id": "1"})
    set_id = int(response.headers["Location"].rstrip("/").split("/")[-1])
    # 2–4. Несколько вопросов, у двух — изображения; всё сохранено
    for prompt, answer, image in [("ЛИ100К", "листок", PNG1), ("БЕ3А", "береза", PNG2),
                                  ("100Л", "стол", None), ("40А", "сорока", None)]:
        form = {"prompt": prompt, "correct_answer": answer, "time_limit": 10, "points": 1000}
        if image:
            form["image"] = (io.BytesIO(image), "photo.png" if image is PNG1 else "photo.jpg")
        assert client.post(f"/admin/sets/{set_id}/questions", data=form,
                           content_type="multipart/form-data").status_code == 302
    with app.app_context():
        from app.db import connect
        conn = connect(database)
        saved = snapshot(conn, set_id)
        conn.close()
    assert len(saved) == 4 and sum(1 for _p, url, pid in saved if url and pid) == 2

    # 5–6. Перезапуск Flask: игра и изображения на месте, файлы открываются по внешним ссылкам
    app = boot(database, tmp_path)
    client = admin_client(app)
    from app.db import connect
    conn = connect(database)
    try:
        assert snapshot(conn, set_id) == saved
        page = client.get(f"/admin/sets/{set_id}").get_data(as_text=True)
        for _p, url, _pid in saved:
            if url:
                assert url in page
        images = [url for _p, url, _pid in saved if url]
        assert [fetch_external(cloud, u) for u in images] == [PNG1, PNG2]   # 12. внешние ссылки

        # 7–9. Комната, несколько участников, соревнование (с перезапуском посреди игры — пункт 13)
        room = create_room(client, conn, set_id, mode="auto", advance_delay=2)
        host = host_client(app, client, room)
        people = [join_player(app, room["pin"], name) for name in ("Аня", "Борис", "Вика")]
        host.emit("start_game")
        q1 = people[0].wait_for("question_started")["question"]
        people[0].emit("submit_answer", {"question_id": q1["id"], "answer": "листок"})
        people[1].emit("submit_answer", {"question_id": q1["id"], "answer": "не знаю"})
        people[0].wait_for("answer_accepted")
        people[1].wait_for("answer_accepted")
        before_restart = {r["id"]: r["total_score"] for r in repo.leaderboard(conn, room["id"])}
        assert before_restart[people[0].player_id] > 0
    finally:
        conn.close()

    # 13. Перезапуск сервера посреди вопроса: продолжение без двойного начисления
    for c in (host, *people):
        c.disconnect()
    app = boot(database, tmp_path)
    client = admin_client(app)
    conn = connect(database)
    try:
        again = []
        for old in people:
            c = Client(app)
            c.player_id = old.player_id
            c.emit("player_join", {"pin": room["pin"], "token": old.token})
            assert c.wait_for("joined")["state"]["recovered"] is True
            again.append(c)
        again[2].emit("submit_answer", {"question_id": q1["id"], "answer": "листок"})  # поздно: вопрос закрыт
        host = host_client(app, client, room)
        assert host.last("host_state")["recovered"] is True
        time.sleep(0.3)
        assert again[0].all("question_started") == []  # автопереход не сработал сам
        assert {r["id"]: r["total_score"] for r in repo.leaderboard(conn, room["id"])} == before_restart

        host.emit("next_question")
        for index, answer in ((1, "береза"), (2, "стол"), (3, "сорока")):
            q = again[0].wait_for("question_started", count=index, timeout=5)["question"]
            for c in again:
                c.emit("submit_answer", {"question_id": q["id"], "answer": answer})
            for c in again:
                c.wait_for("answer_accepted", count=index)
        board = host.wait_for("game_finished", timeout=5)["leaderboard"]
        # 10. Результаты в базе: итог участника = сумме баллов за его ответы, по одному ответу на вопрос
        rows = conn.execute(
            "SELECT p.id, p.total_score, COUNT(a.id) AS n, COALESCE(SUM(a.points_awarded), 0) AS s "
            "FROM players p LEFT JOIN player_answers a ON a.player_id = p.id "
            "WHERE p.room_id = ? GROUP BY p.id, p.total_score", (room["id"],)).fetchall()
        for r in rows:
            assert r["total_score"] == r["s"]
        answers = {r["id"]: r["n"] for r in rows}
        assert answers == {people[0].player_id: 4, people[1].player_id: 4, people[2].player_id: 3}
        assert repo.get_room(conn, room["id"])["status"] == "finished"
        final = {r["nickname"]: r["total_score"] for r in board}
    finally:
        conn.close()

    # 11. Перезапуск после игры: завершённая игра, история и изображения сохранились
    app = boot(database, tmp_path)
    client = admin_client(app)
    conn = connect(database)
    try:
        assert repo.get_room(conn, room["id"])["status"] == "finished"
        assert {r["nickname"]: r["total_score"] for r in repo.leaderboard(conn, room["id"])} == final
        assert client.get(f"/admin/rooms/{room['id']}/results").status_code == 200
        assert "Лес и его жители" in client.get("/admin/history").get_data(as_text=True)
        assert snapshot(conn, set_id) == saved
    finally:
        conn.close()
