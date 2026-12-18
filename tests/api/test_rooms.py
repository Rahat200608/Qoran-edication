"""Этап 4: игровые комнаты, PIN, QR-код."""
from app.game import service as room_service


def _create_room(client, set_id):
    response = client.post("/admin/rooms", data={"set_id": set_id})
    assert response.status_code == 302
    return int(response.headers["Location"].split("/rooms/")[1].split("/")[0])


def test_create_room_and_host_page(client, login, conn, rebus_set_id):
    login()
    room_id = _create_room(client, rebus_set_id)
    room = conn.execute("SELECT pin, status FROM rooms WHERE id = ?", (room_id,)).fetchone()
    assert len(room["pin"]) == 6 and room["pin"].isdigit() and room["status"] == "lobby"
    page = client.get(f"/admin/rooms/{room_id}/host").get_data(as_text=True)
    assert room["pin"][:3] in page and f"/join/{room['pin']}" in page


def test_qr_code_svg(client, login, rebus_set_id):
    login()
    room_id = _create_room(client, rebus_set_id)
    response = client.get(f"/admin/rooms/{room_id}/qr.svg")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"
    assert response.get_data(as_text=True).lstrip().startswith(("<?xml", "<svg"))


def test_empty_set_cannot_start(client, login, conn, admin_id):
    from app.db import repositories as repo
    empty_id = repo.create_set(conn, admin_id, "Пустой", None, "rebus")
    login()
    response = client.post("/admin/rooms", data={"set_id": empty_id})
    assert response.status_code == 422


def test_join_by_pin_flow(client, login, conn, rebus_set_id):
    login()
    room_id = _create_room(client, rebus_set_id)
    pin = conn.execute("SELECT pin FROM rooms WHERE id = ?", (room_id,)).fetchone()["pin"]
    response = client.get(f"/join?pin={pin[:3]}+{pin[3:]}")
    assert response.status_code == 302 and response.headers["Location"].endswith(f"/join/{pin}")
    assert client.get(f"/join/{pin}").status_code == 200
    assert client.get("/join?pin=000000").status_code == 404
    assert client.get("/join?pin=12").status_code == 422


def test_close_room(client, login, conn, rebus_set_id):
    login()
    room_id = _create_room(client, rebus_set_id)
    client.post(f"/admin/rooms/{room_id}/close")
    status = conn.execute("SELECT status FROM rooms WHERE id = ?", (room_id,)).fetchone()["status"]
    assert status == "aborted"


def test_join_base_url():
    assert room_service.join_base_url("https://quiz.school.ru/", "http://localhost:5000/") == "https://quiz.school.ru"
    assert room_service.join_base_url("", "http://10.0.0.5:5000/") == "http://10.0.0.5:5000"
    local = room_service.join_base_url("", "http://localhost:5000/")
    assert local.startswith("http://") and local.endswith(":5000")


def test_join_url_follows_public_address_of_the_site():
    """Кабинет открыт в интернете: ссылка ведёт на этот же сайт, даже если PUBLIC_BASE_URL ошибочен."""
    site = "https://qoran.up.railway.app/"
    assert room_service.join_base_url("https://railway.com/project/abc", site) == "https://qoran.up.railway.app"
    assert room_service.join_base_url("https://", site) == "https://qoran.up.railway.app"
    assert room_service.join_base_url("", site) == "https://qoran.up.railway.app"


def test_public_base_url_is_normalized_for_local_admin():
    local = "http://localhost:5000/"
    assert room_service.join_base_url("quiz.school.kg", local) == "https://quiz.school.kg"
    assert room_service.join_base_url(" https://quiz.school.kg/ ", local) == "https://quiz.school.kg"
    assert not room_service.join_base_url("https://", local).startswith("https://")


def test_pin_normalization():
    assert room_service.normalize_pin(" 123 456 ") == "123456"
