"""Полные сценарии обеих игр: ребус и тест."""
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
    correct = ["КУРАН", "аят", "Сүрө", "алтын"]

    final = play_all(host, [good, bad], lambda i, q: {good: correct[i], bad: "не знаю"})
    board = final["leaderboard"]
    assert [r["nickname"] for r in board] == ["Отличник", "Новичок"]
    assert board[0]["correct_count"] == 4 and board[1]["total_score"] == 0
    assert 4 * 500 <= board[0]["total_score"] <= 4 * 1000
    assert good.wait_for("final_result")["rank"] == 1


def test_full_quiz_game(app, client, conn, quiz_set_id):
    room = create_room(client, conn, quiz_set_id)
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Айбек")
    b = join_player(app, room["pin"], "Нурай")
    right = [2, 3, 1, 2, 3]

    final = play_all(host, [a, b], lambda i, q: {a: right[i], b: 1})
    reveals = host.all("question_ended")
    assert [r["reveal"]["correct_option"] for r in reveals] == right
    assert reveals[0]["stats"]["options"] == [1, 1, 0, 0]
    assert all(r["reveal"]["explanation"] for r in reveals)
    assert all(len(q["question"]["options"]) == 4 for q in a.all("question_started"))
    board = final["leaderboard"]
    assert board[0]["nickname"] == "Айбек" and board[0]["correct_count"] == 5
    assert board[1]["correct_count"] == 1


def test_quiz_game_rejects_text_answer(app, client, conn, quiz_set_id):
    room = create_room(client, conn, quiz_set_id)
    host = host_client(app, client, room)
    p = join_player(app, room["pin"], "Игрок")
    host.emit("start_game")
    q = p.wait_for("question_started")
    p.emit("submit_answer", {"question_id": q["question"]["id"], "answer": "Б"})
    assert p.last("error_message")["code"] == "BAD_ANSWER"
