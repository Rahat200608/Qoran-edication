"""Этап 11: регрессионные и пограничные сценарии."""
import time

from app.db import repositories as repo
from app.game import service as room_service

from tests.sockets.helpers import Client, create_room, host_client, join_player


def _finish_quick_game(app, client, conn, set_id):
    room = create_room(client, conn, set_id)
    host = host_client(app, client, room)
    join_player(app, room["pin"], "Игрок")
    host.emit("start_game")
    host.wait_for("question_started")
    host.emit("finish_game")
    host.wait_for("game_finished")
    return room


def test_pin_reused_after_finish_gets_fresh_room(app, client, conn, rebus_set_id, truth_set_id, monkeypatch):
    """Регрессия: завершённая комната в памяти не должна перехватывать новую игру с тем же PIN."""
    old = _finish_quick_game(app, client, conn, rebus_set_id)
    monkeypatch.setattr(room_service, "generate_pin", lambda _conn, attempts=50: old["pin"])
    new = create_room(client, conn, truth_set_id)
    assert new["pin"] == old["pin"] and new["id"] != old["id"]

    host = host_client(app, client, new)
    state = host.last("host_state")
    assert state["phase"] == "lobby" and state["game_type"] == "truth_or_lie" and state["players"] == []
    player = join_player(app, new["pin"], "Новичок")
    assert player.last("joined")["state"]["phase"] == "lobby"


def test_late_join_during_running_game(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id)
    host = host_client(app, client, room)
    join_player(app, room["pin"], "Первый")
    host.emit("start_game")
    host.wait_for("question_started")
    late = join_player(app, room["pin"], "Опоздавший")
    state = late.last("joined")["state"]
    assert state["phase"] == "question" and state["already_answered"] is False
    q = state["current"]["question"]
    late.emit("submit_answer", {"question_id": q["id"], "answer": "стол"})
    assert late.wait_for("answer_accepted")


def test_faster_correct_answer_scores_more(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id)
    host = host_client(app, client, room)
    fast = join_player(app, room["pin"], "Быстрый")
    slow = join_player(app, room["pin"], "Медленный")
    host.emit("start_game")
    q = fast.wait_for("question_started")["question"]
    fast.emit("submit_answer", {"question_id": q["id"], "answer": "стол"})
    time.sleep(0.3)  # половина масштабированного времени (30 с × 0.02 = 0.6 с)
    slow.emit("submit_answer", {"question_id": q["id"], "answer": "стол"})
    host.wait_for("question_ended")
    fast_pts = fast.last("your_result")["points"]
    slow_pts = slow.last("your_result")["points"]
    assert 500 <= slow_pts < fast_pts <= 1000


def test_reconnect_keeps_score(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id)
    host = host_client(app, client, room)
    player = join_player(app, room["pin"], "Вернувшийся")
    host.emit("start_game")
    q = player.wait_for("question_started")["question"]
    player.emit("submit_answer", {"question_id": q["id"], "answer": "стол"})
    score = player.wait_for("your_result")["total_score"]
    player.disconnect()
    again = Client(app)
    again.emit("player_join", {"pin": room["pin"], "token": player.token})
    joined = again.wait_for("joined")
    assert joined["player"]["total_score"] == score > 0
    assert joined["state"]["phase"] == "reveal"


def test_finished_game_reconnect_shows_not_found(app, client, conn, rebus_set_id):
    room = _finish_quick_game(app, client, conn, rebus_set_id)
    token = conn.execute("SELECT token FROM players").fetchone()["token"]
    again = Client(app)
    again.emit("player_join", {"pin": room["pin"], "token": token})
    assert again.wait_for("error_message")["code"] == "ROOM_NOT_FOUND"
    assert repo.get_room(conn, room["id"])["status"] == "finished"


def test_registration_closed_after_finish(app, client, conn, rebus_set_id):
    room = _finish_quick_game(app, client, conn, rebus_set_id)
    response = app.test_client().post(f"/api/v1/rooms/{room['pin']}/players", json={"nickname": "Поздно"})
    assert response.status_code == 404


def test_malformed_socket_payloads(app, client, conn, rebus_set_id):
    create_room(client, conn, rebus_set_id)  # комната должна существовать
    stranger = Client(app)
    stranger.sio.emit("player_join", "not-a-dict")
    stranger.emit("player_join", {"pin": 123, "token": None})
    stranger.emit("submit_answer", {"question_id": 1, "answer": "x"})
    stranger.emit("host_join", {"room_id": "1"})
    codes = [e["code"] for e in stranger.all("error_message")]
    assert codes == ["BAD_PAYLOAD", "BAD_TOKEN", "NOT_JOINED", "UNAUTHORIZED"]
