"""Этапы 9–10: рейтинг для администратора и итоговые результаты."""
from app.helpers import leaderboard_csv

from .helpers import create_room, host_client, join_player


def finished_game(app, client, conn, set_id):
    room = create_room(client, conn, set_id)
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Альфа")
    b = join_player(app, room["pin"], "-Бета")
    host.emit("start_game")
    q = a.wait_for("question_started")
    a.emit("submit_answer", {"question_id": q["question"]["id"], "answer": "стол"})
    b.emit("submit_answer", {"question_id": q["question"]["id"], "answer": "стул"})
    host.wait_for("question_ended")
    host.emit("finish_game")
    host.wait_for("game_finished")
    return room, a


def test_results_page_and_csv(app, client, conn, rebus_set_id):
    room, _ = finished_game(app, client, conn, rebus_set_id)
    page = client.get(f"/admin/rooms/{room['id']}/results").get_data(as_text=True)
    assert "Альфа" in page and "Статистика по вопросам" in page and "100Л" in page
    assert client.get(f"/admin/rooms/{room['id']}/host").status_code == 302  # завершена → итоги

    response = client.get(f"/admin/rooms/{room['id']}/results.csv")
    assert response.status_code == 200 and response.mimetype == "text/csv"
    text = response.get_data(as_text=True)
    assert text.startswith("﻿Место;Никнейм")
    assert "1;Альфа;1;1;" in text  # игра завершена после 1-го вопроса
    assert "'-Бета" in text  # защита от CSV-инъекции


def test_admin_leaderboard_api(app, client, conn, rebus_set_id):
    room, _ = finished_game(app, client, conn, rebus_set_id)
    data = client.get(f"/api/v1/admin/rooms/{room['id']}/leaderboard").get_json()["data"]
    assert [r["nickname"] for r in data["leaderboard"]] == ["Альфа", "-Бета"]
    anonymous = app.test_client().get(f"/api/v1/admin/rooms/{room['id']}/leaderboard")
    assert anonymous.status_code == 401


def test_player_final_results_api(app, client, conn, rebus_set_id):
    room, alpha = finished_game(app, client, conn, rebus_set_id)
    data = app.test_client().get("/api/v1/me", headers={"X-Player-Token": alpha.token}).get_json()["data"]
    assert data["room"]["status"] == "finished"
    assert data["standing"]["rank"] == 1 and data["answers"][0]["is_correct"] == 1
    assert app.test_client().get("/api/v1/me", headers={"X-Player-Token": "x"}).status_code == 404


def test_dashboard_without_stats_and_history_lists_competition(app, client, conn, rebus_set_id):
    room, _ = finished_game(app, client, conn, rebus_set_id)
    dashboard = client.get("/admin/").get_data(as_text=True)
    for removed in ("игр проведено", "активных комнат", "участников всего", "Последние игры"):
        assert removed not in dashboard
    assert "Числовые ребусы" in dashboard and "Запустить игру" in dashboard

    history = client.get("/admin/history").get_data(as_text=True)
    assert "Числовые ребусы" in history and "Эко-ребусы" in history
    assert "Победитель" in history and "Альфа" in history and "Итоговый рейтинг" in history
    assert "2 участника" in history and "1 вопрос" in history
    assert f"/admin/rooms/{room['id']}/results" in history


def test_navigation(app, client, login):
    login()
    page = client.get("/admin/").get_data(as_text=True)
    nav = page[page.index('aria-label="Меню администратора"'):page.index("</nav>")]
    assert "Панель" in nav and "История" in nav and "Выйти" in nav
    assert "Наборы" not in nav and "Игры" not in nav
    participant = app.test_client()
    for url in ("/", "/join", "/play/123456"):
        assert "Войти в игру" not in participant.get(url).get_data(as_text=True)
    # у вошедшего ведущего страницы участника тоже без меню ведущего
    assert 'aria-label="Меню администратора"' not in client.get("/join").get_data(as_text=True)


def test_csv_formula_escaping():
    text = leaderboard_csv([{"rank": 1, "nickname": "=1+1", "correct_count": 0, "total_score": 0,
                             "total_time_ms": 1500}], 3)
    assert "'=1+1" in text and "1,5" in text
