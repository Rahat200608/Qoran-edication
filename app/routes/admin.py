"""Панель администратора: наборы и вопросы, проведение игр, история и итоги."""
from __future__ import annotations

from flask import Blueprint, Response, current_app, flash, g, redirect, render_template, request, url_for

from .. import helpers, management
from ..auth import admin_required
from ..db import get_db
from ..db import repositories as repo
from ..game import service as game_service
from ..helpers import AppError

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@admin_required
def _require_admin():
    """Все страницы этого Blueprint — только для администратора."""
    return None


@bp.get("/")
def dashboard():
    """Главная панель: наборы вопросов (отсюда же запускаются игры) и возврат к идущей игре."""
    conn = get_db()
    return render_template("admin/dashboard.html",
                           sets=repo.list_sets(conn, g.admin["id"]),
                           active_rooms=repo.active_rooms(conn, g.admin["id"]))


# ---------------------------------------------------------------- наборы


@bp.route("/sets/new", methods=["GET", "POST"])
def set_new():
    form, errors = dict(request.form), {}
    if request.method == "GET" and request.args.get("type") in management.GAME_TYPE_LABELS:
        form["game_type"] = request.args["type"]
    if request.method == "POST":
        try:
            data = management.validate_set_form(request.form)
        except management.FormErrors as err:
            errors = err.errors
        else:
            set_id = repo.create_set(get_db(), g.admin["id"], data["title"], data["description"],
                                     data["game_type"])
            flash("Набор создан. Добавьте вопросы.", "success")
            return redirect(url_for("admin.set_detail", set_id=set_id))
    status = 422 if errors else 200
    return render_template("admin/set_form.html", form=form, errors=errors, item=None), status


@bp.get("/sets/<int:set_id>")
def set_detail(set_id: int):
    conn = get_db()
    item = management.get_owned_set(conn, set_id, g.admin["id"])
    return render_template("admin/set_detail.html", item=item,
                           questions=repo.list_questions(conn, set_id), form={}, errors={})


@bp.route("/sets/<int:set_id>/edit", methods=["GET", "POST"])
def set_edit(set_id: int):
    conn = get_db()
    item = management.get_owned_set(conn, set_id, g.admin["id"])
    form, errors = (dict(request.form) if request.method == "POST" else dict(item)), {}
    if request.method == "POST":
        try:
            data = management.validate_set_form(request.form, require_type=False)
        except management.FormErrors as err:
            errors = err.errors
        else:
            repo.update_set(conn, set_id, data["title"], data["description"])
            flash("Набор сохранён.", "success")
            return redirect(url_for("admin.set_detail", set_id=set_id))
    status = 422 if errors else 200
    return render_template("admin/set_form.html", form=form, errors=errors, item=item), status


@bp.post("/sets/<int:set_id>/delete")
def set_delete(set_id: int):
    conn = get_db()
    item = management.get_owned_set(conn, set_id, g.admin["id"])
    images = repo.set_image_urls(conn, set_id)
    repo.delete_set(conn, set_id)
    for url in images:
        helpers.delete_if_unreferenced(conn, url, _upload_dir())
    flash(f"Набор «{item['title']}» удалён.", "success")
    return redirect(url_for("admin.dashboard"))


# ---------------------------------------------------------------- вопросы
@bp.post("/sets/<int:set_id>/questions")
def question_create(set_id: int):
    conn = get_db()
    item = management.get_owned_set(conn, set_id, g.admin["id"])
    try:
        data = management.validate_question_form(item["game_type"], request.form)
        _with_image(data, _resolve_image(None, data["image_url"]))
    except management.FormErrors as err:
        return render_template("admin/set_detail.html", item=item,
                               questions=repo.list_questions(conn, set_id),
                               form=dict(request.form), errors=err.errors), 422
    repo.create_question(conn, set_id, data)
    flash("Вопрос добавлен.", "success")
    return redirect(url_for("admin.set_detail", set_id=set_id) + "#add-question")


@bp.route("/questions/<int:question_id>/edit", methods=["GET", "POST"])
def question_edit(question_id: int):
    conn = get_db()
    question, item = management.get_owned_question(conn, question_id, g.admin["id"])
    form, errors = dict(question), {}
    if request.method == "POST":
        form = dict(request.form)
        try:
            data = management.validate_question_form(item["game_type"], request.form)
            _with_image(data, _resolve_image(question["image_url"], data["image_url"]))
        except management.FormErrors as err:
            errors = err.errors
        else:
            repo.update_question(conn, question_id, data)
            if data["image_url"] != question["image_url"]:
                helpers.delete_if_unreferenced(conn, question["image_url"], _upload_dir())
            flash("Вопрос сохранён.", "success")
            return redirect(url_for("admin.set_detail", set_id=item["id"]))
    status = 422 if errors else 200
    return render_template("admin/question_edit.html", item=item, question=question,
                           form=form, errors=errors), status


@bp.post("/questions/<int:question_id>/delete")
def question_delete(question_id: int):
    conn = get_db()
    question, item = management.get_owned_question(conn, question_id, g.admin["id"])
    repo.delete_question(conn, question_id)
    helpers.delete_if_unreferenced(conn, question["image_url"], _upload_dir())
    flash("Вопрос удалён.", "success")
    return redirect(url_for("admin.set_detail", set_id=item["id"]))


@bp.post("/questions/<int:question_id>/move")
def question_move(question_id: int):
    conn = get_db()
    _question, item = management.get_owned_question(conn, question_id, g.admin["id"])
    direction = -1 if request.form.get("direction") == "up" else 1
    repo.move_question(conn, question_id, direction)
    return redirect(url_for("admin.set_detail", set_id=item["id"]))


# ---------------------------------------------------------------- проведение игры
@bp.post("/rooms")
def room_create():
    try:
        set_id = int(request.form.get("set_id", ""))
    except ValueError:
        flash("Выберите набор вопросов.", "error")
        return redirect(url_for("admin.dashboard"))
    room = game_service.create_room(get_db(), set_id, g.admin["id"])
    flash(f"Игра создана. PIN: {room['pin']}", "success")
    return redirect(url_for("admin.room_host", room_id=room["id"]))


@bp.get("/rooms/<int:room_id>/host")
def room_host(room_id: int):
    conn = get_db()
    room = management.get_owned_room(conn, room_id, g.admin["id"])
    if room["status"] not in ("lobby", "running"):
        return redirect(url_for("admin.room_results", room_id=room_id))
    join_url = _join_url(room["pin"])
    return render_template("admin/host.html", room=room, join_url=join_url,
                           question_count=len(repo.list_questions(conn, room["set_id"])),
                           players=repo.list_players(conn, room_id))


@bp.post("/rooms/<int:room_id>/settings")
def room_settings(room_id: int):
    """Настройки баллов и перехода: можно менять только до старта игры."""
    conn = get_db()
    room = management.get_owned_room(conn, room_id, g.admin["id"])
    try:
        data = management.validate_room_settings(request.form)
    except management.FormErrors as err:
        flash("Проверьте настройки: " + "; ".join(err.errors.values()), "error")
        return redirect(url_for("admin.room_host", room_id=room_id))
    if room["status"] != "lobby" or not repo.update_room_settings(conn, room_id, data):
        flash("Игра уже началась — настройки изменить нельзя.", "error")
    else:
        flash("Настройки игры сохранены.", "success")
    return redirect(url_for("admin.room_host", room_id=room_id))


@bp.get("/rooms/<int:room_id>/qr.svg")
def room_qr(room_id: int):
    room = management.get_owned_room(get_db(), room_id, g.admin["id"])
    svg = game_service.qr_svg(_join_url(room["pin"]))
    return Response(svg, mimetype="image/svg+xml", headers={"Cache-Control": "no-store"})


@bp.post("/rooms/<int:room_id>/close")
def room_close(room_id: int):
    conn = get_db()
    room = management.get_owned_room(conn, room_id, g.admin["id"])
    if room["status"] in ("lobby", "running"):
        game_service.abort_game(room)
        flash(f"Игра {room['pin']} прервана.", "info")
    return redirect(url_for("admin.dashboard"))


@bp.get("/rooms/<int:room_id>/results")
def room_results(room_id: int):
    conn = get_db()
    room = management.get_owned_room(conn, room_id, g.admin["id"])
    stats = repo.question_stats(conn, room_id)
    return render_template("admin/results.html", room=room, stats=stats,
                           leaderboard=repo.leaderboard(conn, room_id),
                           asked=management.asked_questions(room, len(stats)))


@bp.get("/rooms/<int:room_id>/results.csv")
def room_results_csv(room_id: int):
    conn = get_db()
    room = management.get_owned_room(conn, room_id, g.admin["id"])
    total = management.asked_questions(room, len(repo.list_questions(conn, room["set_id"])))
    content = helpers.leaderboard_csv(repo.leaderboard(conn, room_id), total)
    filename = f"ecoquest_{room['pin']}_{room_id}.csv"
    return Response(content, mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@bp.get("/backup.zip")
def backup_download():
    """Резервная копия всех данных сайта: таблицы + изображения вопросов, одним ZIP-файлом."""
    from datetime import datetime

    from ..db.backup import build_backup_zip

    content, manifest = build_backup_zip(get_db(), _upload_dir())
    current_app.logger.info("Резервная копия скачана: %s", manifest["counts"])
    filename = f"ecoquest-backup-{datetime.now().strftime('%Y-%m-%d_%H-%M')}.zip"
    return Response(content, mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })


@bp.post("/rooms/<int:room_id>/delete")
def room_delete(room_id: int):
    try:
        room = management.delete_room(get_db(), g.admin["id"], room_id)
    except AppError as err:
        if err.status in (403, 404):
            raise
        flash(err.message, "error")
    else:
        flash(f"Игра {room['pin']} удалена вместе с результатами.", "success")
    return redirect(url_for("admin.history"))


# ---------------------------------------------------------------- история
@bp.get("/history")
def history():
    conn = get_db()
    return render_template("admin/history.html",
                           summary=management.summary(conn, g.admin["id"], _upload_dir()),
                           games=repo.finished_games(conn, g.admin["id"]),
                           days_choices=management.OLD_DAYS_CHOICES,
                           confirm_word=management.FULL_CLEANUP_WORD)


@bp.post("/history/clear-games")
def history_clear_games():
    count = management.clear_games(get_db(), g.admin["id"])
    flash(f"История игр очищена: удалено игр — {count}. Активные игры не затронуты.", "success")
    return redirect(url_for("admin.history"))


@bp.post("/history/clear-stats")
def history_clear_stats():
    count = management.clear_participant_stats(get_db(), g.admin["id"])
    flash(f"Статистика участников очищена: удалено участников — {count}.", "success")
    return redirect(url_for("admin.history"))


@bp.post("/history/delete-old")
def history_delete_old():
    try:
        days = management.parse_days(request.form.get("days"))
    except AppError as err:
        flash(err.message, "error")
        return redirect(url_for("admin.history"))
    count = management.delete_old(get_db(), g.admin["id"], days)
    flash(f"Удалено завершённых игр старше {days} дн.: {count}.", "success")
    return redirect(url_for("admin.history"))


@bp.post("/history/full-cleanup")
def history_full_cleanup():
    try:
        result = management.full_cleanup(get_db(), g.admin["id"], _upload_dir(),
                                              request.form.get("confirm_word", ""))
    except AppError as err:
        flash(err.message, "error")
        return redirect(url_for("admin.history"))
    flash(f"Полная очистка выполнена: игр — {result['rooms']}, неиспользуемых изображений — "
          f"{result['files']}. Наборы вопросов и активные игры сохранены.", "success")
    return redirect(url_for("admin.history"))


def _upload_dir() -> str:
    return current_app.config["UPLOAD_FOLDER"]


def _resolve_image(current_url: str | None, form_url: str | None) -> str | None:
    return management.resolve_image(request.form, request.files, current_url, form_url,
                                    _upload_dir(), current_app.config["MAX_IMAGE_SIZE"])


def _with_image(data: dict, url: str | None) -> dict:
    """Ссылка на изображение и его идентификатор во внешнем хранилище — вместе."""
    data["image_url"] = url
    data["image_public_id"] = helpers.public_id_for(url, current_app.config)
    return data


def _join_url(pin: str) -> str:
    base = game_service.join_base_url(current_app.config["PUBLIC_BASE_URL"], request.host_url)
    return base + url_for("main.join_pin", pin=pin)
