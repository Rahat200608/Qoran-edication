"""Правила игр: что показывать игроку, как проверять ответ, сколько начислять очков."""
from __future__ import annotations

import re
import unicodedata
from typing import Any


# ======================================================================
# Типы игр: «Ребус», «Тест» и «Тез окуу»
# ======================================================================
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


class AnswerFormatError(ValueError):
    """Ответ игрока в неверном формате."""


def normalize_answer(text: str) -> str:
    """Нормализует слово-ответ: регистр, «ё»→«е», пробелы, дефисы и знаки препинания."""
    text = unicodedata.normalize("NFKC", text or "").lower().replace("ё", "е")
    return _NON_WORD.sub("", text).replace("_", "")


class GameType:
    key = ""
    title = ""

    def public_question(self, q: dict[str, Any]) -> dict[str, Any]:
        """Вопрос для игроков — БЕЗ правильного ответа."""
        return {
            "id": q["id"],
            "position": q["position"],
            "prompt": q["prompt"],
            "image_url": q.get("image_url"),
            "time_limit": q["time_limit"],
            "points": q["points"],
        }

    def read_seconds(self, q: dict[str, Any]) -> int:
        """Сколько секунд в начале вопроса отводится на чтение текста (добавляется к времени вопроса)."""
        return 0

    def parse_answer(self, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def is_correct(self, q: dict[str, Any], answer: dict[str, Any]) -> bool:
        raise NotImplementedError

    def reveal(self, q: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def stats(self, q: dict[str, Any], answers: list[dict[str, Any]], total_players: int) -> dict[str, Any]:
        correct = sum(1 for a in answers if a["is_correct"])
        return {
            "answered": len(answers),
            "correct": correct,
            "wrong": len(answers) - correct,
            "no_answer": max(total_players - len(answers), 0),
        }


class RebusGame(GameType):
    """«Ребусы»: игрок вводит слово-ответ."""

    key = "rebus"
    title = "Ребус"
    MAX_LENGTH = 100

    def public_question(self, q):
        data = super().public_question(q)
        data["hint"] = q.get("hint")
        data["answer_length"] = len(normalize_answer(q.get("correct_answer") or ""))
        return data

    def parse_answer(self, payload):
        text = payload.get("answer")
        if not isinstance(text, str):
            raise AnswerFormatError("Жоопту жазыңыз")
        text = text.strip()
        if not 1 <= len(text) <= self.MAX_LENGTH:
            raise AnswerFormatError("Жооп: 1ден 100гө чейин белги")
        if not normalize_answer(text):
            raise AnswerFormatError("Жоопто тамга же сан болушу керек")
        return {"answer_text": text, "answer_option": None}

    def accepted(self, q) -> set[str]:
        variants = [q.get("correct_answer") or ""]
        variants += (q.get("accepted_answers") or "").split("|")
        return {normalize_answer(v) for v in variants if normalize_answer(v)}

    def is_correct(self, q, answer):
        return normalize_answer(answer["answer_text"]) in self.accepted(q)

    def reveal(self, q):
        others = [v for v in (q.get("accepted_answers") or "").split("|") if v]
        return {"correct_answer": q.get("correct_answer"), "accepted_answers": others,
                "explanation": q.get("explanation")}

    def stats(self, q, answers, total_players):
        data = super().stats(q, answers, total_players)
        # Популярные неверные ответы помогают учителю разобрать ошибки
        wrong: dict[str, int] = {}
        for a in answers:
            if not a["is_correct"] and a.get("answer_text"):
                key = a["answer_text"].strip().lower()[:30]
                wrong[key] = wrong.get(key, 0) + 1
        data["top_wrong"] = sorted(wrong.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        return data


OPTION_LETTERS = ("А", "Б", "В", "Г")


class QuizGame(GameType):
    """«Тест»: четыре варианта А–Г, верный — один. Игрок присылает номер варианта 1–4."""

    key = "quiz"
    title = "Тест"

    def public_question(self, q):
        data = super().public_question(q)
        data["options"] = [q.get(f"option_{i}") or "" for i in range(1, 5)]
        return data

    def parse_answer(self, payload):
        value = payload.get("answer")
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4:
            raise AnswerFormatError("Жоопту тандаңыз: А, Б, В же Г")
        return {"answer_text": None, "answer_option": value}

    def is_correct(self, q, answer):
        return answer["answer_option"] == q.get("correct_option")

    def reveal(self, q):
        return {"correct_option": q.get("correct_option"), "explanation": q.get("explanation")}

    def stats(self, q, answers, total_players):
        data = super().stats(q, answers, total_players)
        data["options"] = [sum(1 for a in answers if a.get("answer_option") == i) for i in range(1, 5)]
        return data


class ReadingGame(QuizGame):
    """«Тез окуу» (скорочтение): сначала текст показывается не дольше read_seconds, затем он исчезает,
    и участник отвечает на вопрос по тексту (варианты А–Г). Прочитавший раньше нажимает «Окуп бүттүм»
    и сразу переходит к вопросу; бонус за скорость считается с начала вопроса, поэтому быстрое
    чтение и быстрый ответ дают больше очков. Время вопроса = read_seconds + time_limit."""

    key = "reading"
    title = "Тез окуу"
    DEFAULT_READ_SECONDS = 20

    def read_seconds(self, q):
        return int(q.get("read_seconds") or self.DEFAULT_READ_SECONDS)

    def public_question(self, q):
        data = super().public_question(q)
        data["passage"] = q.get("passage") or ""
        data["words"] = len((q.get("passage") or "").split())
        return data

    def reveal(self, q):
        data = super().reveal(q)
        data["passage"] = q.get("passage") or ""
        return data


GAME_TYPES: dict[str, GameType] = {g.key: g for g in (RebusGame(), QuizGame(), ReadingGame())}


def get_game_type(key: str) -> GameType:
    return GAME_TYPES[key]


# ======================================================================
# Подсчёт очков
# ======================================================================


def calculate_points(base_points: int, bonus_max: int, bonus_enabled: bool,
                     elapsed_ms: int, duration_ms: int, correct: bool) -> int:
    """Очки за ответ (считаются только на сервере).

    Неверный ответ — 0. Верный — основные баллы плюс бонус за скорость:
    bonus_max × (1 − elapsed / duration), т. е. мгновенный ответ получает весь бонус,
    ответ в последнюю секунду — почти ничего. Без ответа очки не начисляются вовсе.
    """
    if not correct:
        return 0
    points = max(base_points, 0)
    if bonus_enabled and bonus_max > 0:
        if duration_ms <= 0:
            return points + bonus_max
        ratio = min(max(elapsed_ms, 0), duration_ms) / duration_ms
        points += round(bonus_max * (1 - ratio))
    return points


def max_points(base_points: int, bonus_max: int, bonus_enabled: bool) -> int:
    """Максимум за один вопрос: основные баллы + полный бонус за скорость (если включён)."""
    return max(base_points, 0) + (max(bonus_max, 0) if bonus_enabled else 0)
