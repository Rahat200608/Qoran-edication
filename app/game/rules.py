"""Правила игр: что показывать игроку, как проверять ответ, сколько начислять очков."""
from __future__ import annotations

import re
import unicodedata
from typing import Any


# ======================================================================
# Типы игр: «Ребусы» и «Правда или ложь»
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
    title = "Ребусы"
    MAX_LENGTH = 100

    def public_question(self, q):
        data = super().public_question(q)
        data["hint"] = q.get("hint")
        data["answer_length"] = len(normalize_answer(q.get("correct_answer") or ""))
        return data

    def parse_answer(self, payload):
        text = payload.get("answer")
        if not isinstance(text, str):
            raise AnswerFormatError("Введите ответ")
        text = text.strip()
        if not 1 <= len(text) <= self.MAX_LENGTH:
            raise AnswerFormatError("Ответ: от 1 до 100 символов")
        if not normalize_answer(text):
            raise AnswerFormatError("Ответ должен содержать буквы или цифры")
        return {"answer_text": text, "answer_bool": None}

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


class TruthOrLieGame(GameType):
    """«Правда или ложь»: игрок выбирает true/false."""

    key = "truth_or_lie"
    title = "Правда или ложь"

    def parse_answer(self, payload):
        value = payload.get("answer")
        if not isinstance(value, bool):
            raise AnswerFormatError("Выберите «Правда» или «Ложь»")
        return {"answer_text": None, "answer_bool": int(value)}

    def is_correct(self, q, answer):
        return answer["answer_bool"] == q.get("correct_bool")

    def reveal(self, q):
        return {"correct_bool": bool(q.get("correct_bool")), "explanation": q.get("explanation")}

    def stats(self, q, answers, total_players):
        data = super().stats(q, answers, total_players)
        data["truth"] = sum(1 for a in answers if a.get("answer_bool") == 1)
        data["lie"] = sum(1 for a in answers if a.get("answer_bool") == 0)
        return data


GAME_TYPES: dict[str, GameType] = {g.key: g for g in (RebusGame(), TruthOrLieGame())}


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
