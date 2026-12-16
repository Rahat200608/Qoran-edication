"""Изображения во внешнем хранилище Cloudinary (на имитации: настоящий сервис не вызывается)."""
import io

import pytest

from app.db import repositories as repo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
CLOUD = "https://res.cloudinary.com/demo/image/upload/v1700000000/"


class FakeUploader:
    """Подменяет cloudinary.uploader: запоминает загрузки и удаления."""

    def __init__(self):
        self.uploaded: dict[str, bytes] = {}
        self.destroyed: list[str] = []

    def upload(self, stream, folder, public_id, **_kw):
        full_id = f"{folder}/{public_id}"
        self.uploaded[full_id] = stream.read()
        return {"secure_url": f"{CLOUD}{full_id}.png", "public_id": full_id}

    def destroy(self, public_id, **_kw):
        self.destroyed.append(public_id)
        return {"result": "ok"}


@pytest.fixture
def cloud(app, monkeypatch):
    from app import helpers
    fake = FakeUploader()
    app.config["CLOUDINARY_URL"] = "cloudinary://key:secret@demo"
    monkeypatch.setattr(helpers, "_cloudinary", lambda _config: fake)
    return fake


def upload(client, url, filename="a.png", **fields):
    data = {"prompt": "Солнце — звезда", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d", **fields, "image": (io.BytesIO(PNG), filename)}
    return client.post(url, data=data, content_type="multipart/form-data")


def last_question(conn, set_id):
    return conn.execute("SELECT * FROM questions WHERE set_id = ? ORDER BY position DESC LIMIT 1",
                        (set_id,)).fetchone()


def test_upload_goes_to_cloudinary_with_public_id(app, client, login, conn, quiz_set_id, cloud):
    login()
    assert upload(client, f"/admin/sets/{quiz_set_id}/questions").status_code == 302
    question = last_question(conn, quiz_set_id)
    assert question["image_url"].startswith(CLOUD + "quranquest/questions/")
    assert question["image_public_id"] in cloud.uploaded
    assert cloud.uploaded[question["image_public_id"]] == PNG


def test_shared_image_deleted_only_when_unused(app, client, login, conn, admin_id, quiz_set_id, cloud):
    """Картинка, на которую ссылается вопрос другой игры, не удаляется вместе с первой игрой."""
    login()
    upload(client, f"/admin/sets/{quiz_set_id}/questions")
    first = last_question(conn, quiz_set_id)
    other_set = repo.create_set(conn, admin_id, "Другая игра", None, "quiz")
    repo.create_question(conn, other_set, {"prompt": "Копия", "correct_option": 1, "time_limit": 20, "points": 100,
                                           "image_url": first["image_url"],
                                           "image_public_id": first["image_public_id"]})
    client.post(f"/admin/sets/{quiz_set_id}/delete")
    assert repo.get_set(conn, quiz_set_id) is None
    assert cloud.destroyed == []  # другая игра всё ещё использует файл
    question = repo.list_questions(conn, other_set)[0]
    client.post(f"/admin/questions/{question['id']}/delete")
    assert cloud.destroyed == [first["image_public_id"]]


def test_replacing_image_removes_old_one(app, client, login, conn, quiz_set_id, cloud):
    login()
    upload(client, f"/admin/sets/{quiz_set_id}/questions")
    question = last_question(conn, quiz_set_id)
    response = upload(client, f"/admin/questions/{question['id']}/edit", "b.png")
    assert response.status_code == 302
    updated = repo.get_question(conn, question["id"])
    assert updated["image_public_id"] != question["image_public_id"]
    assert cloud.destroyed == [question["image_public_id"]]


def test_foreign_links_are_never_deleted(app, conn, cloud):
    from app import helpers
    with app.test_request_context():
        assert helpers.public_id_for("https://res.cloudinary.com/demo/image/upload/v1/other/x.png",
                                     app.config) is None
        assert helpers.public_id_for("https://example.com/x.png", app.config) is None
        assert helpers.delete_if_unreferenced(conn, "https://example.com/x.png", "unused") is False
    assert cloud.destroyed == []


def test_migrate_images_command(app, client, login, conn, quiz_set_id, cloud, monkeypatch, tmp_path):
    """Локальные файлы переносятся в облако, ссылки в вопросах меняются, сами файлы остаются."""
    app.config["CLOUDINARY_URL"] = ""
    login()
    upload(client, f"/admin/sets/{quiz_set_id}/questions")
    local = last_question(conn, quiz_set_id)["image_url"]
    assert local.startswith("/uploads/questions/")
    app.config["CLOUDINARY_URL"] = "cloudinary://key:secret@demo"

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1): return PNG[:n]
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=0: Response())
    result = app.test_cli_runner().invoke(args=["migrate-images"])
    assert result.exit_code == 0, result.output
    assert "Перенесено: 1" in result.output
    question = last_question(conn, quiz_set_id)
    assert question["image_url"].startswith(CLOUD) and question["image_public_id"]
    from pathlib import Path
    assert (Path(app.config["UPLOAD_FOLDER"]) / "questions" / local.rsplit("/", 1)[1]).is_file()
