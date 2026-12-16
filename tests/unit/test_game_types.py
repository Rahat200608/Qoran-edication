"""Этапы 7–8: правила «Ребусов» и «Правды или лжи»."""
import pytest

from app.game.rules import AnswerFormatError, RebusGame, TruthOrLieGame, normalize_answer

REBUS = {"id": 1, "position": 1, "prompt": "100Л", "image_url": None, "hint": "Мебель",
         "correct_answer": "Стол", "accepted_answers": "столик|письменный стол", "explanation": "100+Л",
         "time_limit": 30, "points": 1000, "correct_bool": None}
TRUTH = {"id": 2, "position": 1, "prompt": "Солнце — звезда", "image_url": None, "hint": None,
         "correct_answer": None, "accepted_answers": None, "explanation": "Да", "time_limit": 15,
         "points": 1000, "correct_bool": 1}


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


@pytest.mark.parametrize("value,ok", [(True, True), (False, False)])
def test_truth_check(value, ok):
    game = TruthOrLieGame()
    assert game.is_correct(TRUTH, game.parse_answer({"answer": value})) is ok


@pytest.mark.parametrize("payload", [{}, {"answer": "true"}, {"answer": 1}, {"answer": None}])
def test_truth_requires_boolean(payload):
    with pytest.raises(AnswerFormatError):
        TruthOrLieGame().parse_answer(payload)


def test_truth_public_reveal_stats():
    game = TruthOrLieGame()
    assert "correct_bool" not in game.public_question(TRUTH)
    assert game.reveal(TRUTH) == {"correct_bool": True, "explanation": "Да"}
    stats = game.stats(TRUTH, [{"is_correct": 1, "answer_bool": 1}, {"is_correct": 0, "answer_bool": 0}], 3)
    assert (stats["truth"], stats["lie"], stats["no_answer"]) == (1, 1, 1)
