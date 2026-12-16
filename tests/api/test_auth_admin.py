"""Этап 3: вход администратора, защита панели, наборы и вопросы."""
from app import create_app
from app.auth import login_limiter


def test_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "Quran Quest" in page and "ECO QUEST" not in page and 'lang="ky"' in page
    for text in ("Оку.", "Ойно.", "Үйрөн.", "Оюнга кошулуу", "Администратор үчүн кирүү"):
        assert text in page


def test_admin_pages_require_login(client):
    for url in ("/admin/", "/admin/history", "/admin/sets/1", "/admin/sets/new"):
        response = client.get(url)
        assert response.status_code == 302
        assert "/admin/login" in response.headers["Location"]


def test_login_success_and_logout(client, login):
    response = login()
    assert response.status_code == 302 and response.headers["Location"].endswith("/admin/")
    assert client.get("/admin/").status_code == 200
    client.post("/admin/logout")
    assert client.get("/admin/").status_code == 302


def test_login_wrong_password(client, login):
    response = login(password="wrong-password")
    assert response.status_code == 401
    assert "Логин же сырсөз туура эмес" in response.get_data(as_text=True)


def test_login_rate_limited(client, login):
    login_limiter.reset("127.0.0.1")
    for _ in range(5):
        login(password="nope-nope")
    response = login()  # даже верный пароль блокируется
    assert response.status_code == 429
    login_limiter.reset("127.0.0.1")


def test_open_redirect_blocked(client):
    response = client.post("/admin/login?next=https://evil.example/",
                           data={"username": "admin", "password": "admin12345"})
    assert response.headers["Location"].endswith("/admin/")


def test_csrf_required_when_enabled(tmp_path):
    app = create_app("testing", {"DATABASE": str(tmp_path / "c.db"), "CSRF_ENABLED": True})
    client = app.test_client()
    response = client.post("/admin/login", data={"username": "admin", "password": "admin12345"})
    assert response.status_code == 400
    client.get("/admin/login")
    with client.session_transaction() as sess:
        token = sess["_csrf"]
    response = client.post("/admin/login",
                           data={"username": "admin", "password": "admin12345", "csrf_token": token})
    assert response.status_code == 302


def test_create_set_and_questions(client, login, conn):
    login()
    response = client.post("/admin/sets/new", data={"title": "Т", "game_type": "rebus", "topic_id": "1"})
    assert response.status_code == 422  # короткое название
    response = client.post("/admin/sets/new", data={"title": "Новые ребусы", "game_type": "rebus"})
    assert response.status_code == 422  # без темы
    response = client.post("/admin/sets/new", data={"title": "Новые ребусы", "game_type": "rebus", "topic_id": "2"})
    assert response.status_code == 302
    set_id = int(response.headers["Location"].rsplit("/", 1)[-1])
    assert conn.execute("SELECT topic_id FROM question_sets WHERE id = ?", (set_id,)).fetchone()[0] == 2

    bad = client.post(f"/admin/sets/{set_id}/questions", data={"prompt": "", "correct_answer": ""})
    assert bad.status_code == 422
    ok = client.post(f"/admin/sets/{set_id}/questions",
                     data={"prompt": "5НИЦА", "correct_answer": "пятница",
                           "accepted_answers": "Пятница, пятница!", "time_limit": "20"})
    assert ok.status_code == 302
    row = conn.execute("SELECT prompt, accepted_answers, time_limit FROM questions WHERE set_id = ?",
                       (set_id,)).fetchone()
    assert (row["prompt"], row["accepted_answers"], row["time_limit"]) == ("5НИЦА", "Пятница|пятница!", 20)
    page = client.get(f"/admin/sets/{set_id}").get_data(as_text=True)
    assert "5НИЦА" in page


def test_quiz_question_validation(client, login, quiz_set_id):
    login()
    response = client.post(f"/admin/sets/{quiz_set_id}/questions", data={"prompt": "Земля круглая"})
    assert response.status_code == 422
    response = client.post(f"/admin/sets/{quiz_set_id}/questions",
                           data={"prompt": "Земля круглая", "correct_option": "1", "option_1": "a"})
    assert response.status_code == 422  # не все варианты
    response = client.post(f"/admin/sets/{quiz_set_id}/questions",
                           data={"prompt": "Земля круглая", "correct_option": "1", "option_1": "a", "option_2": "b", "option_3": "c", "option_4": "d"})
    assert response.status_code == 302


def test_image_url_must_be_safe(client, login, rebus_set_id):
    login()
    response = client.post(f"/admin/sets/{rebus_set_id}/questions",
                           data={"prompt": "X", "correct_answer": "x", "image_url": "javascript:alert(1)"})
    assert response.status_code == 422


def test_other_admin_cannot_edit_set(client, conn, rebus_set_id):
    from app.db import repositories as repo
    from app.auth import hash_password
    repo.create_admin(conn, "teacher2", hash_password("password123"))
    client.post("/admin/login", data={"username": "teacher2", "password": "password123"})
    assert client.get(f"/admin/sets/{rebus_set_id}").status_code == 403
    assert client.post(f"/admin/sets/{rebus_set_id}/delete").status_code == 403


def test_question_xss_is_escaped(client, login, rebus_set_id):
    login()
    client.post(f"/admin/sets/{rebus_set_id}/questions",
                data={"prompt": "<script>alert(1)</script>", "correct_answer": "x"})
    page = client.get(f"/admin/sets/{rebus_set_id}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
