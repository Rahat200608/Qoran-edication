"""Управление контентом администратора: наборы и вопросы, проверка владения, очистка истории игр.

Никогда не удаляет активные комнаты, администраторов, наборы и вопросы при очистке истории.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from . import helpers
from .db import repositories as repo
from .helpers import AppError, ConflictError, NotFoundError, PermissionDeniedError, ValidationError


# ======================================================================
# Наборы и вопросы
# ======================================================================
GAME_TYPE_LABELS: dict[str, str] = {"rebus": "Ребус", "quiz": "Тест", "arabic": "Арабча окуу"}
READING_MODES = {"all": "Баары бирге", "turns": "Кезек менен"}
ARABIC_MAX = 1000
_ARABIC_LETTER = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")


class FormErrors(Exception):
    """Ошибки заполнения формы: {поле: сообщение}."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("Формада каталар бар")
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
        errors[name] = f"{label}: бүтүн сан жазыңыз"
        return default
    if not low <= value <= high:
        errors[name] = f"{label}: {low}дөн {high}гө чейин"
    return value


def _image_url(form, errors) -> str | None:
    url = _text(form, "image_url")
    if not url:
        return None
    if len(url) > 500 or not url.startswith(("https://", "http://", "/static/", "/uploads/")):
        errors["image_url"] = "Шилтеме https://, http://, /static/ же /uploads/ менен башталышы керек"
    return url


def validate_topic_form(form: Mapping[str, Any]) -> dict[str, Any]:
    """Проверяет форму темы (тематического блока). Бросает FormErrors."""
    errors: dict[str, str] = {}
    title = _text(form, "title")
    description = _text(form, "description")
    if not 2 <= len(title) <= 80:
        errors["title"] = "Аталышы: 2ден 80ге чейин белги"
    if len(description) > 300:
        errors["description"] = "Сүрөттөмө: 300 белгиден ашпасын"
    if errors:
        raise FormErrors(errors)
    return {"title": title, "description": description or None}


def get_topic(conn: sqlite3.Connection, topic_id: int) -> dict:
    topic = repo.get_topic(conn, topic_id)
    if not topic:
        raise NotFoundError("Тема табылган жок")
    return topic


def delete_topic(conn: sqlite3.Connection, topic_id: int, upload_dir: str) -> dict:
    """Удаляет тему со всеми наборами; пока в ней идёт игра — нельзя."""
    topic = get_topic(conn, topic_id)
    if repo.topic_has_active_rooms(conn, topic_id):
        raise ConflictError("Бул темада оюн жүрүп жатат. Адегенде оюнду аяктаңыз.", code="ROOM_ACTIVE")
    images = repo.topic_image_urls(conn, topic_id)
    repo.delete_topic(conn, topic_id)
    for url in images:
        helpers.delete_if_unreferenced(conn, url, upload_dir)
    return topic


def validate_set_form(form: Mapping[str, Any], *, require_type: bool = True) -> dict[str, Any]:
    """Проверяет форму набора. Бросает FormErrors."""
    errors: dict[str, str] = {}
    title = _text(form, "title")
    description = _text(form, "description")
    game_type = _text(form, "game_type")
    if not 3 <= len(title) <= 120:
        errors["title"] = "Аталышы: 3төн 120га чейин белги"
    if len(description) > 1000:
        errors["description"] = "Сүрөттөмө: 1000 белгиден ашпасын"
    if require_type and game_type not in GAME_TYPE_LABELS:
        errors["game_type"] = "Оюндун түрүн тандаңыз"
    topic_id = None
    if require_type:
        try:
            topic_id = int(_text(form, "topic_id"))
        except ValueError:
            errors["topic_id"] = "Теманы тандаңыз"
    if errors:
        raise FormErrors(errors)
    return {"title": title, "description": description or None, "game_type": game_type, "topic_id": topic_id}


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
        "option_1": None, "option_2": None, "option_3": None, "option_4": None,
        "correct_option": None,
    }
    default_limit = {"rebus": 30, "arabic": 60}.get(game_type, 20)
    data["time_limit"] = _int_in_range(form, "time_limit", 5, 120, default_limit, errors, "Убакыт")
    data["points"] = _int_in_range(form, "points", 0, 5000, 1000, errors, "Упай")

    max_prompt = {"rebus": 200, "arabic": ARABIC_MAX}.get(game_type, 500)
    if not 1 <= len(data["prompt"]) <= max_prompt:
        errors["prompt"] = f"Текст: 1ден {max_prompt}гө чейин белги"
    if data["hint"] and len(data["hint"]) > 200:
        errors["hint"] = "Жардам: 200 белгиден ашпасын"
    if data["explanation"] and len(data["explanation"]) > 1000:
        errors["explanation"] = "Түшүндүрмө: 1000 белгиден ашпасын"

    if game_type == "rebus":
        answer = _text(form, "correct_answer")
        if not 1 <= len(answer) <= 100:
            errors["correct_answer"] = "Жооп: 1ден 100гө чейин белги"
        accepted = split_accepted(_text(form, "accepted_answers"))
        if any(len(a) > 100 for a in accepted) or len("|".join(accepted)) > 500:
            errors["accepted_answers"] = "Жооптордун тизмеси өтө узун"
        data["correct_answer"] = answer
        data["accepted_answers"] = "|".join(accepted) or None
    elif game_type == "arabic":
        if data["prompt"] and not _ARABIC_LETTER.search(data["prompt"]):
            errors["prompt"] = "Текстти араб тамгалары менен жазыңыз"
        data["hint"] = None
        data["correct_answer"] = ""  # чтение оценивает учитель; пустая строка нужна для CHECK таблицы
    elif game_type == "quiz":
        for i in range(1, 5):
            option = _text(form, f"option_{i}")
            if not 1 <= len(option) <= 200:
                errors[f"option_{i}"] = "Вариант: 1ден 200гө чейин белги"
            data[f"option_{i}"] = option
        value = _text(form, "correct_option")
        if value not in ("1", "2", "3", "4"):
            errors["correct_option"] = "Туура жоопту белгилеңиз"
        else:
            data["correct_option"] = int(value)
    else:
        errors["game_type"] = "Белгисиз оюн түрү"

    if errors:
        raise FormErrors(errors)
    return data


def get_owned_set(conn: sqlite3.Connection, set_id: int, admin_id: int) -> dict:
    """Набор, принадлежащий администратору, иначе 404/403."""
    item = repo.get_set(conn, set_id)
    if not item:
        raise NotFoundError("Топтом табылган жок")
    if item["owner_id"] != admin_id:
        raise PermissionDeniedError("Бул сиздин топтом эмес")
    return item


def get_owned_question(conn: sqlite3.Connection, question_id: int, admin_id: int) -> tuple[dict, dict]:
    """Вопрос и его набор с проверкой владения."""
    question = repo.get_question(conn, question_id)
    if not question:
        raise NotFoundError("Суроо табылган жок")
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


ADVANCE_MODES = {"auto": "Автоматтык", "manual": "Кол менен"}


def validate_room_settings(form: Mapping[str, Any]) -> dict[str, Any]:
    """Настройки начисления баллов и перехода между вопросами. Бросает FormErrors."""
    errors: dict[str, str] = {}
    data: dict[str, Any] = {
        "base_points": _int_in_range(form, "base_points", 0, 5000, 500, errors, "Негизги упай"),
        "speed_bonus_enabled": 1 if _text(form, "speed_bonus_enabled") in ("1", "on", "true") else 0,
        "speed_bonus_max": _int_in_range(form, "speed_bonus_max", 0, 5000, 500, errors, "Ылдамдык бонусу"),
        "advance_mode": _text(form, "advance_mode") or "auto",
        "advance_delay": _int_in_range(form, "advance_delay", 2, 10, 3, errors, "Тыныгуу"),
        "reading_mode": _text(form, "reading_mode") or "all",
    }
    if data["reading_mode"] not in READING_MODES:
        errors["reading_mode"] = "Окуу тартибин тандаңыз"
    if data["advance_mode"] not in ADVANCE_MODES:
        errors["advance_mode"] = "Өтүү тартибин тандаңыз"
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
        raise NotFoundError("Оюн табылган жок")
    if room["host_id"] != admin_id:
        raise PermissionDeniedError("Бул сиздин оюн эмес")
    return room


# ======================================================================
# История игр
# ======================================================================
OLD_DAYS_CHOICES = (7, 30, 90, 365)
FULL_CLEANUP_WORD = "ӨЧҮРҮҮ"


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
        raise ValidationError("Мөөнөттү тандаңыз: 7, 30, 90 же 365 күн")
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
        raise ConflictError("Жүрүп жаткан оюнду өчүрүүгө болбойт. Адегенде аны бүтүрүңүз же токтотуңуз.",
                            code="ROOM_ACTIVE")
    return room


def full_cleanup(conn: sqlite3.Connection, admin_id: int, upload_dir: str, confirm_word: str) -> dict[str, int]:
    """Полная очистка игровых данных ведущего + неиспользуемых загруженных файлов."""
    if (confirm_word or "").strip().upper() != FULL_CLEANUP_WORD:
        raise ValidationError(f"Толук тазалоо үчүн «{FULL_CLEANUP_WORD}» деген сөздү жазыңыз")
    rooms = repo.delete_inactive_rooms(conn, admin_id)
    files = helpers.delete_orphan_files(conn, upload_dir)
    return {"rooms": rooms, "files": files}
