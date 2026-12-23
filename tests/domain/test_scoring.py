"""Points for a finished daily game (TC-001, TC-002)."""
import pytest

from app.domain.scoring import crossword_points, hunt_points, word_points, world_points


@pytest.mark.parametrize(
    ("won", "guesses", "hints", "points"),
    [(True, 1, 0, 10), (True, 3, 0, 8), (True, 6, 0, 5), (True, 3, 1, 7), (True, 6, 6, 0), (False, 6, 0, 0)],
)
def test_word_points(won, guesses, hints, points):  # TC-001
    assert word_points(won, guesses, hints) == points


@pytest.mark.parametrize(
    ("status", "hints", "points"),
    [("solved", 0, 10), ("solved", 1, 8), ("solved", 3, 4), ("revealed", 2, 0), ("in_progress", 1, 0)],
)
def test_crossword_points(status, hints, points):  # TC-002
    assert crossword_points(status, hints) == points


@pytest.mark.parametrize(("score", "points"), [(500, 10), (475, 9), (50, 1), (25, 0), (0, 0)])
def test_world_points(score, points):
    assert world_points(score) == points


@pytest.mark.parametrize(("score", "points"), [(500, 10), (475, 9), (50, 1), (0, 0)])
def test_hunt_points(score, points):
    assert hunt_points(score) == points
