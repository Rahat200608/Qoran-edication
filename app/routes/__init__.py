"""Маршруты: регистрация Blueprints и общих переменных шаблонов."""
from flask import Flask


def register_blueprints(app: Flask) -> None:
    """Подключает Blueprints приложения."""
    from .. import auth
    from ..helpers import photo_path, plural
    from ..management import GAME_TYPE_LABELS
    from . import admin, public

    app.before_request(auth.load_current_admin)
    app.jinja_env.globals["GAME_TYPES"] = GAME_TYPE_LABELS
    app.jinja_env.globals["GAME_ICONS"] = {"rebus": "puzzle", "quiz": "question", "reading": "book"}
    app.jinja_env.globals["GAME_ABOUT"] = {
        "rebus": "Шифрленген сөздү табып, экрандагы клавиатура менен жазышат.",
        "quiz": "Төрт варианттын ичинен туура жоопту тандашат: А, Б, В же Г.",
        "reading": "Текст бир аз убакытка көрүнөт да жоголот — тез окуп, ал боюнча суроого жооп беришет.",
    }
    app.jinja_env.filters["plural"] = plural
    app.jinja_env.globals["photo_path"] = photo_path
    app.jinja_env.globals["ROOM_STATUSES"] = {
        "lobby": "Күтүү", "running": "Оюн жүрүп жатат", "finished": "Бүттү", "aborted": "Токтотулду",
    }

    app.register_blueprint(public.main_bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(public.api_bp)
