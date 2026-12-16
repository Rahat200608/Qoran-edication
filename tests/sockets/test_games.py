"""Этапы 7–8: полные сценарии обеих игр."""
from .helpers import create_room, host_client, join_player


def play_all(host, players, answers_for):
    """Проходит все вопросы: answers_for(index) -> {player: answer}."""
    host.emit("start_game")
    index = 0
    while True:
        q = players[0].wait_for("question_started", count=index + 1)
        for player, answer in answers_for(index, q).items():
            player.emit("submit_answer", {"question_id": q["question"]["id"], "answer": answer})
        ended = host.wait_for("question_ended", count=index + 1)
        if ended["is_last"]:
            break
        host.emit("next_question")
        index += 1
    host.emit("finish_game")
    return host.wait_for("game_finished")


def test_full_rebus_game(app, client, conn, rebus_set_id):
    room = create_room(client, conn, rebus_set_id)
    host = host_client(app, client, room)
    good = join_player(app, room["pin"], "Отличник")
    bad = join_player(app, room["pin"], "Новичок")
    correct = ["СТОЛ", "сорока", "Семья", "столица", "витрина", "опять"]

    final = play_all(host, [good, bad], lambda i, q: {good: correct[i], bad: "не знаю"})
    board = final["leaderboard"]
    assert [r["nickname"] for r in board] == ["Отличник", "Новичок"]
    assert board[0]["correct_count"] == 6 and board[1]["total_score"] == 0
    assert 6 * 500 <= board[0]["total_score"] <= 6 * 1000
    assert good.wait_for("final_result")["rank"] == 1


def test_full_truth_or_lie_game(app, client, conn, truth_set_id):
    room = create_room(client, conn, truth_set_id)
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Правдолюб")
    b = join_player(app, room["pin"], "Скептик")
    truth = [True, False, True, False, True, False]

    final = play_all(host, [a, b], lambda i, q: {a: truth[i], b: False})
    reveals = host.all("question_ended")
    assert [r["reveal"]["correct_bool"] for r in reveals] == truth
    assert reveals[0]["stats"]["truth"] == 1 and reveals[0]["stats"]["lie"] == 1
    assert all(r["reveal"]["explanation"] for r in reveals)
    board = final["leaderboard"]
    assert board[0]["nickname"] == "Правдолюб" and board[0]["correct_count"] == 6
    assert board[1]["correct_count"] == 3


def test_truth_game_rejects_text_answer(app, client, conn, truth_set_id):
    room = create_room(client, conn, truth_set_id)
    host = host_client(app, client, room)
    p = join_player(app, room["pin"], "Игрок")
    host.emit("start_game")
    q = p.wait_for("question_started")
    p.emit("submit_answer", {"question_id": q["question"]["id"], "answer": "правда"})
    assert p.last("error_message")["code"] == "BAD_ANSWER"
