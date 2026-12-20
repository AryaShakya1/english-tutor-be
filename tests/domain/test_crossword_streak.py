"""The crossword streak rule (TC-004, TC-005, TC-006)."""
from app.domain.crossword_streak import best_streak, streak

D = 100


def test_counts_consecutive_solved_days_ending_today():  # TC-004
    assert streak({D - 2, D - 1, D}, D) == 3


def test_survives_an_unplayed_today():  # TC-005
    assert streak({D - 2, D - 1}, D) == 2
    assert streak({D - 1}, D) == 1


def test_a_gap_restarts_the_count():  # TC-006
    assert streak({D - 3, D - 1, D}, D) == 2


def test_nothing_recent_is_zero():  # TC-006
    assert streak({D - 2}, D) == 0
    assert streak(set(), D) == 0


def test_a_revealed_day_is_absent_and_breaks_the_run():  # TC-006
    # D-2 solved, D-1 revealed (not in the set), D solved
    assert streak({D - 2, D}, D) == 1


def test_the_best_streak_is_the_longest_run_ever():  # TC-012
    assert best_streak({1, 2, 3, 7, 8}) == 3
    assert best_streak(set()) == 0
    assert best_streak({5}) == 1
    assert best_streak({1, 2, 4, 5}) == 2  # a revealed (absent) day splits the runs
