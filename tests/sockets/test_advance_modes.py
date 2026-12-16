"""Настройки игры: баллы и режим перехода между вопросами (автоматический / ручной)."""
import time

from app.db import repositories as repo

from .helpers import Client, create_room, host_client, join_player


def players(app, room, *names):
    return [join_player(app, room["pin"], name) for name in names]


# ---------------------------------------------------------------- настройки комнаты
def test_new_room_defaults_to_auto(client, login, conn, rebus_set_id):
    login()
    response = client.post("/admin/rooms", data={"set_id": rebus_set_id})
    room_id = int(response.headers["Location"].split("/rooms/")[1].split("/")[0])
    room = repo.get_room(conn, room_id)
    assert (room["advance_mode"], room["advance_delay"], room["base_points"],
            room["speed_bonus_enabled"], room["speed_bonus_max"]) == ("auto", 3, 500, 1, 500)
    page = client.get(f"/admin/rooms/{room_id}/host").get_data(as_text=True)
    assert "Суроодон суроого өтүү" in page and "Ылдамдык бонусу" in page


def test_settings_saved_validated_and_locked_after_start(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="auto", base_points=300,
                       speed_bonus_enabled="", speed_bonus_max=200, advance_delay=5)
    saved = repo.get_room(conn, room["id"])
    assert (saved["base_points"], saved["speed_bonus_enabled"], saved["speed_bonus_max"],
            saved["advance_delay"]) == (300, 0, 200, 5)
    bad = client.post(f"/admin/rooms/{room['id']}/settings",
                      data={"base_points": "-1", "advance_mode": "turbo", "advance_delay": "60"},
                      follow_redirects=True).get_data(as_text=True)
    assert "Жөндөөлөрдү текшериңиз" in bad and repo.get_room(conn, room["id"])["base_points"] == 300

    host = host_client(app, client, room)
    players(app, room, "Аня")
    host.emit("start_game")
    host.wait_for("question_started")
    locked = client.post(f"/admin/rooms/{room['id']}/settings",
                         data={"base_points": 999, "advance_mode": "manual", "advance_delay": 3},
                         follow_redirects=True).get_data(as_text=True)
    assert "жөндөөлөрдү өзгөртүүгө болбойт" in locked
    assert repo.get_room(conn, room["id"])["base_points"] == 300


def test_settings_require_owner(app, conn, rebus_set_id, client):
    room = create_room(client, conn, rebus_set_id)
    anonymous = app.test_client()
    assert anonymous.post(f"/admin/rooms/{room['id']}/settings", data={}).status_code == 302


# ---------------------------------------------------------------- начисление баллов
def test_points_use_room_settings(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, base_points=300, speed_bonus_enabled="", speed_bonus_max=900)
    host = host_client(app, client, room)
    good, bad, silent = players(app, room, "Верный", "Неверный", "Молчун")
    host.emit("start_game")
    q = good.wait_for("question_started")["question"]
    good.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    bad.emit("submit_answer", {"question_id": q["id"], "answer": "стул"})
    host.wait_for("answer_count", count=2)
    host.emit("skip_question")
    host.wait_for("question_ended")
    assert good.wait_for("your_result")["points"] == 300   # бонус выключен — только основные баллы
    assert bad.wait_for("your_result")["points"] == 0       # неверный ответ
    assert silent.wait_for("your_result")["points"] == 0    # нет ответа
    stored = {r["nickname"]: r["total_score"] for r in repo.leaderboard(conn, room["id"])}
    assert stored == {"Верный": 300, "Неверный": 0, "Молчун": 0}


def test_speed_bonus_rewards_faster_answer(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, base_points=100, speed_bonus_max=1000)
    host = host_client(app, client, room)
    fast, slow = players(app, room, "Быстрый", "Медленный")
    host.emit("start_game")
    q = fast.wait_for("question_started")["question"]
    fast.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    time.sleep(0.35)
    slow.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    host.wait_for("question_ended")
    fast_pts, slow_pts = fast.wait_for("your_result")["points"], slow.wait_for("your_result")["points"]
    assert 100 <= slow_pts < fast_pts <= 1100


# ---------------------------------------------------------------- автоматический режим
def test_auto_mode_opens_next_question_and_finishes(app, client, conn, quiz_set_id):
    room = create_room(client, conn, quiz_set_id, mode="auto")
    host = host_client(app, client, room)
    a, b, c = players(app, room, "Первый", "Второй", "Третий")
    host.emit("start_game")
    total = 5
    for index in range(total):
        q = a.wait_for("question_started", count=index + 1)
        assert q["index"] == index
        for p in (a, b, c):  # все ответили — вопрос закрывается досрочно
            p.emit("submit_answer", {"question_id": q["question"]["id"], "answer": 1})
        ended = host.wait_for("question_ended", count=index + 1)
        assert ended["advance"]["mode"] == "auto" and ended["advance"]["automatic"] is True
    final = a.wait_for("game_finished", timeout=5)          # ведущий ничего не нажимал
    assert len(final["leaderboard"]) == 3
    for p in (a, b, c):
        assert len(p.all("question_started")) == total        # ни один вопрос не открылся дважды
    assert len(host.all("game_finished")) == 1                # итоги — ровно один раз
    assert not [e for e in host.all("error_message")]
    assert repo.get_room(conn, room["id"])["status"] == "finished"


def test_auto_mode_after_timeout(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="auto")
    host = host_client(app, client, room)
    (p,) = players(app, room, "Сонный")
    host.emit("start_game")
    p.wait_for("question_started")
    host.wait_for("question_ended", timeout=3)               # время вышло, ответа не было
    second = p.wait_for("question_started", count=2, timeout=3)
    assert second["index"] == 1


def test_auto_mode_no_double_open_when_host_also_clicks(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="auto")
    host = host_client(app, client, room)
    (p,) = players(app, room, "Игрок")
    host.emit("start_game")
    p.wait_for("question_started")
    host.emit("skip_question")
    host.wait_for("question_ended")
    host.emit("next_question")                                # вручную, одновременно с автопереходом
    p.wait_for("question_started", count=2)
    time.sleep(0.4)                                           # автопереход должен уже «сработать вхолостую»
    starts = p.all("question_started")
    assert [s["index"] for s in starts] == [0, 1]


# ---------------------------------------------------------------- ручной режим
def test_manual_mode_waits_for_host(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="manual")
    host = host_client(app, client, room)
    a, b = players(app, room, "Анна", "Борис")
    host.emit("start_game")
    q = a.wait_for("question_started")["question"]
    a.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    b.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    ended = a.wait_for("question_ended")
    assert ended["advance"] == {"mode": "manual", "delay": 3, "next": "question", "automatic": False}
    assert a.wait_for("your_result")["points"] > 0            # результаты зафиксированы
    time.sleep(0.5)                                           # в 8 раз дольше паузы автоперехода
    assert len(a.all("question_started")) == 1                # без ведущего переход не происходит
    host.emit("next_question")
    assert a.wait_for("question_started", count=2)["index"] == 1


def test_manual_next_only_after_results(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="manual")
    host = host_client(app, client, room)
    players(app, room, "Игрок")
    host.emit("start_game")
    host.wait_for("question_started")
    host.emit("next_question")                                # вопрос ещё идёт
    assert host.last("error_message")["code"] == "BAD_PHASE"


def test_manual_mode_last_question_shows_results_automatically(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="manual")
    host = host_client(app, client, room)
    (p,) = players(app, room, "Финалист")
    host.emit("start_game")
    for index in range(4):
        p.wait_for("question_started", count=index + 1)
        host.emit("skip_question")
        ended = host.wait_for("question_ended", count=index + 1)
        if index < 3:
            host.emit("next_question")
    assert ended["is_last"] and ended["advance"]["next"] == "finish" and ended["advance"]["automatic"]
    final = p.wait_for("game_finished", timeout=3)            # итоговая таблица без нажатия кнопки
    assert final["leaderboard"][0]["nickname"] == "Финалист"
    assert len(host.all("game_finished")) == 1


def test_late_answer_at_deadline_not_double_counted(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="auto")
    host = host_client(app, client, room)
    (p,) = players(app, room, "Поздний")
    host.emit("start_game")
    q = p.wait_for("question_started")["question"]
    time.sleep(0.58)                                          # почти конец времени (0,6 с в тестах)
    p.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    p.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    host.wait_for("question_ended", timeout=3)
    rows = conn.execute("SELECT COUNT(*) FROM player_answers").fetchone()[0]
    assert rows <= 1                                          # не больше одного ответа и одного начисления
    player = repo.leaderboard(conn, room["id"])[0]
    answered = p.last("your_result")
    assert player["total_score"] == answered["points"]


def test_reconnect_during_reveal_keeps_advance_info(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="manual")
    host = host_client(app, client, room)
    (p,) = players(app, room, "Возвратный")
    host.emit("start_game")
    p.wait_for("question_started")
    host.emit("skip_question")
    host.wait_for("question_ended")
    again = Client(app)
    again.emit("player_join", {"pin": room["pin"], "token": p.token})
    state = again.wait_for("joined")["state"]
    assert state["phase"] == "reveal" and state["reveal"]["advance"]["mode"] == "manual"
