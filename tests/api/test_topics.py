"""Темы (тематические блоки): создание, переименование, удаление; набор привязан к теме."""
from app.db import repositories as repo


def test_dashboard_shows_topics_with_rebus_and_quiz(client, login):
    login()
    page = client.get("/admin/").get_data(as_text=True)
    for text in ("Куран", "Фикх", "Акыйда", "Жаңы ребус", "Жаңы тест", "Куран: ребус", "Куран: тест"):
        assert text in page


def test_topic_create_edit_delete(client, login, conn):
    login()
    assert client.post("/admin/topics/new", data={"title": "С"}).status_code == 422
    assert client.post("/admin/topics/new", data={"title": "Куран"}).status_code == 422  # уже есть
    assert client.post("/admin/topics/new", data={"title": "Сийрат", "description": "Пайгамбардын өмүрү"}).status_code == 302
    topic = [t for t in repo.list_topics(conn) if t["title"] == "Сийрат"][0]
    assert topic["position"] == 4
    assert client.post(f"/admin/topics/{topic['id']}/edit", data={"title": "Сийра"}).status_code == 302
    assert repo.get_topic(conn, topic["id"])["title"] == "Сийра"

    set_id = repo.create_set(conn, 1, "Сийра: тест", None, "quiz", topic["id"])
    client.post(f"/admin/topics/{topic['id']}/delete")
    assert repo.get_topic(conn, topic["id"]) is None and repo.get_set(conn, set_id) is None


def test_topic_with_active_game_is_not_deleted(client, login, conn, rebus_set_id):
    login()
    client.post("/admin/rooms", data={"set_id": rebus_set_id})
    page = client.post("/admin/topics/1/delete", follow_redirects=True).get_data(as_text=True)
    assert "оюн жүрүп жатат" in page and repo.get_topic(conn, 1) is not None


def test_quiz_question_add_and_delete(client, login, conn, quiz_set_id):
    login()
    before = len(repo.list_questions(conn, quiz_set_id))
    response = client.post(f"/admin/sets/{quiz_set_id}/questions", data={
        "prompt": "Жаңы суроо", "option_1": "а", "option_2": "б", "option_3": "в", "option_4": "г",
        "correct_option": "3"})
    assert response.status_code == 302
    question = repo.list_questions(conn, quiz_set_id)[-1]
    assert (question["option_3"], question["correct_option"]) == ("в", 3)
    client.post(f"/admin/questions/{question['id']}/delete")
    assert len(repo.list_questions(conn, quiz_set_id)) == before


def test_open_admin_mode_without_login(database, tmp_path):
    """Логин и пароль пока не заданы: администратор создаётся сам, кабинет открыт без входа."""
    from app import create_app
    open_app = create_app("testing", {"DATABASE": database, "UPLOAD_FOLDER": str(tmp_path / "up"),
                                      "ADMIN_USERNAME": "", "ADMIN_PASSWORD": "", "ADMIN_LOGIN_DISABLED": True})
    client = open_app.test_client()
    page = client.get("/admin/")
    assert page.status_code == 200 and "Куран: тест" in page.get_data(as_text=True)
    assert "Чыгуу" in page.get_data(as_text=True)


def test_admin_credentials_follow_environment(database, tmp_path):
    """Сменили ADMIN_USERNAME / ADMIN_PASSWORD и перезапустили сайт — входят с новыми данными."""
    from app import create_app

    def start(username, password):
        app = create_app("testing", {"DATABASE": database, "UPLOAD_FOLDER": str(tmp_path / "up"),
                                     "ADMIN_USERNAME": username, "ADMIN_PASSWORD": password})
        return app.test_client()

    def login(client, username, password):
        client.get("/admin/login")
        with client.session_transaction() as sess:
            token = sess.get("csrf_token")
        return client.post("/admin/login", data={"username": username, "password": password, "csrf_token": token})

    client = start("ustaz", "first-password-1")
    assert login(client, "ustaz", "first-password-1").status_code == 302
    client = start("mugalim", "second-password-2")
    assert login(client, "ustaz", "first-password-1").status_code == 401
    assert login(client, "mugalim", "second-password-2").status_code == 302
