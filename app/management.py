"""Управление контентом администратора: наборы и вопросы, проверка владения, очистка истории игр.

Никогда не удаляет активные комнаты, администраторов, наборы и вопросы при очистке истории.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from . import helpers
from .db import repositories as repo
from .helpers import AppError, ConflictError, NotFoundError, PermissionDeniedError, ValidationError


# ======================================================================
# Наборы и вопросы
# ======================================================================
GAME_TYPE_LABELS: dict[str, str] = {"rebus": "Эко-ребусы", "truth_or_lie": "Правда или ложь"}


class FormErrors(Exception):
    """Ошибки заполнения формы: {поле: сообщение}."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("Ошибки в форме")
        self.errors = errors


def _text(form: Mapping[str, Any], name: str) -> str:
    return (form.get(name) or "").strip()


def _int_in_range(form, name, low, high, default, errors, label) -> int:
    raw = _text(form, name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        errors[name] = f"{label}: введите целое число"
        return default
    if not low <= value <= high:
        errors[name] = f"{label}: от {low} до {high}"
    return value


def _image_url(form, errors) -> str | None:
    url = _text(form, "image_url")
    if not url:
        return None
    if len(url) > 500 or not url.startswith(("https://", "http://", "/static/", "/uploads/")):
        errors["image_url"] = "Ссылка должна начинаться с https://, http://, /static/ или /uploads/"
    return url


def validate_set_form(form: Mapping[str, Any], *, require_type: bool = True) -> dict[str, Any]:
    """Проверяет форму набора. Бросает FormErrors."""
    errors: dict[str, str] = {}
    title = _text(form, "title")
    description = _text(form, "description")
    game_type = _text(form, "game_type")
    if not 3 <= len(title) <= 120:
        errors["title"] = "Название: от 3 до 120 символов"
    if len(description) > 1000:
        errors["description"] = "Описание: не более 1000 символов"
    if require_type and game_type not in GAME_TYPE_LABELS:
        errors["game_type"] = "Выберите тип игры"
    if errors:
        raise FormErrors(errors)
    return {"title": title, "description": description or None, "game_type": game_type}


def split_accepted(raw: str) -> list[str]:
    """Разбивает список допустимых ответов по «|», «,» или «;»."""
    for sep in (",", ";"):
        raw = raw.replace(sep, "|")
    return [part.strip() for part in raw.split("|") if part.strip()]


def validate_question_form(game_type: str, form: Mapping[str, Any]) -> dict[str, Any]:
    """Проверяет форму вопроса для заданного типа игры. Бросает FormErrors."""
    errors: dict[str, str] = {}
    data: dict[str, Any] = {
        "prompt": _text(form, "prompt"),
        "image_url": _image_url(form, errors),
        "hint": _text(form, "hint") or None,
        "explanation": _text(form, "explanation") or None,
        "correct_answer": None,
        "accepted_answers": None,
        "correct_bool": None,
    }
    data["time_limit"] = _int_in_range(form, "time_limit", 5, 120,
                                       30 if game_type == "rebus" else 15, errors, "Время")
    data["points"] = _int_in_range(form, "points", 0, 5000, 1000, errors, "Очки")

    max_prompt = 200 if game_type == "rebus" else 500
    if not 1 <= len(data["prompt"]) <= max_prompt:
        errors["prompt"] = f"Текст: от 1 до {max_prompt} символов"
    if data["hint"] and len(data["hint"]) > 200:
        errors["hint"] = "Подсказка: не более 200 символов"
    if data["explanation"] and len(data["explanation"]) > 1000:
        errors["explanation"] = "Пояснение: не более 1000 символов"

    if game_type == "rebus":
        answer = _text(form, "correct_answer")
        if not 1 <= len(answer) <= 100:
            errors["correct_answer"] = "Ответ: от 1 до 100 символов"
        accepted = split_accepted(_text(form, "accepted_answers"))
        if any(len(a) > 100 for a in accepted) or len("|".join(accepted)) > 500:
            errors["accepted_answers"] = "Слишком длинный список ответов"
        data["correct_answer"] = answer
        data["accepted_answers"] = "|".join(accepted) or None
    elif game_type == "truth_or_lie":
        value = _text(form, "correct_bool")
        if value not in ("0", "1"):
            errors["correct_bool"] = "Выберите: правда или ложь"
        else:
            data["correct_bool"] = int(value)
    else:
        errors["game_type"] = "Неизвестный тип игры"

    if errors:
        raise FormErrors(errors)
    return data


def get_owned_set(conn: sqlite3.Connection, set_id: int, admin_id: int) -> dict:
    """Набор, принадлежащий администратору, иначе 404/403."""
    item = repo.get_set(conn, set_id)
    if not item:
        raise NotFoundError("Набор не найден")
    if item["owner_id"] != admin_id:
        raise PermissionDeniedError("Это не ваш набор")
    return item


def get_owned_question(conn: sqlite3.Connection, question_id: int, admin_id: int) -> tuple[dict, dict]:
    """Вопрос и его набор с проверкой владения."""
    question = repo.get_question(conn, question_id)
    if not question:
        raise NotFoundError("Вопрос не найден")
    return question, get_owned_set(conn, question["set_id"], admin_id)


def resolve_image(form: Mapping[str, Any], files: Mapping[str, Any], current_url: str | None,
                  form_url: str | None, upload_dir: str, max_bytes: int) -> str | None:
    """Итоговый путь к изображению вопроса.

    Приоритет: новый файл → «удалить» → ссылка из поля image_url → текущее изображение.
    Ошибки файла поднимаются как FormErrors({"image": ...}).
    """
    file = files.get("image") if files else None
    if file is not None and file.filename:
        try:
            return helpers.save_question_image(file, upload_dir, max_bytes)
        except AppError as err:
            raise FormErrors({"image": err.message}) from err
    if _text(form, "remove_image") == "1":
        return None
    if form_url:
        return form_url
    return current_url


ADVANCE_MODES = {"auto": "Автоматический", "manual": "Ручной"}


def validate_room_settings(form: Mapping[str, Any]) -> dict[str, Any]:
    """Настройки начисления баллов и перехода между вопросами. Бросает FormErrors."""
    errors: dict[str, str] = {}
    data: dict[str, Any] = {
        "base_points": _int_in_range(form, "base_points", 0, 5000, 500, errors, "Основные баллы"),
        "speed_bonus_enabled": 1 if _text(form, "speed_bonus_enabled") in ("1", "on", "true") else 0,
        "speed_bonus_max": _int_in_range(form, "speed_bonus_max", 0, 5000, 500, errors, "Бонус за скорость"),
        "advance_mode": _text(form, "advance_mode") or "auto",
        "advance_delay": _int_in_range(form, "advance_delay", 2, 10, 3, errors, "Задержка"),
    }
    if data["advance_mode"] not in ADVANCE_MODES:
        errors["advance_mode"] = "Выберите режим перехода"
    if errors:
        raise FormErrors(errors)
    return data


def asked_questions(room: dict, total_in_set: int) -> int:
    """Сколько вопросов было задано: у завершённой игры — до текущего индекса, иначе весь набор."""
    if room["status"] == "finished":
        return max(0, min(room["current_question_index"] + 1, total_in_set))
    return total_in_set


def get_owned_room(conn: sqlite3.Connection, room_id: int, admin_id: int) -> dict:
    room = repo.get_room(conn, room_id)
    if not room:
        raise NotFoundError("Игра не найдена")
    if room["host_id"] != admin_id:
        raise PermissionDeniedError("Это не ваша игра")
    return room


# ======================================================================
# История игр
# ======================================================================
OLD_DAYS_CHOICES = (7, 30, 90, 365)
FULL_CLEANUP_WORD = "УДАЛИТЬ"


def cutoff_for(days: int) -> str:
    """Граница «старых» записей в формате CURRENT_TIMESTAMP (UTC)."""
    moment = datetime.now(timezone.utc) - timedelta(days=days)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def parse_days(raw: Any) -> int:
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = 0
    if days not in OLD_DAYS_CHOICES:
        raise ValidationError("Выберите срок: 7, 30, 90 или 365 дней")
    return days


def summary(conn: sqlite3.Connection, admin_id: int, upload_dir: str) -> dict[str, Any]:
    data = {str(d): repo.history_summary(conn, admin_id, cutoff_for(d))["old_rooms"] for d in OLD_DAYS_CHOICES}
    result = repo.history_summary(conn, admin_id)
    result["old_by_days"] = data
    result["orphan_images"] = len(helpers.orphan_files(conn, upload_dir))
    return result


def clear_games(conn: sqlite3.Connection, admin_id: int) -> int:
    """Удаляет все завершённые и прерванные игры ведущего вместе с участниками и ответами."""
    return repo.delete_inactive_rooms(conn, admin_id)


def clear_participant_stats(conn: sqlite3.Connection, admin_id: int) -> int:
    """Удаляет участников и их ответы в завершённых играх; записи об играх остаются."""
    return repo.delete_inactive_players(conn, admin_id)


def delete_old(conn: sqlite3.Connection, admin_id: int, days: int) -> int:
    return repo.delete_inactive_rooms(conn, admin_id, cutoff_for(days))


def delete_room(conn: sqlite3.Connection, admin_id: int, room_id: int) -> dict:
    """Удаляет одну завершённую игру; активную — запрещено."""
    room = get_owned_room(conn, room_id, admin_id)
    if room["status"] in ("lobby", "running") or not repo.delete_inactive_room(conn, room_id):
        raise ConflictError("Нельзя удалить активную игру. Сначала завершите или прервите её.",
                            code="ROOM_ACTIVE")
    return room


def full_cleanup(conn: sqlite3.Connection, admin_id: int, upload_dir: str, confirm_word: str) -> dict[str, int]:
    """Полная очистка игровых данных ведущего + неиспользуемых загруженных файлов."""
    if (confirm_word or "").strip().upper() != FULL_CLEANUP_WORD:
        raise ValidationError(f"Для полной очистки введите слово «{FULL_CLEANUP_WORD}»")
    rooms = repo.delete_inactive_rooms(conn, admin_id)
    files = helpers.delete_orphan_files(conn, upload_dir)
    return {"rooms": rooms, "files": files}
