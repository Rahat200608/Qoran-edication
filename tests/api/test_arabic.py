"""Игра «Арабча окуу»: ребёнок читает вслух, учитель оценивает. Оба режима, оценки, миграция."""
import sqlite3
from pathlib import Path

import pytest

from app.db import migrate
from app.db import repositories as repo
from app.game.rules import get_game_type
from tests.conftest import USE_POSTGRES
from tests.sockets.helpers import create_room, host_client, join_player


@pytest.fixture
def arabic_set_id(conn, admin_id):
    return conn.execute(
        "SELECT id FROM question_sets WHERE owner_id = ? AND game_type = 'arabic' ORDER BY id", (admin_id,)
    ).fetchone()["id"]


def _done(player, question):
    player.emit("submit_answer", {"question_id": question["id"], "answer": "done"})


def test_arabic_rules():
    game = get_game_type("arabic")
    q = {"id": 1, "position": 1, "prompt": "بَ بِ بُ", "time_limit": 30, "points": 1000, "explanation": "x"}
    assert game.public_question(q)["words"] == 3 and game.judged_by_host
    assert game.parse_answer({"answer": "done"})["answer_text"] == repo.READING_PENDING
    with pytest.raises(ValueError):
        game.parse_answer({"answer": 2})
    assert not get_game_type("quiz").judged_by_host


def test_dashboard_and_question_form(client, login, conn, arabic_set_id):
    login()
    assert "Арабча окуу" in client.get("/admin/").get_data(as_text=True)
    url = f"/admin/sets/{arabic_set_id}/questions"
    bad = client.post(url, data={"prompt": "латынча текст"})
    assert bad.status_code == 422 and "араб тамгалары" in bad.get_data(as_text=True)
    assert client.post(url, data={"prompt": "قَرَأَ", "time_limit": "45"}).status_code == 302
    added = repo.list_questions(conn, arabic_set_id)[-1]
    assert added["prompt"] == "قَرَأَ" and added["time_limit"] == 45
    assert 'dir="rtl"' in client.get(f"/admin/sets/{arabic_set_id}").get_data(as_text=True)


def test_all_read_together_and_teacher_judges(app, client, conn, arabic_set_id):
    room = create_room(client, conn, arabic_set_id)
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Айбек")
    b = join_player(app, room["pin"], "Нурай")
    host.emit("start_game")
    q = a.wait_for("question_started")["question"]
    assert q["prompt"] and "correct_answer" not in q
    _done(a, q)
    assert a.wait_for("answer_accepted")["response_time_ms"] >= 0
    _done(b, q)
    b.wait_for("answer_accepted")
    readings = host.wait_for("readings", count=2)["items"]
    assert {r["verdict"] for r in readings} == {"pending"} and len(readings) == 2
    assert not host.all("question_ended")  # «Окудум» не закрывает вопрос — ждём оценку учителя

    host.emit("judge_reading", {"player_id": b.player_id, "verdict": "retry"})
    assert b.wait_for("reading_judged")["verdict"] == "retry"
    _done(b, q)  # прочитал ещё раз
    b.wait_for("answer_accepted", count=2)

    host.emit("judge_reading", {"player_id": a.player_id, "verdict": "correct"})
    judged = a.wait_for("reading_judged")
    assert judged["verdict"] == "correct" and 500 < judged["points"] <= 1000
    host.emit("judge_reading", {"player_id": a.player_id, "verdict": "wrong"})  # повторная оценка запрещена
    assert host.wait_for("error_message")["code"] == "ALREADY_JUDGED"
    host.emit("judge_reading", {"player_id": b.player_id, "verdict": "wrong"})
    assert b.wait_for("reading_judged", count=2)["points"] == 0

    ended = host.wait_for("question_ended")  # все оценены — итог текста
    assert ended["stats"]["correct"] == 1 and ended["stats"]["wrong"] == 1 and ended["stats"]["pending"] == 0
    assert ended["advance"]["automatic"] is False
    board = {r["nickname"]: r for r in host.last("leaderboard")["top"]}
    assert board["Айбек"]["total_score"] == judged["points"] and board["Нурай"]["total_score"] == 0


def test_judging_after_time_is_up(app, client, conn, arabic_set_id):
    room = create_room(client, conn, arabic_set_id)
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Айбек")
    join_player(app, room["pin"], "Нурай")
    host.emit("start_game")
    q = a.wait_for("question_started")["question"]
    _done(a, q)
    a.wait_for("answer_accepted")
    host.emit("skip_question")  # время чтения закончено, Айбек ещё не оценён
    host.wait_for("question_ended")
    assert a.wait_for("your_result")["pending"] is True
    host.emit("judge_reading", {"player_id": a.player_id, "verdict": "retry"})
    assert host.wait_for("error_message")["code"] == "TIME_UP"
    host.emit("judge_reading", {"player_id": a.player_id, "verdict": "correct"})
    assert a.wait_for("reading_judged")["points"] > 0


def test_turns_mode_only_reader_reads(app, client, conn, arabic_set_id):
    room = create_room(client, conn, arabic_set_id, reading_mode="turns")
    host = host_client(app, client, room)
    a = join_player(app, room["pin"], "Айбек")
    b = join_player(app, room["pin"], "Нурай")
    host.emit("start_game", {"reader_id": b.player_id})
    started = a.wait_for("question_started")
    assert started["reading_mode"] == "turns" and started["reader"]["id"] == b.player_id
    _done(a, started["question"])
    assert a.wait_for("error_message")["code"] == "NOT_YOUR_TURN"
    _done(b, started["question"])
    b.wait_for("answer_accepted")
    host.emit("judge_reading", {"player_id": b.player_id, "verdict": "correct"})
    host.wait_for("question_ended")  # читающий оценён — текст закрыт

    host.emit("next_question", {})  # без выбора — случайно из тех, кто ещё не читал
    assert a.wait_for("question_started", count=2)["reader"]["id"] == a.player_id


@pytest.mark.skipif(USE_POSTGRES, reason="пересоздание таблицы проверяется на SQLite")
def test_sqlite_migration_keeps_existing_data(tmp_path):
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    old = tmp_path / "old"
    old.mkdir()
    for path in sorted(migrations.glob("00[1-4]_*.sql")):
        (old / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "db.sqlite")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    migrate(db, str(old))
    db.execute("INSERT INTO admins (username, password_hash) VALUES ('a', 'x')")
    db.execute("INSERT INTO topics (title) VALUES ('Куран')")
    db.execute("INSERT INTO question_sets (owner_id, topic_id, title, game_type) VALUES (1, 1, 'Тест', 'quiz')")
    db.execute("INSERT INTO questions (set_id, position, prompt, option_1, option_2, option_3, option_4, "
               "correct_option) VALUES (1, 1, 'С?', 'а', 'б', 'в', 'г', 1)")
    db.execute("INSERT INTO rooms (set_id, host_id, pin) VALUES (1, 1, '123456')")
    db.commit()

    assert migrate(db, str(migrations)) == ["005_arabic_reading.sql"]
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 1
    assert db.execute("SELECT reading_mode FROM rooms").fetchone()[0] == "all"
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    db.execute("INSERT INTO question_sets (owner_id, topic_id, title, game_type) VALUES (1, 1, 'Окуу', 'arabic')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO question_sets (owner_id, topic_id, title, game_type) VALUES (1, 1, 'X', 'chess')")
    db.execute("DELETE FROM question_sets WHERE id = 1")  # каскад по-прежнему работает
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
    db.close()
