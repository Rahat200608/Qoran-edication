"""Конфигурация Quran Quest. Секреты читаются из переменных окружения."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class Config:
    """Базовая конфигурация."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-secret-change-me")
    # На сервере — PostgreSQL по адресу DATABASE_URL (например, Neon); локально — файл SQLite
    DATABASE = (os.environ.get("DATABASE_URL")
                or os.environ.get("DATABASE", str(BASE_DIR / "instance" / "quranquest.db")))
    MIGRATIONS_DIR = str(BASE_DIR / "migrations")

    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
    # Временный режим «без логина и пароля»: кабинет открывается без входа (решение владельца,
    # пока логин и пароль не заданы). Включается переменной ADMIN_LOGIN_DISABLED=1.
    ADMIN_LOGIN_DISABLED = os.environ.get("ADMIN_LOGIN_DISABLED", "0") == "1"

    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024  # 6 МБ: изображение до 5 МБ + поля формы
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", str(BASE_DIR / "instance" / "uploads"))
    MAX_IMAGE_SIZE = 5 * 1024 * 1024
    # Внешнее хранилище изображений (Cloudinary): cloudinary://<api_key>:<api_secret>@<cloud_name>.
    # Без него изображения сохраняются в UPLOAD_FOLDER (на Render такие файлы пропадают при перезапуске).
    CLOUDINARY_URL = os.environ.get("CLOUDINARY_URL", "")
    CLOUDINARY_FOLDER = os.environ.get("CLOUDINARY_FOLDER", "quranquest/questions").strip("/")
    DB_POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "10"))
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"
    REQUIRE_EXTERNAL_STORAGE = False

    CSRF_ENABLED = True
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_WINDOW_SECONDS = 300

    # Игровые параметры
    ANSWER_GRACE_SECONDS = 0.5     # допуск на сетевую задержку
    GAME_TIME_SCALE = 1.0          # множитель длительности таймеров (в тестах < 1)
    ROOM_IDLE_TTL_SECONDS = 3 * 60 * 60
    MAX_PLAYERS_PER_ROOM = int(os.environ.get("MAX_PLAYERS_PER_ROOM", "100"))
    # Частые рассылки (список участников, счётчик ответов) не чаще раза в N секунд, всегда с последним
    # значением: при сотнях игроков иначе число сообщений растёт как квадрат числа участников. 0 — без склейки.
    BROADCAST_THROTTLE_SECONDS = float(os.environ.get("BROADCAST_THROTTLE_SECONDS", "0.5"))


class DevelopmentConfig(Config):
    DEBUG = True
    # Логин и пароль пока не заданы: локально кабинет открыт без входа (ADMIN_LOGIN_DISABLED=0 — закрыть)
    ADMIN_LOGIN_DISABLED = os.environ.get("ADMIN_LOGIN_DISABLED", "1") == "1"


class TestingConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret"
    CSRF_ENABLED = False
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "admin12345"
    ADMIN_LOGIN_DISABLED = False
    GAME_TIME_SCALE = 0.02
    ANSWER_GRACE_SECONDS = 0.05
    BROADCAST_THROTTLE_SECONDS = 0.0  # тесты проверяют каждое событие; склейка — в отдельном тесте


class ProductionConfig(Config):
    """Сервер в интернете (Railway/Render): секреты и база только из переменных окружения."""
    DEBUG = False
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    DATABASE = os.environ.get("DATABASE_URL", "")
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "1") == "1"
    PREFERRED_URL_SCHEME = "https"
    TRUST_PROXY = True            # Render принимает HTTPS и передаёт запрос через прокси
    REQUIRE_EXTERNAL_STORAGE = os.environ.get("ALLOW_LOCAL_UPLOADS", "0") != "1"


INSECURE_SECRETS = {"", "dev-insecure-secret-change-me", "change-me", "secret", "test-secret"}
DEMO_PASSWORDS = {"admin12345", "admin", "password", "12345678"}


def production_problems(config) -> list[str]:
    """Причины, по которым боевой сервер не должен запускаться (пустой список — всё в порядке)."""
    problems = []
    secret = config.get("SECRET_KEY", "")
    if secret in INSECURE_SECRETS or len(secret) < 32:
        problems.append("SECRET_KEY не задан или слишком короткий (нужно не меньше 32 символов)")
    if not str(config.get("DATABASE", "")).startswith(("postgres://", "postgresql://")):
        problems.append("DATABASE_URL не задан: нужен адрес PostgreSQL (postgresql://...)")
    password = config.get("ADMIN_PASSWORD", "")
    if password and (password in DEMO_PASSWORDS or len(password) < 10):
        problems.append("ADMIN_PASSWORD слишком простой: задайте свой пароль от 10 символов")
    if config.get("REQUIRE_EXTERNAL_STORAGE") and not config.get("CLOUDINARY_URL"):
        problems.append("CLOUDINARY_URL не задан: без него загруженные изображения пропадут при перезапуске")
    return problems


CONFIGS: dict[str, type[Config]] = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
