"""Вспомогательные функции ECO QUEST: ошибки и JSON-ответы, CSRF и заголовки безопасности,
загрузка изображений, выгрузка CSV."""
from __future__ import annotations

import csv
import hmac
import io
import re
import secrets
import sqlite3
from pathlib import Path
from typing import Any, Mapping

from flask import Flask, abort, current_app, jsonify, request, session
from werkzeug.datastructures import FileStorage

from .db import repositories as repo


# ======================================================================
# Ошибки и формат ответов API
# ======================================================================
class AppError(Exception):
    """Базовая доменная ошибка с кодом и HTTP-статусом."""

    status = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status:
            self.status = status


class ValidationError(AppError):
    status = 422
    code = "VALIDATION"


class NotFoundError(AppError):
    status = 404
    code = "NOT_FOUND"


class PermissionDeniedError(AppError):
    status = 403
    code = "FORBIDDEN"


class ConflictError(AppError):
    status = 409
    code = "CONFLICT"


def success_response(data: Any = None, status: int = 200):
    """JSON-ответ об успехе: {"ok": true, "data": ...}."""
    return jsonify({"ok": True, "data": data}), status


def error_response(code: str, message: str, status: int = 400):
    """JSON-ответ об ошибке: {"ok": false, "error": {...}}."""
    return jsonify({"ok": False, "error": {"code": code, "message": message}}), status


# ======================================================================
# CSRF и заголовки безопасности
# ======================================================================
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_csrf_token() -> str:
    """Возвращает CSRF-токен текущей сессии, создавая его при необходимости."""
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def _check_csrf() -> None:
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method in SAFE_METHODS:
        return
    if request.path.startswith("/socket.io"):
        return
    sent = request.headers.get("X-CSRFToken") or request.form.get("csrf_token", "")
    expected = session.get("_csrf", "")
    if not expected or not sent or not hmac.compare_digest(sent, expected):
        abort(400, description="Сессия устарела. Обновите страницу и попробуйте снова.")


def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


def init_security(app: Flask) -> None:
    """Подключает CSRF-проверку и заголовки к приложению."""
    app.before_request(_check_csrf)
    app.after_request(_security_headers)
    app.jinja_env.globals["csrf_token"] = get_csrf_token


# ======================================================================
# Загрузка изображений к вопросам
# ======================================================================
URL_PREFIX = "/uploads/questions/"
SUBDIR = "questions"
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}
SAFE_NAME = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")


def detect_image_type(head: bytes) -> str | None:
    """Тип по сигнатуре файла (не доверяем расширению и MIME из браузера)."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def questions_dir(upload_dir: str) -> Path:
    path = Path(upload_dir) / SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_question_image(file: FileStorage, upload_dir: str, max_bytes: int) -> str:
    """Проверяет и сохраняет изображение. Возвращает URL вида /uploads/questions/<имя>."""
    if file is None or not file.filename:
        raise ValidationError("Файл не выбран", code="IMAGE_MISSING")
    extension = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if extension not in ALLOWED_EXTENSIONS:
        raise ValidationError("Можно загрузить только JPG, JPEG, PNG или WebP", code="IMAGE_TYPE")
    data = file.stream.read(max_bytes + 1)
    if not data:
        raise ValidationError("Файл пустой", code="IMAGE_EMPTY")
    if len(data) > max_bytes:
        raise ValidationError(f"Файл больше {max_bytes // (1024 * 1024)} МБ", code="IMAGE_SIZE")
    kind = detect_image_type(data[:16])
    expected = "jpg" if extension in ("jpg", "jpeg") else extension
    if kind is None or kind != expected:
        raise ValidationError("Файл не похож на изображение JPG, PNG или WebP", code="IMAGE_TYPE")
    url, _public_id = store_image_bytes(data, file.filename, current_app.config, upload_dir=upload_dir)
    return url


# ---------------------------------------------------------------- хранилище изображений
# На сервере изображения хранятся в Cloudinary (CLOUDINARY_URL) — вне файловой системы Render,
# поэтому не пропадают после перезапуска. Без ключа (локально) — в папке UPLOAD_FOLDER.
CLOUDINARY_HOST = "https://res.cloudinary.com/"


def cloudinary_enabled(config: Mapping[str, Any]) -> bool:
    return bool(config.get("CLOUDINARY_URL"))


def _cloudinary(config: Mapping[str, Any]):
    import cloudinary
    import cloudinary.uploader
    cloudinary.config(cloudinary_url=config["CLOUDINARY_URL"], secure=True)
    return cloudinary.uploader


def store_image_bytes(content: bytes, filename: str, config: Mapping[str, Any],
                      upload_dir: str | None = None) -> tuple[str, str | None]:
    """Сохраняет уже проверенное изображение. Возвращает (url, public_id в Cloudinary или None)."""
    kind = detect_image_type(content[:16])
    if kind is None:
        raise ValidationError("Файл не похож на изображение JPG, PNG или WebP", code="IMAGE_TYPE")
    name = secrets.token_hex(16)
    if cloudinary_enabled(config):
        folder = config.get("CLOUDINARY_FOLDER", "ecoquest/questions")
        result = _cloudinary(config).upload(
            io.BytesIO(content), folder=folder, public_id=name, resource_type="image",
            overwrite=False, unique_filename=False, use_filename=False)
        return result["secure_url"], result["public_id"]
    folder = questions_dir(upload_dir or config["UPLOAD_FOLDER"])
    (folder / f"{name}.{kind}").write_bytes(content)
    return URL_PREFIX + f"{name}.{kind}", None


def public_id_for(url: str | None, config: Mapping[str, Any]) -> str | None:
    """public_id файла в Cloudinary — только для файлов из папки проекта (чужие ссылки не трогаем)."""
    if not url or not url.startswith(CLOUDINARY_HOST):
        return None
    folder = config.get("CLOUDINARY_FOLDER", "ecoquest/questions").strip("/")
    marker = "/image/upload/"
    if marker not in url:
        return None
    tail = url.split(marker, 1)[1].split("?", 1)[0]
    parts = tail.split("/")
    if parts and re.fullmatch(r"v\d+", parts[0]):
        parts = parts[1:]
    public_id = "/".join(parts).rsplit(".", 1)[0]
    return public_id if public_id.startswith(folder + "/") else None


def _path_for(url: str | None, upload_dir: str) -> Path | None:
    """Путь к файлу, только если URL указывает на наш каталог загрузок."""
    if not url or not url.startswith(URL_PREFIX):
        return None
    name = url[len(URL_PREFIX):]
    if not SAFE_NAME.match(name):
        return None
    return Path(upload_dir) / SUBDIR / name


def delete_if_unreferenced(conn: sqlite3.Connection, url: str | None, upload_dir: str) -> bool:
    """Удаляет файл, если ни один вопрос больше на него не ссылается (материалы других игр не трогаются)."""
    if not url or repo.count_image_references(conn, url) > 0:
        return False
    public_id = public_id_for(url, current_app.config)
    if public_id and cloudinary_enabled(current_app.config):
        try:
            _cloudinary(current_app.config).destroy(public_id, resource_type="image", invalidate=True)
        except Exception:  # noqa: BLE001 — сбой хранилища не должен ломать сохранение вопроса
            current_app.logger.exception("Не удалось удалить изображение %s из Cloudinary", public_id)
            return False
        return True
    path = _path_for(url, upload_dir)
    if path is None:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def orphan_files(conn: sqlite3.Connection, upload_dir: str) -> list[Path]:
    folder = Path(upload_dir) / SUBDIR
    if not folder.is_dir():
        return []
    used = repo.referenced_image_urls(conn)
    return [p for p in folder.iterdir()
            if p.is_file() and SAFE_NAME.match(p.name) and URL_PREFIX + p.name not in used]


def delete_orphan_files(conn: sqlite3.Connection, upload_dir: str) -> int:
    removed = 0
    for path in orphan_files(conn, upload_dir):
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


# ======================================================================
# Выгрузка итогов в CSV
# ======================================================================
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value: Any) -> Any:
    """Защита от CSV-инъекций: текст, похожий на формулу Excel, экранируется апострофом."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def leaderboard_csv(board: list[dict[str, Any]], total_questions: int) -> str:
    """CSV для Excel (разделитель «;», UTF-8 с BOM)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Место", "Никнейм", "Верных ответов", "Всего вопросов", "Очки", "Время ответов, с"])
    for row in board:
        writer.writerow([row["rank"], _safe_cell(row["nickname"]), row["correct_count"], total_questions,
                         row["total_score"], f"{row['total_time_ms'] / 1000:.1f}".replace(".", ",")])
    return "﻿" + buffer.getvalue()



# ======================================================================
# Шаблоны
# ======================================================================
def plural(number: int, one: str, few: str, many: str) -> str:
    """Склонение по числу: 1 вопрос, 2 вопроса, 5 вопросов."""
    n = abs(int(number or 0))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


PHOTO_NAMES = ("hero", "forest", "mountains", "lake")


def photo_path(name: str) -> str | None:
    """Путь (относительно static) к локальной фотографии природы или None, если файла нет.

    Сайт не зависит от внешних изображений: без фото показываются встроенные SVG-пейзажи.
    """
    if name not in PHOTO_NAMES:
        return None
    folder = Path(current_app.static_folder) / "img" / "photos"
    for extension in ("webp", "jpg", "jpeg"):
        if (folder / f"{name}.{extension}").is_file():
            return f"img/photos/{name}.{extension}"
    return None
