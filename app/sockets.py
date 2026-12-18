"""Обработчики Socket.IO: только валидация данных и вызов game.service.

Контракт событий описан в .claude/skills/realtime-game/SKILL.md и в static/js/socket-client.js.
Модуль регистрирует обработчики при импорте (декораторы @socketio.on).
"""
from __future__ import annotations

from functools import wraps
from typing import Any, Callable

from flask import current_app, request, session
from flask_socketio import emit

from . import socketio
from .db import get_db
from .game import service as game_service
from .game.state import game_manager
from .helpers import AppError


# ======================================================================
# События
# ======================================================================
def _safe(handler: Callable[[dict[str, Any]], None]):
    """Обёртка: rate limit, проверка формата данных, перевод ошибок в error_message."""
    @wraps(handler)
    def wrapped(data: Any = None):
        sid = request.sid
        if not game_manager.allow(sid):
            emit("error_message", {"code": "RATE_LIMIT", "message": "Суроо-талап өтө көп"}, to=sid)
            return
        if data is None:
            data = {}
        if not isinstance(data, dict):
            emit("error_message", {"code": "BAD_PAYLOAD", "message": "Маалымат туура эмес"}, to=sid)
            return
        try:
            handler(data)
        except AppError as err:
            emit("error_message", {"code": err.code, "message": err.message}, to=sid)
        except Exception:  # noqa: BLE001 — клиент не должен видеть трассировку
            current_app.logger.exception("Ошибка в обработчике %s", handler.__name__)
            emit("error_message", {"code": "SERVER_ERROR", "message": "Сервердин катасы"}, to=sid)
    return wrapped


@socketio.on("connect")
def on_connect(auth: Any = None) -> bool:
    return True


@socketio.on("disconnect")
def on_disconnect(*_args: Any) -> None:
    try:
        game_service.handle_disconnect(get_db(), request.sid)
    except Exception:  # noqa: BLE001
        current_app.logger.exception("Ошибка при отключении")


@socketio.on("host_join")
@_safe
def on_host_join(data: dict[str, Any]) -> None:
    game_service.host_join(get_db(), request.sid, session.get("admin_id"), data.get("room_id"))


@socketio.on("player_join")
@_safe
def on_player_join(data: dict[str, Any]) -> None:
    game_service.player_join(get_db(), request.sid, data.get("pin"), data.get("token"))


@socketio.on("start_game")
@_safe
def on_start_game(data: dict[str, Any]) -> None:
    game_service.start_game(get_db(), request.sid, data.get("reader_id"))


@socketio.on("next_question")
@_safe
def on_next_question(data: dict[str, Any]) -> None:
    game_service.next_question(get_db(), request.sid, data.get("reader_id"))


@socketio.on("skip_question")
@_safe
def on_skip_question(_data: dict[str, Any]) -> None:
    game_service.skip_question(get_db(), request.sid)


@socketio.on("finish_game")
@_safe
def on_finish_game(_data: dict[str, Any]) -> None:
    game_service.finish_game(get_db(), request.sid)


@socketio.on("kick_player")
@_safe
def on_kick_player(data: dict[str, Any]) -> None:
    game_service.kick_player(get_db(), request.sid, data.get("player_id"))


@socketio.on("submit_answer")
@_safe
def on_submit_answer(data: dict[str, Any]) -> None:
    game_service.submit_answer(get_db(), request.sid, data)


@socketio.on("judge_reading")
@_safe
def on_judge_reading(data: dict[str, Any]) -> None:
    game_service.judge_reading(get_db(), request.sid, data.get("player_id"), data.get("verdict"))
