"""Фабрика приложения ECO QUEST и экземпляр Socket.IO."""
from __future__ import annotations

import logging

from flask import Flask, render_template, request
from flask_socketio import SocketIO

from werkzeug.middleware.proxy_fix import ProxyFix

from config import CONFIGS, production_problems

# async_mode="threading" + simple-websocket: работает без eventlet/gevent.
# Создаётся до импорта модулей, которые на него ссылаются (sockets, game.service).
socketio = SocketIO(async_mode="threading")


def create_app(config_name: str = "development", overrides: dict | None = None) -> Flask:
    """Создаёт и настраивает экземпляр Flask-приложения."""
    from . import db, helpers, sockets  # noqa: F401 — sockets регистрирует обработчики при импорте
    from .routes import register_blueprints

    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(CONFIGS.get(config_name, CONFIGS["development"]))
    if overrides:
        app.config.update(overrides)
    if config_name == "production":
        problems = production_problems(app.config)
        if problems:
            raise RuntimeError("Сервер не запущен:\n  - " + "\n  - ".join(problems))
    if app.config.get("TRUST_PROXY"):
        # адрес клиента, https и домен берутся из заголовков прокси Render (ровно один прокси)
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    logging.basicConfig(level=logging.INFO)
    helpers.init_security(app)
    db.init_app(app)
    register_blueprints(app)
    socketio.init_app(app)
    _register_error_handlers(app)
    _register_healthcheck(app)
    return app


def _register_healthcheck(app: Flask) -> None:
    """GET /healthz — Railway и Render проверяют, что сайт жив и база отвечает."""
    from .db import get_db

    @app.get("/healthz")
    def healthz():
        try:
            get_db().execute("SELECT 1").fetchone()
        except Exception:  # noqa: BLE001
            app.logger.exception("Проверка базы не прошла")
            return {"status": "error", "database": "unavailable"}, 503
        return {"status": "ok"}


def _wants_json() -> bool:
    return request.path.startswith("/api/")


def _register_error_handlers(app: Flask) -> None:
    from .helpers import AppError, error_response

    @app.errorhandler(AppError)
    def handle_app_error(err: AppError):
        if _wants_json():
            return error_response(err.code, err.message, err.status)
        return render_template("public/error.html", status=err.status, message=err.message), err.status

    def _http_error(status: int, default_message: str):
        def handler(err):
            message = getattr(err, "description", None) or default_message
            if status >= 500:
                app.logger.exception("Внутренняя ошибка: %s", err)
                message = default_message
            if _wants_json():
                return error_response(f"HTTP_{status}", message, status)
            return render_template("public/error.html", status=status, message=message), status
        return handler

    app.register_error_handler(400, _http_error(400, "Суроо-талап туура эмес"))
    app.register_error_handler(403, _http_error(403, "Кирүүгө тыюу салынган"))
    app.register_error_handler(404, _http_error(404, "Барак табылган жок"))
    app.register_error_handler(405, _http_error(405, "Бул ыкма колдоого алынбайт"))
    app.register_error_handler(413, _http_error(413, "Файл же суроо-талап өтө чоң"))
    app.register_error_handler(500, _http_error(500, "Сервердин ички катасы"))
