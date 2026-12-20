"""Which team streaks get a line in the activity feed (TC-009)."""
import pytest

from app.domain.team_events import MILESTONES, is_milestone


@pytest.mark.parametrize("days", [3, 7, 14, 30, 50, 100])
def test_the_milestones_are_celebrated(days):  # TC-009
    assert is_milestone(days)


@pytest.mark.parametrize("days", [0, 1, 2, 4, 6, 8, 29, 31, 99, 101])
def test_every_other_streak_is_quiet(days):  # TC-009
    assert not is_milestone(days)


def test_the_list_is_in_order():  # TC-009
    assert list(MILESTONES) == sorted(MILESTONES)
