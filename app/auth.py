"""Авторизация администратора: пароли, ограничение попыток входа, вход/выход, декораторы доступа."""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .db import repositories as repo
from .helpers import AppError, ValidationError, error_response


# ======================================================================
# Пароли и проверка входа
# ======================================================================
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")
MIN_PASSWORD_LENGTH = 8

# Заглушка-хеш, чтобы время проверки не выдавало существование логина
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


class TooManyAttemptsError(AppError):
    status = 429
    code = "TOO_MANY_ATTEMPTS"


class InvalidCredentialsError(AppError):
    status = 401
    code = "INVALID_CREDENTIALS"


def hash_password(password: str) -> str:
    """Возвращает безопасный хеш пароля."""
    return generate_password_hash(password)


def validate_credentials_format(username: str, password: str) -> None:
    """Проверяет формат логина и пароля при создании администратора."""
    if not USERNAME_RE.match(username or ""):
        raise ValidationError("Логин: 3–40 белги, латын тамгалары, сандар, «_», «.», «-»")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise ValidationError(f"Сырсөз {MIN_PASSWORD_LENGTH} белгиден кыска болбосун")


class LoginRateLimiter:
    """Простое ограничение неудачных попыток входа по ключу (IP) в памяти процесса."""

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, window: float) -> list[float]:
        now = time.monotonic()
        items = [t for t in self._failures.get(key, []) if now - t < window]
        self._failures[key] = items
        return items

    def check(self, key: str, max_attempts: int, window: float) -> None:
        with self._lock:
            if len(self._recent(key, window)) >= max_attempts:
                raise TooManyAttemptsError("Кирүү аракети өтө көп. Бир нече мүнөт күтө туруңуз.")

    def fail(self, key: str) -> None:
        with self._lock:
            self._failures.setdefault(key, []).append(time.monotonic())

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


login_limiter = LoginRateLimiter()


def authenticate(conn: sqlite3.Connection, username: str, password: str, *, client_key: str,
                 max_attempts: int = 5, window: float = 300) -> dict:
    """Проверяет логин и пароль. Возвращает администратора или бросает ошибку."""
    login_limiter.check(client_key, max_attempts, window)
    username = (username or "").strip()
    admin = repo.get_admin_auth(conn, username) if username else None
    password_hash = admin["password_hash"] if admin else _DUMMY_HASH
    if not check_password_hash(password_hash, password or "") or admin is None:
        login_limiter.fail(client_key)
        raise InvalidCredentialsError("Логин же сырсөз туура эмес")
    login_limiter.reset(client_key)
    repo.touch_admin_login(conn, admin["id"])
    return {"id": admin["id"], "username": admin["username"]}


# ======================================================================
# Текущий администратор и декоратор доступа
# ======================================================================
def load_current_admin() -> None:
    """before_request: кладёт администратора из сессии в g.admin."""
    g.admin = None
    admin_id = session.get("admin_id")
    if admin_id is not None:
        g.admin = repo.get_admin(get_db(), admin_id)
        if g.admin is None:
            session.pop("admin_id", None)
    if g.admin is None and current_app.config.get("ADMIN_LOGIN_DISABLED"):
        # Временный режим без логина и пароля: кабинет открыт первому администратору
        row = get_db().execute("SELECT id FROM admins ORDER BY id LIMIT 1").fetchone()
        if row:
            g.admin = repo.get_admin(get_db(), row[0])
            session["admin_id"] = row[0]  # нужен и Socket.IO-обработчикам ведущего


def admin_required(view):
    """Пускает только вошедшего администратора."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("admin"):
            if request.path.startswith("/api/"):
                return error_response("UNAUTHORIZED", "Администратор катары кириңиз", 401)
            flash("Улантуу үчүн кириңиз.", "info")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


# ======================================================================
# Маршруты входа и выхода
# ======================================================================
bp = Blueprint("auth", __name__, url_prefix="/admin")


def _safe_next(target: str | None) -> str:
    """Разрешает переход только на относительный адрес этого сайта."""
    if target:
        parsed = urlparse(target)
        if not parsed.scheme and not parsed.netloc and target.startswith("/") and not target.startswith("//"):
            return target
    return url_for("admin.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Форма входа администратора."""
    if g.get("admin"):
        return redirect(url_for("admin.dashboard"))
    username = ""
    error = None
    status = 200
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()[:40]
        password = request.form.get("password") or ""
        try:
            admin = authenticate(
                get_db(), username, password,
                client_key=request.remote_addr or "unknown",
                max_attempts=current_app.config["LOGIN_MAX_ATTEMPTS"],
                window=current_app.config["LOGIN_WINDOW_SECONDS"],
            )
        except AppError as err:
            error, status = err.message, err.status
        else:
            next_url = _safe_next(request.args.get("next"))
            session.clear()
            session["admin_id"] = admin["id"]
            session.permanent = False
            flash(f"Кош келиңиз, {admin['username']}!", "success")
            return redirect(next_url)
    return render_template("public/login.html", username=username, error=error), status


@bp.post("/logout")
def logout():
    """Выход из учётной записи."""
    session.clear()
    flash("Сиз администратордун панелинен чыктыңыз.", "info")
    return redirect(url_for("main.index"))
