"""Подключение к базе данных, миграции и CLI-команды.

Один и тот же код работает с двумя СУБД:
  * SQLite — локальная разработка и тесты (`DATABASE` — путь к файлу);
  * PostgreSQL — сервер в интернете (`DATABASE_URL=postgresql://...`, например Neon).
Для PostgreSQL используется тонкая обёртка с интерфейсом sqlite3, нужным проекту:
`execute()` с плейсхолдерами `?`, строки с доступом по имени и номеру, `with conn:` — транзакция.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

import click
from flask import Flask, current_app, g
from flask.cli import with_appcontext

from . import repositories

try:  # PostgreSQL нужен только на сервере
    import psycopg
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover — локально можно работать без psycopg
    psycopg = None
    ConnectionPool = None

IntegrityError = repositories.IntegrityError  # ошибки уникальности/ограничений обеих СУБД

_POOLS: dict[str, Any] = {}
_POOLS_LOCK = threading.Lock()


def is_postgres_url(database: str) -> bool:
    return database.startswith(("postgres://", "postgresql://"))


class Row(dict):
    """Строка результата: доступ и по имени столбца, и по номеру (как sqlite3.Row)."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_factory(cursor):
    names = [column.name for column in cursor.description] if cursor.description else []
    return lambda values: Row(zip(names, values))


_PLACEHOLDER = re.compile(r"\?")


class PgConnection:
    """Обёртка над соединением psycopg с интерфейсом, который ожидает код проекта."""

    is_postgres = True

    def __init__(self, raw, pool=None):
        self._raw = raw
        self._pool = pool
        self._transactions: list[Any] = []

    def execute(self, sql: str, params: tuple | list = ()):
        # В SQL проекта нет «%» и «?» внутри строковых литералов (шаблоны LIKE передаются параметром),
        # поэтому замена плейсхолдеров безопасна
        return self._raw.execute(_PLACEHOLDER.sub("%s", sql), tuple(params))

    def executescript(self, script: str) -> None:
        with self._raw.transaction():
            self._raw.execute(script)

    def __enter__(self):
        tx = self._raw.transaction()
        tx.__enter__()
        self._transactions.append(tx)
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._transactions.pop().__exit__(exc_type, exc, tb)

    def commit(self) -> None:  # соединение в режиме autocommit, явные транзакции — через `with conn:`
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        if self._pool is not None:
            self._pool.putconn(self._raw)
        else:
            self._raw.close()
        self._raw = None


def _configure_pg(raw) -> None:
    raw.autocommit = True
    raw.row_factory = _row_factory
    raw.prepare_threshold = None  # совместимо с пулером Neon (PgBouncer в режиме transaction)


def _pool_for(url: str, size: int = 10):
    with _POOLS_LOCK:
        pool = _POOLS.get(url)
        if pool is None:
            pool = ConnectionPool(url, min_size=1, max_size=max(2, size), open=True, configure=_configure_pg,
                                  check=ConnectionPool.check_connection, timeout=30,
                                  kwargs={"connect_timeout": 15})
            _POOLS[url] = pool
        return pool


def close_pools() -> None:
    """Закрывает пулы соединений (для тестов и остановки сервера)."""
    with _POOLS_LOCK:
        for pool in _POOLS.values():
            pool.close()
        _POOLS.clear()


def connect(database: str, *, pooled: bool = False, pool_size: int = 10):
    """Открывает соединение с настройками проекта (SQLite-файл или PostgreSQL по URL)."""
    if is_postgres_url(database):
        if psycopg is None:
            raise RuntimeError("Для PostgreSQL установите пакеты psycopg и psycopg-pool")
        if pooled:
            pool = _pool_for(database, pool_size)
            return PgConnection(pool.getconn(), pool)
        raw = psycopg.connect(database, connect_timeout=15)
        _configure_pg(raw)
        return PgConnection(raw)
    if database != ":memory:":
        Path(database).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(database, timeout=10, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def is_postgres(conn) -> bool:
    return getattr(conn, "is_postgres", False)


def get_db():
    """Соединение на время текущего контекста приложения (g.db); для PostgreSQL — из пула."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"], pooled=True,
                       pool_size=current_app.config.get("DB_POOL_SIZE", 10))
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def migrations_dir_for(conn, base_dir: str) -> Path:
    """SQL-миграции SQLite лежат в migrations/, PostgreSQL — в migrations/postgres/."""
    return Path(base_dir) / "postgres" if is_postgres(conn) else Path(base_dir)


def migrate(conn, migrations_dir: str) -> list[str]:
    """Применяет новые файлы NNN_*.sql по порядку (каждый — в своей транзакции)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version VARCHAR(100) PRIMARY KEY,"
        " applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
    done: list[str] = []
    for path in sorted(migrations_dir_for(conn, migrations_dir).glob("*.sql")):
        if path.name in applied:
            continue
        script = path.read_text(encoding="utf-8")
        if is_postgres(conn):
            with conn:
                conn.executescript(script)
                conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (path.name,))
        else:
            try:
                conn.executescript("BEGIN;\n" + script + "\nCOMMIT;")
            except sqlite3.Error:
                conn.rollback()
                raise
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (path.name,))
            conn.commit()
        done.append(path.name)
    return done


def init_db(app: Flask) -> None:
    """Применяет миграции и создаёт администратора из конфигурации."""
    from . import repositories as repo
    from ..auth import hash_password

    conn = connect(app.config["DATABASE"])
    try:
        if not is_postgres(conn) and app.config["DATABASE"] != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        applied = migrate(conn, app.config["MIGRATIONS_DIR"])
        if applied:
            app.logger.info("Применены миграции: %s", ", ".join(applied))
        username = app.config.get("ADMIN_USERNAME")
        password = app.config.get("ADMIN_PASSWORD")
        if username and password and repo.count_admins(conn) == 0:
            admin_id = repo.create_admin(conn, username, hash_password(password))
            create_demo_sets(conn, admin_id)
            app.logger.info("Создан администратор «%s» и демонстрационные наборы", username)
    finally:
        conn.close()


def init_app(app: Flask) -> None:
    """Регистрирует закрытие соединения, CLI-команды и готовит БД."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(create_admin_command)
    app.cli.add_command(transfer_command)
    app.cli.add_command(backup_command)
    app.cli.add_command(verify_backup_command)
    app.cli.add_command(restore_backup_command)
    app.cli.add_command(migrate_images_command)
    app.cli.add_command(set_password_command)
    init_db(app)


@click.command("init-db")
@with_appcontext
def init_db_command() -> None:
    """Применить миграции: flask --app run init-db"""
    init_db(current_app)
    click.echo("База данных готова.")


@click.command("create-admin")
@with_appcontext
@click.argument("username")
@click.password_option()
def create_admin_command(username: str, password: str) -> None:
    """Создать администратора: flask --app run create-admin ИМЯ"""
    from . import repositories as repo
    from ..auth import hash_password, validate_credentials_format

    from ..helpers import AppError

    try:
        validate_credentials_format(username, password)
    except AppError as err:
        raise click.ClickException(err.message) from err
    conn = connect(current_app.config["DATABASE"])
    try:
        if repo.get_admin_by_username(conn, username):
            raise click.ClickException("Такой администратор уже существует")
        repo.create_admin(conn, username, hash_password(password))
    finally:
        conn.close()
    click.echo(f"Администратор «{username}» создан.")


def _secret_url(env_name: str, prompt: str) -> str:
    """Адрес базы берётся из переменной окружения или вводится скрыто (не попадает в историю и чат)."""
    import os
    value = os.environ.get(env_name) or click.prompt(prompt, hide_input=True)
    if not is_postgres_url(value):
        raise click.ClickException("Адрес должен начинаться с postgresql:// или postgres://")
    return value


@click.command("transfer-to-postgres")
@with_appcontext
@click.option("--source", default=None, help="Файл SQLite (по умолчанию instance/eduquest.db)")
def transfer_command(source: str | None) -> None:
    """Перенести все данные из SQLite в пустую PostgreSQL (исходный файл не меняется)."""
    from .backup import TransferError, transfer_sqlite_to_postgres
    from config import BASE_DIR

    source = source or str(BASE_DIR / "instance" / "eduquest.db")
    target = _secret_url("TARGET_DATABASE_URL", "Адрес PostgreSQL (DATABASE_URL, ввод скрыт)")
    try:
        written = transfer_sqlite_to_postgres(source, target, current_app.config["MIGRATIONS_DIR"], click.echo)
    except TransferError as err:
        raise click.ClickException(str(err)) from err
    click.echo("Перенесено: " + ", ".join(f"{t} {n}" for t, n in written.items()))
    click.echo(f"Исходный файл {source} не изменён — храните его до проверки сайта.")
    replace_demo_passwords(target)


def replace_demo_passwords(database: str) -> None:
    """Ведущим с паролем разработки (admin12345 и т. п.) задаётся новый пароль — до выхода в интернет."""
    from werkzeug.security import check_password_hash

    from config import DEMO_PASSWORDS
    from ..auth import hash_password

    conn = connect(database)
    try:
        for admin in conn.execute("SELECT id, username, password_hash FROM admins ORDER BY id").fetchall():
            if not any(check_password_hash(admin["password_hash"], weak) for weak in DEMO_PASSWORDS):
                continue
            click.echo(f"У ведущего «{admin['username']}» пароль для разработки — на сервере он небезопасен.")
            while True:
                password = click.prompt("Новый пароль (от 10 символов, ввод скрыт)", hide_input=True,
                                        confirmation_prompt="Повторите пароль")
                if len(password) >= 10 and password not in DEMO_PASSWORDS:
                    break
                click.echo("Пароль слишком простой, попробуйте ещё раз.")
            with conn:
                conn.execute("UPDATE admins SET password_hash = ? WHERE id = ?",
                             (hash_password(password), admin["id"]))
            click.echo("Пароль сохранён на сервере. Локальная база не изменена.")
    finally:
        conn.close()


@click.command("set-password")
@with_appcontext
@click.argument("username")
def set_password_command(username: str) -> None:
    """Сменить пароль ведущего в базе на сервере (адрес базы вводится скрыто)."""
    from ..auth import hash_password

    target = _secret_url("TARGET_DATABASE_URL", "Адрес PostgreSQL (DATABASE_URL, ввод скрыт)")
    password = click.prompt("Новый пароль (от 10 символов, ввод скрыт)", hide_input=True,
                            confirmation_prompt="Повторите пароль")
    if len(password) < 10:
        raise click.ClickException("Пароль должен быть не короче 10 символов")
    conn = connect(target)
    try:
        with conn:
            changed = conn.execute("UPDATE admins SET password_hash = ? WHERE username = ?",
                                   (hash_password(password), username)).rowcount
    finally:
        conn.close()
    if not changed:
        raise click.ClickException(f"Ведущий «{username}» не найден")
    click.echo("Пароль изменён.")


@click.command("backup")
@with_appcontext
@click.option("--output", default=None, help="Куда сохранить ZIP (по умолчанию backups/ecoquest-ДАТА.zip)")
def backup_command(output: str | None) -> None:
    """Сохранить резервную копию: все таблицы и все изображения в одном ZIP."""
    import datetime as dt
    from .backup import build_backup_zip
    from config import BASE_DIR

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M")
    path = Path(output or BASE_DIR / "backups" / f"ecoquest-{stamp}.zip")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(current_app.config["DATABASE"])
    try:
        content, manifest = build_backup_zip(conn, current_app.config["UPLOAD_FOLDER"])
    finally:
        conn.close()
    path.write_bytes(content)
    click.echo(f"Резервная копия: {path} ({len(content) // 1024} КБ)")
    click.echo("Записей: " + ", ".join(f"{t} {n}" for t, n in manifest["counts"].items()))
    click.echo(f"Изображений в архиве: {len(manifest['images'])}, недоступных: {len(manifest['images_missing'])}")


@click.command("verify-backup")
@with_appcontext
@click.argument("file")
def verify_backup_command(file: str) -> None:
    """Проверить копию: восстановить её во временную базу и сверить каждую запись."""
    import tempfile
    from .backup import TransferError, restore_backup_zip

    with tempfile.TemporaryDirectory() as tmp:
        try:
            restore_backup_zip(Path(file).read_bytes(), str(Path(tmp) / "check.db"),
                               current_app.config["MIGRATIONS_DIR"], log=click.echo)
        except TransferError as err:
            raise click.ClickException(str(err)) from err
    click.echo("Копия рабочая: данные восстановлены и совпадают с архивом.")


@click.command("restore-backup")
@with_appcontext
@click.argument("file")
@click.option("--reupload-images", is_flag=True, help="Заново загрузить изображения из архива в хранилище")
def restore_backup_command(file: str, reupload_images: bool) -> None:
    """Восстановить копию в ПУСТУЮ базу PostgreSQL (адрес вводится скрыто)."""
    from .backup import TransferError, restore_backup_zip
    from ..helpers import store_image_bytes

    target = _secret_url("TARGET_DATABASE_URL", "Адрес ПУСТОЙ базы PostgreSQL для восстановления (ввод скрыт)")
    reupload = None
    if reupload_images:
        def reupload(content: bytes, name: str):
            return store_image_bytes(content, name, current_app.config)
    try:
        restore_backup_zip(Path(file).read_bytes(), target, current_app.config["MIGRATIONS_DIR"],
                           reupload=reupload, log=click.echo)
    except TransferError as err:
        raise click.ClickException(str(err)) from err


@click.command("migrate-images")
@with_appcontext
def migrate_images_command() -> None:
    """Перенести локальные изображения (/uploads/...) в Cloudinary. Локальные файлы не удаляются."""
    import urllib.request
    from .. import helpers

    config = current_app.config
    if not helpers.cloudinary_enabled(config):
        raise click.ClickException("Не задан CLOUDINARY_URL — переносить некуда")
    conn = connect(config["DATABASE"])
    moved = failed = 0
    try:
        for url in repositories.local_image_urls(conn):
            path = helpers._path_for(url, config["UPLOAD_FOLDER"])
            if path is None or not path.is_file():
                click.echo(f"  нет файла: {url}")
                failed += 1
                continue
            new_url, public_id = helpers.store_image_bytes(path.read_bytes(), path.name, config)
            try:  # проверяем, что файл действительно открывается по новой ссылке
                with urllib.request.urlopen(new_url, timeout=30) as response:  # noqa: S310
                    ok = response.status == 200 and response.read(16)
            except OSError:
                ok = False
            if not ok:
                click.echo(f"  не открывается после загрузки: {url}")
                failed += 1
                continue
            count = repositories.replace_image_url(conn, url, new_url, public_id)
            click.echo(f"  {url} → {new_url} (вопросов: {count})")
            moved += 1
    finally:
        conn.close()
    click.echo(f"Перенесено: {moved}, с ошибками: {failed}. Локальные файлы оставлены как резерв.")


# ======================================================================
# Демонстрационные наборы (создаются вместе с первым администратором)
# ======================================================================
DEMO_REBUSES = [
    ("100Л", "стол", "", "Предмет мебели", "100 — «сто» + Л = СТОЛ"),
    ("40А", "сорока", "", "Птица-болтушка", "40 — «сорок» + А = СОРОКА"),
    ("7Я", "семья", "", "Мама, папа, я…", "7 — «семь» + Я = СЕМЬЯ"),
    ("100ЛИЦА", "столица", "", "Главный город страны", "100 — «сто» + ЛИЦА = СТОЛИЦА"),
    ("ВИ3НА", "витрина", "", "Её видно в окне магазина", "ВИ + 3 — «три» + НА = ВИТРИНА"),
    ("О5", "опять", "", "Ещё раз, снова", "О + 5 — «пять» = ОПЯТЬ"),
]

DEMO_STATEMENTS = [
    ("Солнце — это звезда.", 1, "Солнце — звезда, ближайшая к Земле."),
    ("У паука шесть ног.", 0, "У паука восемь ног, шесть — у насекомых."),
    ("Вода кипит при 100 °C при нормальном атмосферном давлении.", 1,
     "При давлении 1 атм температура кипения воды — 100 °C."),
    ("Пингвины живут на Северном полюсе.", 0,
     "Пингвины обитают в Южном полушарии, в основном в Антарктиде и вокруг неё."),
    ("Кит — это млекопитающее.", 1, "Киты дышат воздухом и выкармливают детёнышей молоком."),
    ("Молния никогда не бьёт в одно и то же место дважды.", 0,
     "Высокие сооружения, например Останкинская башня, получают десятки ударов молний в год."),
]


def create_demo_sets(conn, owner_id: int) -> None:
    """Создаёт по одному демонстрационному набору для каждого типа игры."""
    rebus_id = repositories.create_set(conn, owner_id, "Числовые ребусы",
                               "Демонстрационный набор: цифры внутри слов.", "rebus")
    for prompt, answer, accepted, hint, explanation in DEMO_REBUSES:
        repositories.create_question(conn, rebus_id, {
            "prompt": prompt, "correct_answer": answer, "accepted_answers": accepted or None,
            "hint": hint, "explanation": explanation, "time_limit": 30, "points": 1000,
        })

    truth_id = repositories.create_set(conn, owner_id, "Удивительная природа",
                               "Демонстрационный набор утверждений.", "truth_or_lie")
    for prompt, correct, explanation in DEMO_STATEMENTS:
        repositories.create_question(conn, truth_id, {
            "prompt": prompt, "correct_bool": correct, "explanation": explanation,
            "time_limit": 15, "points": 1000,
        })

