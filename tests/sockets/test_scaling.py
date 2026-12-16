"""Масштабирование: склейка частых рассылок и запись ответов вне блокировки комнаты."""
import threading
import time

from app.db import repositories as repo

from .helpers import create_room, host_client, join_player


def test_player_list_and_answer_count_are_throttled(app, client, conn, truth_set_id):
    """При потоке входов и ответов событий меньше, чем действий, но последнее — с точными данными."""
    app.config["BROADCAST_THROTTLE_SECONDS"] = 0.3
    room = create_room(client, conn, truth_set_id)
    host = host_client(app, client, room)
    players = [join_player(app, room["pin"], f"Игрок {i}") for i in range(8)]
    time.sleep(0.5)  # дождаться отложенной отправки
    lists = host.all("player_list")
    assert len(lists) < 16  # 8 регистраций + 8 подключений без склейки дали бы 16 рассылок
    assert lists[-1]["count"] == 8 and all(p["connected"] for p in lists[-1]["players"])

    host.emit("start_game")
    q = players[0].wait_for("question_started")["question"]
    for p in players[:7]:
        p.emit("submit_answer", {"question_id": q["id"], "answer": True})
    time.sleep(0.5)
    counts = host.all("answer_count")
    assert len(counts) < 7 and counts[-1] == {"answered": 7, "total": 8}


def test_answers_are_written_in_parallel_and_counted_before_reveal(app, client, conn, truth_set_id, monkeypatch):
    """Медленная база (как сеть до Neon): ответы пишутся параллельно, а закрытие вопроса ждёт
    уже принятые ответы — они попадают и в статистику, и в баллы."""
    original = repo.record_answer

    def slow_record(*args, **kwargs):
        time.sleep(0.3)
        return original(*args, **kwargs)
    monkeypatch.setattr(repo, "record_answer", slow_record)
    room = create_room(client, conn, truth_set_id)
    host = host_client(app, client, room)
    players = [join_player(app, room["pin"], name) for name in ("Аня", "Борис", "Вика")]
    host.emit("start_game")
    q = players[0].wait_for("question_started")["question"]

    started = time.monotonic()
    threads = [threading.Thread(target=p.emit, args=("submit_answer", {"question_id": q["id"], "answer": True}))
               for p in players[:2]]
    for t in threads:
        t.start()
    time.sleep(0.05)
    host.emit("skip_question")  # закрываем вопрос, пока ответы ещё записываются
    for t in threads:
        t.join()
    elapsed = time.monotonic() - started
    assert elapsed < 0.55  # две записи по 0.3 с шли параллельно, а не друг за другом

    ended = host.wait_for("question_ended")
    assert ended["stats"]["answered"] == 2
    for p in players[:2]:
        assert p.wait_for("answer_accepted")
        result = p.wait_for("your_result")
        assert result["answered"] is True and result["points"] > 0
    late = players[2]
    late.emit("submit_answer", {"question_id": q["id"], "answer": True})
    assert late.wait_for("error_message")["code"] == "NOT_ACCEPTING"
    totals = {r["nickname"]: r["total_score"] for r in repo.leaderboard(conn, room["id"])}
    assert totals["Аня"] > 0 and totals["Борис"] > 0 and totals["Вика"] == 0
