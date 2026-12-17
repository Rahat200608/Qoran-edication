"""Перенос и резервное копирование данных Quran Quest.

* transfer_sqlite_to_postgres — перенос локальной SQLite в PostgreSQL (исходный файл не изменяется);
* build_backup_zip / restore_backup_zip — полная резервная копия (все таблицы + изображения) и восстановление;
* verify_same — построчная сверка двух баз.

Запись выполняется только в пустую базу и одной транзакцией: при любой ошибке ничего не сохраняется.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import sqlite3
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import connect, is_postgres, migrate

# Порядок важен: сначала таблицы, на которые ссылаются другие
TABLES = ("admins", "topics", "question_sets", "questions", "rooms", "players", "player_answers")
BACKUP_FORMAT = 1


class TransferError(RuntimeError):
    """Перенос или восстановление невозможны (понятное сообщение для пользователя)."""


def _columns(conn, table: str) -> list[str]:
    cursor = conn.execute(f"SELECT * FROM {table} WHERE 1 = 0")  # имена таблиц — из константы TABLES
    return [d[0] if isinstance(d, tuple) else d.name for d in cursor.description]


def _json_value(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat(sep=" ") if isinstance(value, dt.datetime) else value.isoformat()
    return value


def read_tables(conn) -> dict[str, dict[str, Any]]:
    """Все данные проекта в виде {таблица: {columns, rows}} (значения сериализуемы в JSON)."""
    data: dict[str, dict[str, Any]] = {}
    for table in TABLES:
        columns = _columns(conn, table)
        rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY id").fetchall()
        data[table] = {"columns": columns,
                       "rows": [[_json_value(row[i]) for i in range(len(columns))] for row in rows]}
    return data


def count_rows(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


def ensure_empty(conn) -> None:
    counts = count_rows(conn)
    if any(counts.values()):
        busy = ", ".join(f"{t}: {n}" for t, n in counts.items() if n)
        raise TransferError(f"Целевая база не пуста ({busy}). Перенос возможен только в пустую базу.")


def write_tables(conn, data: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Записывает данные в пустую базу одной транзакцией, сохраняя id."""
    ensure_empty(conn)
    written: dict[str, int] = {}
    with conn:
        for table in TABLES:
            block = data.get(table, {"columns": [], "rows": []})
            target_columns = set(_columns(conn, table))
            columns = [c for c in block["columns"] if c in target_columns]
            indexes = [block["columns"].index(c) for c in columns]
            placeholders = ", ".join("?" for _ in columns)
            for row in block["rows"]:
                conn.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                             tuple(row[i] for i in indexes))
            written[table] = len(block["rows"])
        if is_postgres(conn):
            for table in TABLES:  # новые записи после переноса получат следующие свободные id
                conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table}), 1), "
                    f"(SELECT MAX(id) FROM {table}) IS NOT NULL)")
    return written


def _normalize(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.replace(microsecond=0).isoformat(sep=" ")
    if isinstance(value, str) and len(value) >= 19 and value[4] == "-" and value[10] in " T":
        return value[:19].replace("T", " ")
    return value


def verify_same(source: dict[str, dict[str, Any]], target_conn) -> list[str]:
    """Сравнивает каждую строку и каждое поле. Возвращает список расхождений (пустой — всё совпадает)."""
    problems: list[str] = []
    target = read_tables(target_conn)
    for table in TABLES:
        src, dst = source.get(table, {"columns": [], "rows": []}), target[table]
        common = [c for c in src["columns"] if c in dst["columns"]]
        if len(src["rows"]) != len(dst["rows"]):
            problems.append(f"{table}: записей {len(src['rows'])} → {len(dst['rows'])}")
            continue
        si = [src["columns"].index(c) for c in common]
        di = [dst["columns"].index(c) for c in common]
        for a, b in zip(src["rows"], dst["rows"]):
            if [_normalize(a[i]) for i in si] != [_normalize(b[i]) for i in di]:
                problems.append(f"{table}: различается запись id={a[src['columns'].index('id')]}")
                break
    return problems


# ---------------------------------------------------------------- SQLite → PostgreSQL
def transfer_sqlite_to_postgres(sqlite_path: str, pg_url: str, migrations_dir: str,
                                log: Callable[[str], None] = print) -> dict[str, int]:
    """Переносит все данные из файла SQLite в пустую базу PostgreSQL и сверяет результат.

    Исходный файл не изменяется: недостающие миграции применяются к его временной копии.
    """
    source_file = Path(sqlite_path)
    if not source_file.is_file():
        raise TransferError(f"Файл базы не найден: {source_file}")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "source.db"
        src = sqlite3.connect(f"file:{source_file.as_posix()}?mode=ro", uri=True)
        dst = sqlite3.connect(copy)
        try:
            src.backup(dst)  # согласованная копия, даже если сайт сейчас запущен
        finally:
            dst.close()
            src.close()
        source = connect(str(copy))
        try:
            migrate(source, migrations_dir)
            data = read_tables(source)
        finally:
            source.close()
    log("Прочитано из SQLite: " + ", ".join(f"{t} {len(data[t]['rows'])}" for t in TABLES))

    target = connect(pg_url)
    try:
        if not is_postgres(target):
            raise TransferError("Адрес назначения должен начинаться с postgresql://")
        migrate(target, migrations_dir)
        written = write_tables(target, data)
        problems = verify_same(data, target)
        if problems:
            raise TransferError("Сверка не прошла: " + "; ".join(problems))
    finally:
        target.close()
    log("Сверка пройдена: все записи совпадают.")
    return written


# ---------------------------------------------------------------- резервная копия
def _read_image(url: str, upload_dir: str) -> bytes | None:
    if url.startswith("/uploads/questions/"):
        path = Path(upload_dir) / "questions" / url.rsplit("/", 1)[1]
        return path.read_bytes() if path.is_file() else None
    if url.startswith("https://"):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 — только https-ссылки из БД
                return response.read()
        except OSError:
            return None
    return None


def build_backup_zip(conn, upload_dir: str) -> tuple[bytes, dict[str, Any]]:
    """ZIP: data.json (все таблицы) + images/ (копии всех изображений вопросов) + manifest.json."""
    data = read_tables(conn)
    q_cols = data["questions"]["columns"]
    url_index = q_cols.index("image_url")
    images: dict[str, str] = {}
    missing: list[str] = []
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data.json", json.dumps({"format": BACKUP_FORMAT, "tables": data},
                                                 ensure_ascii=False, indent=1))
        for row in data["questions"]["rows"]:
            url = row[url_index]
            if not url or url in images:
                continue
            content = _read_image(url, upload_dir)
            if content is None:
                missing.append(url)
                continue
            name = f"images/{len(images) + 1:05d}_{url.rsplit('/', 1)[-1].split('?')[0]}"
            archive.writestr(name, content)
            images[url] = name
        manifest = {
            "format": BACKUP_FORMAT,
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "database": "postgresql" if is_postgres(conn) else "sqlite",
            "counts": {t: len(data[t]["rows"]) for t in TABLES},
            "images": images,
            "images_missing": missing,
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return buffer.getvalue(), manifest


def read_backup_zip(content: bytes) -> tuple[dict[str, Any], dict[str, Any], zipfile.ZipFile]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    names = set(archive.namelist())
    if not {"data.json", "manifest.json"} <= names:
        raise TransferError("Это не резервная копия Quran Quest (нет data.json или manifest.json)")
    payload = json.loads(archive.read("data.json"))
    if payload.get("format") != BACKUP_FORMAT:
        raise TransferError("Неизвестный формат резервной копии")
    return payload["tables"], json.loads(archive.read("manifest.json")), archive


def restore_backup_zip(content: bytes, target_url: str, migrations_dir: str,
                       reupload: Callable[[bytes, str], tuple[str, str | None]] | None = None,
                       log: Callable[[str], None] = print) -> dict[str, int]:
    """Восстанавливает копию в ПУСТУЮ базу и сверяет. reupload(bytes, имя) → (url, public_id) —
    загрузить изображения из архива заново (если исходные файлы в хранилище утрачены)."""
    tables, manifest, archive = read_backup_zip(content)
    if reupload is not None:
        cols = tables["questions"]["columns"]
        ui, pi = cols.index("image_url"), cols.index("image_public_id") if "image_public_id" in cols else None
        new_urls: dict[str, tuple[str, str | None]] = {}
        for old_url, member in manifest.get("images", {}).items():
            new_urls[old_url] = reupload(archive.read(member), member.rsplit("/", 1)[-1])
        for row in tables["questions"]["rows"]:
            if row[ui] in new_urls:
                url, public_id = new_urls[row[ui]]
                row[ui] = url
                if pi is not None:
                    row[pi] = public_id
        log(f"Изображений загружено заново: {len(new_urls)}")
    target = connect(target_url)
    try:
        migrate(target, migrations_dir)
        written = write_tables(target, tables)
        problems = verify_same(tables, target)
        if problems:
            raise TransferError("Сверка не прошла: " + "; ".join(problems))
    finally:
        target.close()
    log("Восстановлено и сверено: " + ", ".join(f"{t} {n}" for t, n in written.items()))
    return written
