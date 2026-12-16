"""Подсчёт очков: основные баллы + бонус за скорость (только на сервере)."""
import pytest

from app.game.rules import calculate_points, max_points


@pytest.mark.parametrize("elapsed,expected", [(0, 1000), (5000, 750), (10000, 500), (99999, 500), (-5, 1000)])
def test_bonus_decreases_with_time(elapsed, expected):
    assert calculate_points(500, 500, True, elapsed, 10000, True) == expected


def test_wrong_answer_gets_zero():
    assert calculate_points(500, 500, True, 0, 10000, False) == 0
    assert calculate_points(500, 500, False, 0, 10000, False) == 0


def test_bonus_disabled_gives_only_base():
    assert calculate_points(300, 700, False, 0, 10000, True) == 300
    assert calculate_points(300, 700, False, 9999, 10000, True) == 300


def test_custom_values_and_zero_duration():
    assert calculate_points(200, 800, True, 2500, 10000, True) == 200 + 600
    assert calculate_points(700, 300, True, 10, 0, True) == 1000


def test_max_points_preview():
    assert max_points(500, 500, True) == 1000
    assert max_points(500, 500, False) == 500
