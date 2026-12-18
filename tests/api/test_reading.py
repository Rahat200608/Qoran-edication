"""Игра «Тез окуу» (скорочтение): правила, кабинет, полный сценарий и миграция базы."""
import sqlite3
from pathlib import Path

import pytest

from app.db import migrate
from app.db import repositories as repo
from app.game.rules import ReadingGame, get_game_type
from tests.conftest import USE_POSTGRES
from tests.sockets.helpers import create_room, host_client, join_player

PASSAGE = "Куранда 114 сүрө бар. Эң узун сүрө — Бакара. Эң кыска сүрө — Кавсар, ал үч аяттан турат."


@pytest.fixture
def reading_set_id(conn, admin_id):
    return conn.execute(
        "SELECT id FROM question_sets WHERE owner_id = ? AND game_type = 'reading' ORDER BY id", (admin_id,)
    ).fetchone()["id"]


def test_reading_rules_hide_answer_and_show_passage():
    game = get_game_type("reading")
    q = {"id": 1, "position": 1, "prompt": "Канча сүрө?", "time_limit": 15, "points": 1000,
         "passage": PASSAGE, "read_seconds": 12, "option_1": "100", "option_2": "114", "option_3": "3",
         "option_4": "99", "correct_option": 2, "explanation": "114"}
    public = game.public_question(q)
    assert public["passage"] == PASSAGE and public["words"] == len(PASSAGE.split())
    assert public["options"] == ["100", "114", "3", "99"] and "correct_option" not in public
    assert game.read_seconds(q) == 12 and game.read_seconds({}) == ReadingGame.DEFAULT_READ_SECONDS
    assert game.reveal(q)["passage"] == PASSAGE and game.reveal(q)["correct_option"] == 2
    assert get_game_type("quiz").read_seconds(q) == 0


def test_dashboard_has_reading_block(client, login):
    login()
    page = client.get("/admin/").get_data(as_text=True)
    assert "Тез окуу" in page and "Куран: тез окуу" in page


def test_reading_set_and_question_forms(client, login, conn):
    login()
    response = client.post("/admin/sets/new", data={"title": "Окуу 1", "game_type": "reading", "topic_id": "1"})
    assert response.status_code == 302
    set_id = int(response.headers["Location"].rstrip("/").split("/")[-1])
    form = {"prompt": "Канча сүрө?", "option_1": "100", "option_2": "114", "option_3": "3", "option_4": "99",
            "correct_option": "2", "read_seconds": "10"}
    bad = client.post(f"/admin/sets/{set_id}/questions", data={**form, "passage": "кыска"})
    assert bad.status_code == 422 and "Окуу үчүн текст" in bad.get_data(as_text=True)
    assert client.post(f"/admin/sets/{set_id}/questions", data={**form, "passage": PASSAGE,
                                                               "read_seconds": "500"}).status_code == 422
    assert client.post(f"/admin/sets/{set_id}/questions", data={**form, "passage": PASSAGE}).status_code == 302
    question = repo.list_questions(conn, set_id)[0]
    assert question["passage"] == PASSAGE and question["read_seconds"] == 10 and question["time_limit"] == 15
    page = client.get(f"/admin/sets/{set_id}").get_data(as_text=True)
    assert "окууга 10 сек" in page


def test_full_reading_game(app, client, conn, reading_set_id):
    room = create_room(client, conn, reading_set_id)
    host = host_client(app, client, room)
    fast = join_player(app, room["pin"], "Тез")
    host.emit("start_game")
    q = fast.wait_for("question_started")
    question = q["question"]
    assert question["passage"] and question["words"] > 5 and len(question["options"]) == 4
    assert q["read_ms"] > 0 and 0 < q["read_remaining_ms"] <= q["read_ms"] < q["duration"] * 1000
    # прочитал раньше времени («Окуп бүттүм») и сразу ответил — ответ принят, бонус почти полный
    fast.emit("submit_answer", {"question_id": question["id"], "answer": 2})
    fast.wait_for("answer_accepted")
    ended = host.wait_for("question_ended")
    assert ended["reveal"]["passage"] == question["passage"] and ended["reveal"]["correct_option"] == 2
    result = fast.wait_for("your_result")
    assert result["correct"] and result["points"] > 900


@pytest.mark.skipif(USE_POSTGRES, reason="пересоздание таблицы проверяется на SQLite")
def test_sqlite_migration_keeps_existing_sets_and_questions(tmp_path):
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

    assert migrate(db, str(migrations)) == ["005_reading_game.sql"]
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0] == 1
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    db.execute("INSERT INTO question_sets (owner_id, topic_id, title, game_type) VALUES (1, 1, 'Окуу', 'reading')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO question_sets (owner_id, topic_id, title, game_type) VALUES (1, 1, 'X', 'chess')")
    db.execute("DELETE FROM question_sets WHERE id = 1")  # каскад по-прежнему работает
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
    db.close()
