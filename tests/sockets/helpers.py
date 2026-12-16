"""Помощники для сценарных тестов Socket.IO."""
from __future__ import annotations

import time
from typing import Any

from app import socketio


class Client:
    """Обёртка над socketio.test_client с накоплением событий."""

    def __init__(self, app, flask_client=None):
        self.sio = socketio.test_client(app, flask_test_client=flask_client)
        self.events: list[dict[str, Any]] = []

    def emit(self, event: str, data: dict | None = None) -> None:
        self.sio.emit(event, data or {})

    def pull(self) -> list[dict[str, Any]]:
        if self.sio.is_connected():
            self.events.extend(self.sio.get_received())
        return self.events

    def all(self, name: str) -> list[Any]:
        return [m["args"][0] for m in self.pull() if m["name"] == name]

    def last(self, name: str) -> Any:
        items = self.all(name)
        assert items, f"событие {name} не получено; есть: {[m['name'] for m in self.events]}"
        return items[-1]

    def wait_for(self, name: str, count: int = 1, timeout: float = 3.0) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(self.all(name)) >= count:
                return self.all(name)[count - 1]
            time.sleep(0.02)
        raise AssertionError(f"не дождались {name} #{count}; есть: {[m['name'] for m in self.events]}")

    def clear(self) -> None:
        self.pull()
        self.events.clear()

    def disconnect(self) -> None:
        self.sio.disconnect()


def create_room(client, conn, set_id: int, mode: str = "manual", **settings) -> dict:
    """Создаёт комнату. По умолчанию сценарные тесты используют ручной переход между вопросами
    (в приложении по умолчанию — автоматический); mode="auto" включает автоматический."""
    client.post("/admin/login", data={"username": "admin", "password": "admin12345"})
    response = client.post("/admin/rooms", data={"set_id": set_id})
    room_id = int(response.headers["Location"].split("/rooms/")[1].split("/")[0])
    form = {"base_points": 500, "speed_bonus_enabled": "1", "speed_bonus_max": 500,
            "advance_mode": mode, "advance_delay": 3, **settings}
    client.post(f"/admin/rooms/{room_id}/settings", data=form)
    pin = conn.execute("SELECT pin FROM rooms WHERE id = ?", (room_id,)).fetchone()["pin"]
    return {"id": room_id, "pin": pin}


def join_player(app, pin: str, nickname: str) -> Client:
    data = app.test_client().post(f"/api/v1/rooms/{pin}/players",
                                  json={"nickname": nickname}).get_json()["data"]
    player = Client(app)
    player.token = data["token"]
    player.player_id = data["player_id"]
    player.emit("player_join", {"pin": pin, "token": data["token"]})
    player.wait_for("joined")
    return player


def host_client(app, client, room) -> Client:
    host = Client(app, client)
    host.emit("host_join", {"room_id": room["id"]})
    host.wait_for("host_state")
    return host
