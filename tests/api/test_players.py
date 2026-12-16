"""Этап 5: регистрация игроков и комната ожидания."""
import pytest

from app import socketio


@pytest.fixture
def room(client, login, conn, rebus_set_id):
    login()
    response = client.post("/admin/rooms", data={"set_id": rebus_set_id})
    room_id = int(response.headers["Location"].split("/rooms/")[1].split("/")[0])
    pin = conn.execute("SELECT pin FROM rooms WHERE id = ?", (room_id,)).fetchone()["pin"]
    return {"id": room_id, "pin": pin}


def register(client, pin, nickname):
    return client.post(f"/api/v1/rooms/{pin}/players", json={"nickname": nickname})


def test_room_info(client, room):
    data = client.get(f"/api/v1/rooms/{room['pin']}").get_json()
    assert data["ok"] and data["data"]["status"] == "lobby" and data["data"]["player_count"] == 0
    missing = client.get("/api/v1/rooms/000000").get_json()
    assert missing == {"ok": False, "error": {"code": "ROOM_NOT_FOUND",
                                              "message": "Мындай PIN менен оюн табылган жок же ал бүтүп калган"}}


def test_register_player(client, room):
    response = register(client, room["pin"], "  Аня   К ")
    assert response.status_code == 201
    data = response.get_json()["data"]
    assert data["nickname"] == "Аня К" and len(data["token"]) == 32 and data["avatar"]


@pytest.mark.parametrize("nickname", ["", "А", "x" * 21, "<b>", "😀😀😀", None, 123])
def test_register_rejects_bad_nickname(client, room, nickname):
    response = register(client, room["pin"], nickname)
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "BAD_NICKNAME"


def test_register_duplicate_nickname_case_insensitive(client, room):
    assert register(client, room["pin"], "Петя").status_code == 201
    response = register(client, room["pin"], "петя")
    assert response.status_code == 409 and response.get_json()["error"]["code"] == "NICKNAME_TAKEN"


def test_register_requires_json(client, room):
    response = client.post(f"/api/v1/rooms/{room['pin']}/players", data="nickname=x")
    assert response.status_code == 400


def test_register_room_full(app, client, room):
    app.config["MAX_PLAYERS_PER_ROOM"] = 1
    assert register(client, room["pin"], "Один").status_code == 201
    assert register(client, room["pin"], "Два").status_code == 409


def test_lobby_over_socket(app, client, room):
    host = socketio.test_client(app, flask_test_client=client)
    host.emit("host_join", {"room_id": room["id"]})
    state = next(m for m in host.get_received() if m["name"] == "host_state")["args"][0]
    assert state["phase"] == "lobby" and state["players"] == []

    token = register(app.test_client(), room["pin"], "Маша").get_json()["data"]["token"]
    player = socketio.test_client(app)
    player.emit("player_join", {"pin": room["pin"], "token": token})
    joined = next(m for m in player.get_received() if m["name"] == "joined")["args"][0]
    assert joined["player"]["nickname"] == "Маша" and joined["state"]["phase"] == "lobby"

    lists = [m["args"][0] for m in host.get_received() if m["name"] == "player_list"]
    assert lists[-1]["count"] == 1 and lists[-1]["players"][0]["connected"] is True

    player.disconnect()
    lists = [m["args"][0] for m in host.get_received() if m["name"] == "player_list"]
    assert lists[-1]["players"][0]["connected"] is False


def test_player_join_with_bad_token(app, room):
    player = socketio.test_client(app)
    player.emit("player_join", {"pin": room["pin"], "token": "f" * 32})
    errors = [m["args"][0] for m in player.get_received() if m["name"] == "error_message"]
    assert errors and errors[0]["code"] == "BAD_TOKEN"


def test_host_join_requires_admin(app, room):
    stranger = socketio.test_client(app)
    stranger.emit("host_join", {"room_id": room["id"]})
    errors = [m["args"][0] for m in stranger.get_received() if m["name"] == "error_message"]
    assert errors[0]["code"] == "UNAUTHORIZED"
