"""Этап 6: синхронизация игры через Socket.IO."""
import time

import pytest

from app.game.state import game_manager

from .helpers import create_room, host_client, join_player


@pytest.fixture
def game(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id)
    host = host_client(app, client, room)
    anna = join_player(app, room["pin"], "Аня")
    boris = join_player(app, room["pin"], "Борис")
    return {"room": room, "host": host, "anna": anna, "boris": boris, "app": app, "conn": conn}


def start(game):
    game["host"].emit("start_game")
    return game["anna"].wait_for("question_started")


def test_start_requires_host(game):
    game["anna"].emit("start_game")
    assert game["anna"].last("error_message")["code"] == "NOT_JOINED"


def test_cannot_start_without_players(app, client, conn, quiz_set_id):
    room = create_room(client, conn, quiz_set_id)
    host = host_client(app, client, room)
    host.emit("start_game")
    assert host.last("error_message")["code"] == "NO_PLAYERS"


def test_question_started_is_synced_and_hides_answer(game):
    payload = start(game)
    for client in (game["host"], game["boris"]):
        other = client.wait_for("question_started")
        assert other["question"]["id"] == payload["question"]["id"]
        assert other["ends_at"] == payload["ends_at"]
    q = payload["question"]
    assert "correct_answer" not in q and "accepted_answers" not in q and "explanation" not in q
    assert payload["index"] == 0 and payload["total"] == 4
    status = game["conn"].execute("SELECT status, current_question_index FROM rooms WHERE id = ?",
                                  (game["room"]["id"],)).fetchone()
    assert (status["status"], status["current_question_index"]) == ("running", 0)
    game["host"].emit("start_game")
    assert game["host"].last("error_message")["code"] == "ALREADY_STARTED"


def test_all_answered_ends_question_once(game):
    q = start(game)["question"]
    game["anna"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    assert game["anna"].wait_for("answer_accepted")["question_id"] == q["id"]
    assert game["host"].wait_for("answer_count") == {"answered": 1, "total": 2}
    game["boris"].emit("submit_answer", {"question_id": q["id"], "answer": "стул"})
    ended = game["host"].wait_for("question_ended")
    assert ended["reveal"]["correct_answer"] == "куран"
    assert ended["stats"]["correct"] == 1 and ended["stats"]["wrong"] == 1
    time.sleep(0.9)  # таймер истекает, но повторного завершения быть не должно
    assert len(game["host"].all("question_ended")) == 1

    anna = game["anna"].last("your_result")
    boris = game["boris"].last("your_result")
    assert anna["correct"] and anna["points"] > 500 and anna["rank"] == 1
    assert not boris["correct"] and boris["points"] == 0 and boris["rank"] == 2
    board = game["host"].last("leaderboard")["top"]
    assert [r["nickname"] for r in board] == ["Аня", "Борис"]


def test_timer_ends_question(game):
    start(game)
    ended = game["anna"].wait_for("question_ended", timeout=3)
    assert ended["stats"]["no_answer"] == 2
    assert game["anna"].last("your_result")["answered"] is False


def test_duplicate_and_late_answers_rejected(game):
    q = start(game)["question"]
    game["anna"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    game["anna"].wait_for("answer_accepted")
    game["anna"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    assert game["anna"].last("error_message")["code"] == "ALREADY_ANSWERED"
    game["boris"].wait_for("question_ended", timeout=3)
    game["boris"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    assert game["boris"].last("error_message")["code"] == "NOT_ACCEPTING"
    total = game["conn"].execute("SELECT COUNT(*) FROM player_answers").fetchone()[0]
    assert total == 1


def test_wrong_question_id_rejected(game):
    q = start(game)["question"]
    game["anna"].emit("submit_answer", {"question_id": q["id"] + 100, "answer": "x"})
    assert game["anna"].last("error_message")["code"] == "STALE_QUESTION"
    game["anna"].emit("submit_answer", {"question_id": "1", "answer": "x"})
    assert game["anna"].last("error_message")["code"] == "BAD_QUESTION"


def test_next_question_and_finish(game):
    q = start(game)["question"]
    game["host"].emit("next_question")
    assert game["host"].last("error_message")["code"] == "BAD_PHASE"
    game["host"].emit("skip_question")
    game["host"].wait_for("question_ended")
    game["host"].emit("next_question")
    second = game["anna"].wait_for("question_started", count=2)
    assert second["index"] == 1 and second["question"]["id"] != q["id"]
    game["host"].emit("finish_game")
    final = game["anna"].wait_for("game_finished")
    assert len(final["leaderboard"]) == 2
    assert game["anna"].wait_for("final_result")["rank"] == 1
    status = game["conn"].execute("SELECT status FROM rooms WHERE id = ?", (game["room"]["id"],)).fetchone()
    assert status["status"] == "finished"


def test_player_reconnect_restores_state(game):
    q = start(game)["question"]
    game["anna"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    game["anna"].wait_for("answer_accepted")
    token = game["anna"].token
    game["anna"].disconnect()
    from .helpers import Client
    again = Client(game["app"])
    again.emit("player_join", {"pin": game["room"]["pin"], "token": token})
    joined = again.wait_for("joined")
    assert joined["state"]["phase"] == "question"
    assert joined["state"]["already_answered"] is True


def test_host_disconnect_pauses_and_resumes(game, client):
    start(game)
    game["host"].disconnect()
    assert "Алып баруучу" in game["anna"].wait_for("game_paused")["reason"]
    room = game_manager.get(game["room"]["pin"])
    assert room.paused
    q = game["anna"].last("question_started")["question"]
    game["anna"].emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    assert game["anna"].last("error_message")["code"] == "NOT_ACCEPTING"
    time.sleep(0.9)  # во время паузы таймер не должен закрыть вопрос
    assert not game["anna"].all("question_ended")
    host_client(game["app"], client, game["room"])
    resumed = game["anna"].wait_for("question_resumed")
    assert resumed["paused"] is False
    assert game["anna"].wait_for("question_ended", timeout=3)


def test_kick_player(game):
    game["host"].emit("kick_player", {"player_id": game["boris"].player_id})
    assert game["boris"].wait_for("kicked")
    players = game["host"].last("player_list")["players"]
    assert [p["nickname"] for p in players] == ["Аня"]
    from .helpers import Client
    again = Client(game["app"])
    again.emit("player_join", {"pin": game["room"]["pin"], "token": game["boris"].token})
    assert again.wait_for("error_message")["code"] == "KICKED"


def test_aborted_game_notifies_players(game, client):
    client.post(f"/admin/rooms/{game['room']['id']}/close")
    assert game["anna"].wait_for("game_aborted")
    assert game_manager.get(game["room"]["pin"]) is None


def test_room_restored_after_restart(game, client):
    start(game)
    game["host"].emit("skip_question")
    game["host"].wait_for("question_ended")
    game_manager.reset()  # имитация перезапуска сервера
    host = host_client(game["app"], client, game["room"])
    state = host.last("host_state")
    assert state["phase"] == "reveal" and state["index"] == 0
    host.emit("next_question")
    assert host.wait_for("question_started")["index"] == 1


def test_rate_limit(game):
    for _ in range(25):
        game["anna"].emit("submit_answer", {"question_id": 1, "answer": "x"})
    codes = {e["code"] for e in game["anna"].all("error_message")}
    assert "RATE_LIMIT" in codes
