"""Перезапуск сервера во время игры: игра продолжается по решению ведущего, баллы не задваиваются."""
import time

from app.db import repositories as repo
from app.game.state import game_manager

from .helpers import Client, create_room, host_client, join_player

ANSWERS = ["стол", "сорока", "семья", "столица"]


def restart_server():
    """Имитация перезапуска Render: всё состояние в памяти пропадает, БД остаётся."""
    game_manager.reset()


def scores(conn, room_id):
    rows = conn.execute("SELECT id, total_score, correct_count FROM players WHERE room_id = ? ORDER BY id",
                        (room_id,)).fetchall()
    return {r["id"]: (r["total_score"], r["correct_count"]) for r in rows}


def answer_sums(conn, room_id):
    rows = conn.execute(
        "SELECT p.id, COALESCE(SUM(a.points_awarded), 0) AS s, COUNT(a.id) AS n FROM players p "
        "LEFT JOIN player_answers a ON a.player_id = p.id WHERE p.room_id = ? GROUP BY p.id ORDER BY p.id",
        (room_id,)).fetchall()
    return {r["id"]: (r["s"], r["n"]) for r in rows}


def reconnect_player(app, pin, old):
    player = Client(app)
    player.token, player.player_id = old.token, old.player_id
    player.emit("player_join", {"pin": pin, "token": old.token})
    player.wait_for("joined")
    return player


def start_and_answer_first(app, client, conn, set_id, mode):
    room = create_room(client, conn, set_id, mode=mode, advance_delay=2)
    host = host_client(app, client, room)
    anna, boris = join_player(app, room["pin"], "Аня"), join_player(app, room["pin"], "Борис")
    host.emit("start_game")
    q = anna.wait_for("question_started")["question"]
    anna.emit("submit_answer", {"question_id": q["id"], "answer": ANSWERS[0]})
    anna.wait_for("answer_accepted")
    return room, host, anna, boris, q


def test_restart_mid_question_auto_mode(app, client, conn, rebus_set_id):
    """Сбой посреди вопроса в автоматическом режиме: игра не уходит дальше сама, ждёт ведущего."""
    room, host, anna, boris, q = start_and_answer_first(app, client, conn, rebus_set_id, "auto")
    before = scores(conn, room["id"])
    assert before[anna.player_id][0] > 0
    for c in (host, anna, boris):
        c.disconnect()
    restart_server()

    # игроки переподключаются раньше ведущего — видят «Ожидаем ведущего»
    anna2 = reconnect_player(app, room["pin"], anna)
    boris2 = reconnect_player(app, room["pin"], boris)
    state = anna2.last("joined")["state"]
    assert state["phase"] == "reveal" and state["recovered"] is True and state["index"] == 0
    assert "reveal" not in state  # правильный ответ после сбоя не раскрывается заново

    # повторно ответить на закрытый вопрос нельзя — ни у ответившего, ни у не успевшего
    boris2.emit("submit_answer", {"question_id": q["id"], "answer": ANSWERS[0]})
    anna2.emit("submit_answer", {"question_id": q["id"], "answer": ANSWERS[0]})
    time.sleep(0.2)
    assert boris2.all("answer_accepted") == [] and anna2.all("answer_accepted") == []
    assert scores(conn, room["id"]) == before

    host2 = host_client(app, client, room)
    hs = host2.last("host_state")
    assert hs["phase"] == "reveal" and hs["recovered"] is True
    time.sleep(2 * 0.02 + 0.3)  # дольше паузы автоперехода: вопрос не должен открыться сам
    assert anna2.all("question_started") == []

    host2.emit("next_question")
    q2 = anna2.wait_for("question_started")
    assert q2["index"] == 1
    anna2.emit("submit_answer", {"question_id": q2["question"]["id"], "answer": ANSWERS[1]})
    boris2.emit("submit_answer", {"question_id": q2["question"]["id"], "answer": ANSWERS[1]})
    anna2.wait_for("answer_accepted")
    boris2.wait_for("answer_accepted")
    host2.emit("finish_game")
    board = host2.wait_for("game_finished")["leaderboard"]

    totals = scores(conn, room["id"])
    sums = answer_sums(conn, room["id"])
    for pid, (total, _correct) in totals.items():
        assert total == sums[pid][0]          # итог = сумме баллов за отдельные ответы
    assert sums[anna.player_id][1] == 2 and sums[boris.player_id][1] == 1  # по одному ответу на вопрос
    assert totals[anna.player_id][1] == 2 and totals[boris.player_id][1] == 1
    assert {r["id"]: r["total_score"] for r in board} == {pid: t for pid, (t, _c) in totals.items()}
    assert repo.get_room(conn, room["id"])["status"] == "finished"


def test_restart_manual_mode_finish_right_away(app, client, conn, rebus_set_id):
    room, host, anna, boris, _q = start_and_answer_first(app, client, conn, rebus_set_id, "manual")
    host.emit("skip_question")
    host.wait_for("question_ended")
    before = scores(conn, room["id"])
    restart_server()
    host2 = host_client(app, client, room)
    assert host2.last("host_state")["recovered"] is True
    host2.emit("finish_game")
    host2.wait_for("game_finished")
    assert scores(conn, room["id"]) == before
    assert repo.get_room(conn, room["id"])["status"] == "finished"


def test_double_restart_and_double_click(app, client, conn, rebus_set_id):
    """Два перезапуска подряд и двойное нажатие «Далее» открывают ровно один следующий вопрос."""
    room, host, anna, boris, _q = start_and_answer_first(app, client, conn, rebus_set_id, "auto")
    restart_server()
    host_client(app, client, room)
    restart_server()
    host3 = host_client(app, client, room)
    anna3 = reconnect_player(app, room["pin"], anna)
    host3.emit("next_question")
    host3.emit("next_question")
    host3.wait_for("question_started")
    time.sleep(0.2)
    assert len(anna3.all("question_started")) == 1
    assert repo.get_room(conn, room["id"])["current_question_index"] == 1


def test_restart_before_first_question(app, client, conn, rebus_set_id):
    """Сбой сразу после «Начать», до показа вопроса: «Далее» открывает первый вопрос, а не второй."""
    room = create_room(client, conn, rebus_set_id, mode="auto")
    host = host_client(app, client, room)
    join_player(app, room["pin"], "Аня")
    host.emit("start_game")
    host.wait_for("question_started")
    conn.execute("UPDATE rooms SET current_question_index = -1 WHERE id = ?", (room["id"],))
    conn.commit()
    restart_server()
    host2 = host_client(app, client, room)
    state = host2.last("host_state")
    assert state["recovered"] is True and state["index"] == -1 and "current" not in state
    host2.emit("next_question")
    assert host2.wait_for("question_started")["index"] == 0


def test_last_question_recovered_only_finish(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id, mode="manual")
    host = host_client(app, client, room)
    join_player(app, room["pin"], "Аня")
    host.emit("start_game")
    host.wait_for("question_started")
    total = len(repo.list_questions(conn, rebus_set_id))
    conn.execute("UPDATE rooms SET current_question_index = ? WHERE id = ?", (total - 1, room["id"]))
    conn.commit()
    restart_server()
    host2 = host_client(app, client, room)
    assert host2.last("host_state")["index"] == total - 1
    host2.emit("next_question")
    assert host2.wait_for("error_message")["code"] == "NO_MORE_QUESTIONS"
    host2.emit("finish_game")
    host2.wait_for("game_finished")
