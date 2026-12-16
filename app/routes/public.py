"""Публичные маршруты: главная, вход в игру по PIN/QR, экран игрока, изображения и JSON API /api/v1."""
from __future__ import annotations

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, send_from_directory, url_for

from .. import helpers
from ..auth import admin_required
from ..db import get_db
from ..db import repositories as repo
from ..game import service as game_service
from ..helpers import AppError, NotFoundError, error_response, success_response
from ..management import get_owned_room


# ======================================================================
# Страницы участника
# ======================================================================
main_bp = Blueprint("main", __name__)


@main_bp.get("/")
def index():
    """Главная страница."""
    return render_template("public/index.html")


@main_bp.get("/join")
def join():
    """Ввод PIN. С параметром ?pin= проверяет игру и переходит к вводу никнейма."""
    raw = request.args.get("pin")
    if raw is None:
        return render_template("public/join.html", room=None, pin="", error=None)
    try:
        pin = game_service.normalize_pin(raw)
        game_service.get_active_room(get_db(), pin)
    except AppError as err:
        return render_template("public/join.html", room=None, pin=raw[:12], error=err.message), err.status
    return redirect(url_for("main.join_pin", pin=pin))


@main_bp.get("/join/<pin>")
def join_pin(pin: str):
    """Регистрация игрока по ссылке/QR-коду: ввод никнейма."""
    try:
        pin = game_service.normalize_pin(pin)
        room = game_service.get_active_room(get_db(), pin)
    except AppError as err:
        return render_template("public/join.html", room=None, pin="", error=err.message), err.status
    return render_template("public/join.html", room=room, pin=room["pin"], error=None)


@main_bp.get("/play/<pin>")
def play(pin: str):
    """Экран игрока: комната ожидания, вопросы, результаты."""
    try:
        pin = game_service.normalize_pin(pin)
    except AppError:
        return redirect(url_for("main.join"))
    return render_template("public/play.html", pin=pin)


@main_bp.get("/uploads/questions/<name>")
def uploaded_image(name: str):
    """Изображения к вопросам из каталога загрузок (только безопасные имена файлов)."""
    if not helpers.SAFE_NAME.match(name):
        abort(404)
    folder = helpers.questions_dir(current_app.config["UPLOAD_FOLDER"])
    response = send_from_directory(folder, name, max_age=3600)
    response.headers["Content-Security-Policy"] = "default-src 'none'"
    return response


# ======================================================================
# JSON API
# ======================================================================
api_bp = Blueprint("api", __name__, url_prefix="/api/v1")


@api_bp.get("/rooms/<pin>")
def room_info(pin: str):
    """Публичная информация об активной игре."""
    pin = game_service.normalize_pin(pin)
    conn = get_db()
    room = game_service.get_active_room(conn, pin)
    return success_response({
        "pin": room["pin"], "status": room["status"], "set_title": room["set_title"],
        "game_type": room["game_type"], "player_count": repo.count_players(conn, room["id"]),
    })


@api_bp.post("/rooms/<pin>/players")
def register_player(pin: str):
    """Регистрация игрока-гостя. Возвращает токен для подключения по Socket.IO."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response("BAD_JSON", "JSON күтүлөт", 400)
    pin = game_service.normalize_pin(pin)
    data = game_service.register_player(get_db(), pin, payload.get("nickname"))
    return success_response(data, 201)


@api_bp.get("/me")
def my_results():
    """Итоги игрока по его токену (заголовок X-Player-Token)."""
    token = request.headers.get("X-Player-Token", "")
    conn = get_db()
    player = repo.get_player_by_token(conn, token) if len(token) == 32 else None
    if player is None:
        raise NotFoundError("Оюнчу табылган жок", code="PLAYER_NOT_FOUND")
    room = repo.get_room(conn, player["room_id"])
    board = repo.leaderboard(conn, room["id"])
    me = next((row for row in board if row["id"] == player["id"]), None)
    return success_response({
        "player": {"id": player["id"], "nickname": player["nickname"], "avatar": player["avatar"]},
        "room": {"pin": room["pin"], "status": room["status"], "set_title": room["set_title"],
                 "game_type": room["game_type"]},
        "standing": me,
        "total_players": len(board),
        "top": board[:10],
        "answers": repo.player_answers(conn, player["id"]) if room["status"] == "finished" else [],
    })


@api_bp.get("/admin/rooms/<int:room_id>/leaderboard")
@admin_required
def room_leaderboard(room_id: int):
    """Полный рейтинг игры (только для её ведущего)."""
    conn = get_db()
    room = get_owned_room(conn, room_id, g.admin["id"])
    board = repo.leaderboard(conn, room_id)
    return success_response({"room": {"id": room["id"], "pin": room["pin"], "status": room["status"]},
                             "leaderboard": board, "total_players": len(board)})
