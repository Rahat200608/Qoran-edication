"""Правила «Ребуса» и «Теста» (варианты А–Г)."""
import pytest

from app.game.rules import AnswerFormatError, QuizGame, RebusGame, normalize_answer

REBUS = {"id": 1, "position": 1, "prompt": "100Л", "image_url": None, "hint": "Мебель",
         "correct_answer": "Стол", "accepted_answers": "столик|письменный стол", "explanation": "100+Л",
         "time_limit": 30, "points": 1000, "correct_option": None}
QUIZ = {"id": 2, "position": 1, "prompt": "Куранда канча сүрө бар?", "image_url": None, "hint": None,
        "correct_answer": None, "accepted_answers": None, "explanation": "114", "time_limit": 15,
        "points": 1000, "option_1": "100", "option_2": "114", "option_3": "120", "option_4": "99",
        "correct_option": 2}


@pytest.mark.parametrize("raw,expected", [
    ("  СтОл ", "стол"), ("Ёлка", "елка"), ("пол-года", "полгода"), ("стол!", "стол"), ("Ｓｔｏｌ", "stol"),
])
def test_normalize_answer(raw, expected):
    assert normalize_answer(raw) == expected


@pytest.mark.parametrize("answer,ok", [
    ("стол", True), ("СТОЛ", True), (" стол. ", True), ("столик", True), ("Письменный  стол", True),
    ("стул", False), ("сто л", True), ("100л", False),
])
def test_rebus_check(answer, ok):
    game = RebusGame()
    assert game.is_correct(REBUS, game.parse_answer({"answer": answer})) is ok


@pytest.mark.parametrize("payload", [{}, {"answer": ""}, {"answer": "   "}, {"answer": "!!!"},
                                     {"answer": 5}, {"answer": "x" * 101}])
def test_rebus_rejects_bad_answer(payload):
    with pytest.raises(AnswerFormatError):
        RebusGame().parse_answer(payload)


def test_rebus_public_question_hides_answer():
    public = RebusGame().public_question(REBUS)
    assert public["answer_length"] == 4 and public["hint"] == "Мебель"
    assert not {"correct_answer", "accepted_answers", "explanation"} & public.keys()


def test_rebus_reveal_and_stats():
    game = RebusGame()
    assert game.reveal(REBUS) == {"correct_answer": "Стол", "accepted_answers": ["столик", "письменный стол"],
                                  "explanation": "100+Л"}
    answers = [{"is_correct": 1, "answer_text": "стол"}, {"is_correct": 0, "answer_text": "Стул"},
               {"is_correct": 0, "answer_text": "стул"}, {"is_correct": 0, "answer_text": "пол"}]
    stats = game.stats(REBUS, answers, total_players=6)
    assert (stats["correct"], stats["wrong"], stats["no_answer"]) == (1, 3, 2)
    assert stats["top_wrong"][0] == ("стул", 2)


@pytest.mark.parametrize("value,ok", [(2, True), (1, False), (4, False)])
def test_quiz_check(value, ok):
    game = QuizGame()
    assert game.is_correct(QUIZ, game.parse_answer({"answer": value})) is ok


@pytest.mark.parametrize("payload", [{}, {"answer": "2"}, {"answer": True}, {"answer": None},
                                     {"answer": 0}, {"answer": 5}])
def test_quiz_requires_option_number(payload):
    with pytest.raises(AnswerFormatError):
        QuizGame().parse_answer(payload)


def test_quiz_public_reveal_stats():
    game = QuizGame()
    public = game.public_question(QUIZ)
    assert "correct_option" not in public and public["options"] == ["100", "114", "120", "99"]
    assert game.reveal(QUIZ) == {"correct_option": 2, "explanation": "114"}
    answers = [{"is_correct": 1, "answer_option": 2}, {"is_correct": 0, "answer_option": 1},
               {"is_correct": 1, "answer_option": 2}]
    stats = game.stats(QUIZ, answers, 4)
    assert stats["options"] == [1, 2, 0, 0] and stats["no_answer"] == 1
