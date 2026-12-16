"""Загрузка изображений к вопросам: проверка типа и размера, сохранение пути в БД, замена и удаление."""
import io
from pathlib import Path

import pytest

from app.db import repositories as repo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64


def upload(client, url, content, filename, **fields):
    data = {"prompt": "Солнце — звезда", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d", **fields,
            "image": (io.BytesIO(content), filename)}
    return client.post(url, data=data, content_type="multipart/form-data")


def files_in(app):
    folder = Path(app.config["UPLOAD_FOLDER"]) / "questions"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@pytest.mark.parametrize("content,name", [(PNG, "a.png"), (JPEG, "b.jpg"), (JPEG, "c.JPEG"), (WEBP, "d.webp")])
def test_upload_valid_image(app, client, login, conn, quiz_set_id, content, name):
    login()
    response = upload(client, f"/admin/sets/{quiz_set_id}/questions", content, name)
    assert response.status_code == 302
    url = conn.execute("SELECT image_url FROM questions WHERE set_id = ? ORDER BY position DESC LIMIT 1",
                       (quiz_set_id,)).fetchone()["image_url"]
    assert url.startswith("/uploads/questions/")
    served = client.get(url)
    assert served.status_code == 200 and served.data == content
    assert len(files_in(app)) == 1


@pytest.mark.parametrize("content,name,message", [
    (b"GIF89a" + b"\x00" * 20, "x.gif", "гана жүктөсө болот"),
    (b"just text", "fake.png", "сүрөтүнө окшобойт"),
    (PNG, "mismatch.jpg", "сүрөтүнө окшобойт"),
    (b"", "empty.png", "Файл бош"),
])
def test_upload_rejected(app, client, login, conn, quiz_set_id, content, name, message):
    login()
    before = len(repo.list_questions(conn, quiz_set_id))
    response = upload(client, f"/admin/sets/{quiz_set_id}/questions", content, name)
    assert response.status_code == 422
    assert message in response.get_data(as_text=True)
    assert len(repo.list_questions(conn, quiz_set_id)) == before
    assert files_in(app) == []


def test_upload_too_large(app, client, login, quiz_set_id):
    app.config["MAX_IMAGE_SIZE"] = 100
    login()
    response = upload(client, f"/admin/sets/{quiz_set_id}/questions", PNG + b"\x00" * 200, "big.png")
    assert response.status_code == 422 and "МБдан чоң" in response.get_data(as_text=True)
    assert files_in(app) == []


def test_replace_and_remove_image(app, client, login, conn, quiz_set_id):
    login()
    qid = repo.list_questions(conn, quiz_set_id)[0]["id"]
    edit = f"/admin/questions/{qid}/edit"
    upload(client, edit, PNG, "first.png")
    first = repo.get_question(conn, qid)["image_url"]
    page = client.get(edit).get_data(as_text=True)
    assert first in page and "Сүрөттү алмаштыруу" in page

    upload(client, edit, JPEG, "second.jpg")
    second = repo.get_question(conn, qid)["image_url"]
    assert second != first and files_in(app) == [second.rsplit("/", 1)[1]]  # старый файл удалён

    client.post(edit, data={"prompt": "Солнце — звезда", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d"})  # без файла — сохраняется
    assert repo.get_question(conn, qid)["image_url"] == second

    client.post(edit, data={"prompt": "Солнце — звезда", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d", "remove_image": "1"})
    assert repo.get_question(conn, qid)["image_url"] is None and files_in(app) == []
    assert "Сүрөт жүктөлгөн жок" in client.get(edit).get_data(as_text=True)


def test_delete_question_removes_file(app, client, login, conn, quiz_set_id):
    login()
    qid = repo.list_questions(conn, quiz_set_id)[0]["id"]
    upload(client, f"/admin/questions/{qid}/edit", PNG, "p.png")
    client.post(f"/admin/questions/{qid}/delete")
    assert files_in(app) == []


def test_image_shown_in_game_question(app, client, login, conn, quiz_set_id):
    from tests.sockets.helpers import create_room, host_client, join_player
    login()
    qid = repo.list_questions(conn, quiz_set_id)[0]["id"]
    upload(client, f"/admin/questions/{qid}/edit", PNG, "p.png")
    room = create_room(client, conn, quiz_set_id)
    host = host_client(app, client, room)
    player = join_player(app, room["pin"], "Зритель")
    host.emit("start_game")
    question = player.wait_for("question_started")["question"]
    assert question["image_url"] == repo.get_question(conn, qid)["image_url"]


def test_uploaded_file_route_rejects_traversal(client):
    assert client.get("/uploads/questions/..%2Fconfig.py").status_code == 404
    assert client.get("/uploads/questions/evil.html").status_code == 404


def test_full_cleanup_removes_orphan_files_only(app, client, login, conn, quiz_set_id):
    login()
    qid = repo.list_questions(conn, quiz_set_id)[0]["id"]
    upload(client, f"/admin/questions/{qid}/edit", PNG, "keep.png")
    orphan = Path(app.config["UPLOAD_FOLDER"]) / "questions" / ("a" * 32 + ".png")
    orphan.write_bytes(PNG)
    client.post("/admin/history/full-cleanup", data={"confirm_word": "ӨЧҮРҮҮ"})
    assert files_in(app) == [repo.get_question(conn, qid)["image_url"].rsplit("/", 1)[1]]
