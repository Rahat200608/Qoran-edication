"""Резервная копия: скачивание из панели, проверка, восстановление в пустую базу, перенос SQLite → PostgreSQL."""
import io
import json
import os
import zipfile

import pytest

from app.db import backup, connect, is_postgres, migrate
from app.db import repositories as repo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def add_image_question(client, set_id):
    data = {"prompt": "Солнце — звезда", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d", "image": (io.BytesIO(PNG), "a.png")}
    client.post(f"/admin/sets/{set_id}/questions", data=data, content_type="multipart/form-data")


def play_some(app, client, conn, set_id):
    from tests.sockets.helpers import create_room, host_client, join_player
    room = create_room(client, conn, set_id)
    host = host_client(app, client, room)
    anna = join_player(app, room["pin"], "Аня")
    host.emit("start_game")
    q = anna.wait_for("question_started")["question"]
    anna.emit("submit_answer", {"question_id": q["id"], "answer": "куран"})
    anna.wait_for("answer_accepted")
    host.emit("finish_game")
    host.wait_for("game_finished")


def test_backup_requires_login(client):
    assert client.get("/admin/backup.zip").status_code == 302


def test_backup_download_contains_everything(app, client, login, conn, quiz_set_id, rebus_set_id):
    login()
    add_image_question(client, quiz_set_id)
    play_some(app, client, conn, rebus_set_id)
    assert "Көчүрмөнү жүктөө" in client.get("/admin/").get_data(as_text=True)
    response = client.get("/admin/backup.zip")
    assert response.status_code == 200 and response.mimetype == "application/zip"
    assert response.headers["Cache-Control"] == "no-store"
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    manifest = json.loads(archive.read("manifest.json"))
    counts = backup.count_rows(conn)
    assert manifest["counts"] == counts and counts["player_answers"] == 1
    assert len(manifest["images"]) == 1 and manifest["images_missing"] == []
    member = next(iter(manifest["images"].values()))
    assert archive.read(member) == PNG


def test_restore_into_empty_db_and_verify(app, client, login, conn, quiz_set_id, rebus_set_id, tmp_path):
    login()
    add_image_question(client, quiz_set_id)
    play_some(app, client, conn, rebus_set_id)
    content = client.get("/admin/backup.zip").data
    target = str(tmp_path / "restored.db")
    written = backup.restore_backup_zip(content, target, app.config["MIGRATIONS_DIR"], log=lambda _m: None)
    assert written == backup.count_rows(conn)
    restored = connect(target)
    try:
        assert backup.verify_same(backup.read_tables(conn), restored) == []
        # после восстановления новые записи получают новые id и не конфликтуют
        new_id = repo.create_set(restored, 1, "После восстановления", None, "rebus")
        assert new_id > max(r["id"] for r in repo.list_sets(restored, 1) if r["id"] != new_id)
    finally:
        restored.close()


def test_restore_refuses_non_empty_db(app, client, login, conn):
    login()
    content = client.get("/admin/backup.zip").data
    with pytest.raises(backup.TransferError, match="не пуста"):
        backup.restore_backup_zip(content, app.config["DATABASE"], app.config["MIGRATIONS_DIR"])


def test_restore_rejects_foreign_zip(app, tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "привет")
    with pytest.raises(backup.TransferError, match="не резервная копия"):
        backup.restore_backup_zip(buffer.getvalue(), str(tmp_path / "x.db"), app.config["MIGRATIONS_DIR"])


def test_cli_backup_and_verify(app, client, login, conn, rebus_set_id, tmp_path):
    login()
    play_some(app, client, conn, rebus_set_id)
    path = tmp_path / "copy.zip"
    runner = app.test_cli_runner()
    result = runner.invoke(args=["backup", "--output", str(path)])
    assert result.exit_code == 0, result.output
    result = runner.invoke(args=["verify-backup", str(path)])
    assert result.exit_code == 0 and "Копия рабочая" in result.output, result.output


@pytest.mark.skipif(os.environ.get("ECOQUEST_TEST_DB") != "postgres",
                    reason="нужен встроенный PostgreSQL: ECOQUEST_TEST_DB=postgres")
def test_transfer_sqlite_to_postgres(tmp_path, pg_url):
    """Перенос SQLite → PostgreSQL на копии: исходный файл не меняется, всё сверено, id продолжаются."""
    import psycopg
    from app import create_app
    from tests.sockets.helpers import create_room, host_client, join_player

    sqlite_path = tmp_path / "source.db"
    source_app = create_app("testing", {"DATABASE": str(sqlite_path), "UPLOAD_FOLDER": str(tmp_path / "u")})
    with source_app.app_context():
        client = source_app.test_client()
        src = connect(str(sqlite_path))
        set_id = src.execute("SELECT id FROM question_sets WHERE game_type = 'rebus'").fetchone()[0]
        room = create_room(client, src, set_id)
        host = host_client(source_app, client, room)
        join_player(source_app, room["pin"], "Ёжик")
        host.emit("start_game")
        host.wait_for("question_started")
        host.emit("finish_game")
        host.wait_for("game_finished")
        expected = backup.read_tables(src)
        src.close()
    before = sqlite_path.read_bytes()

    target_url = pg_url.rsplit("/", 1)[0] + "/transfer_check"
    with psycopg.connect(pg_url, autocommit=True) as raw:
        raw.execute("DROP DATABASE IF EXISTS transfer_check")
        raw.execute("CREATE DATABASE transfer_check")
    written = backup.transfer_sqlite_to_postgres(str(sqlite_path), target_url,
                                                 source_app.config["MIGRATIONS_DIR"], log=lambda _m: None)
    assert written == {t: len(expected[t]["rows"]) for t in backup.TABLES}
    assert sqlite_path.read_bytes() == before  # исходная база не тронута
    target = connect(target_url)
    try:
        assert is_postgres(target) and backup.verify_same(expected, target) == []
        new_id = repo.create_set(target, 1, "Новый", None, "rebus")
        assert new_id == max(r[0] for r in expected["question_sets"]["rows"]) + 1
        with pytest.raises(backup.TransferError, match="не пуста"):  # повторный перенос запрещён
            backup.transfer_sqlite_to_postgres(str(sqlite_path), target_url,
                                               source_app.config["MIGRATIONS_DIR"], log=lambda _m: None)
    finally:
        target.close()


def test_demo_password_replaced_after_transfer(app, conn, monkeypatch):
    """После переноса пароль разработки admin12345 обязательно заменяется (в целевой базе)."""
    from werkzeug.security import check_password_hash
    from app.db import replace_demo_passwords
    import click
    answers = iter(["short", "Надёжный-пароль-2026"])
    monkeypatch.setattr(click, "prompt", lambda *a, **k: next(answers))
    with app.app_context():
        replace_demo_passwords(app.config["DATABASE"])
    stored = conn.execute("SELECT password_hash FROM admins WHERE username = 'admin'").fetchone()[0]
    assert check_password_hash(stored, "Надёжный-пароль-2026")
    assert not check_password_hash(stored, "admin12345")
