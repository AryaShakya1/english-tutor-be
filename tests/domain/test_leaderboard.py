"""Team ranking rules (TC-L01, TC-L02): pure functions."""
from datetime import UTC, datetime, timedelta

from app.domain.leaderboard import DailyEntry, WeeklyEntry, rank_daily, rank_weekly

T0 = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def order(ranked):
    return [(r.entry.name, r.rank) for r in ranked]


def test_daily_solved_first_then_fewer_guesses_then_earlier_finish():  # TC-L01
    entries = [
        DailyEntry("1", "slow", "finished", True, 3, at(30)),
        DailyEntry("2", "quick", "finished", True, 3, at(10)),
        DailyEntry("3", "ace", "finished", True, 2, at(50)),
        DailyEntry("4", "unlucky", "finished", False, 6, at(5)),
    ]
    assert order(rank_daily(entries)) == [("ace", 1), ("quick", 2), ("slow", 3), ("unlucky", 4)]


def test_daily_lost_players_rank_by_finish_time_and_come_after_solvers():
    entries = [
        DailyEntry("1", "late loss", "finished", False, 6, at(40)),
        DailyEntry("2", "early loss", "finished", False, 6, at(20)),
        DailyEntry("3", "winner", "finished", True, 6, at(90)),
    ]
    assert order(rank_daily(entries)) == [("winner", 1), ("early loss", 2), ("late loss", 3)]


def test_daily_missing_finish_time_sorts_last_among_equals_and_never_fails():
    entries = [
        DailyEntry("1", "old game", "finished", True, 3, None),
        DailyEntry("2", "new game", "finished", True, 3, at(10)),
    ]
    assert order(rank_daily(entries)) == [("new game", 1), ("old game", 2)]


def test_daily_playing_and_not_played_are_unranked_and_listed_last():
    entries = [
        DailyEntry("1", "zed", "not-played"),
        DailyEntry("2", "bea", "playing"),
        DailyEntry("3", "amy", "not-played"),
        DailyEntry("4", "cal", "finished", True, 4, at(1)),
    ]
    assert order(rank_daily(entries)) == [("cal", 1), ("bea", None), ("amy", None), ("zed", None)]


def test_weekly_more_days_solved_then_fewer_guesses_then_earlier_last_solve():  # TC-L02
    entries = [
        WeeklyEntry("1", "three days", 3, 3, 12, at(100)),
        WeeklyEntry("2", "two days", 2, 2, 4, at(1)),
        WeeklyEntry("3", "three fewer", 3, 4, 9, at(200)),
        WeeklyEntry("4", "three fewer earlier", 3, 3, 9, at(150)),
    ]
    assert order(rank_weekly(entries)) == [
        ("three fewer earlier", 1), ("three fewer", 2), ("three days", 3), ("two days", 4),
    ]


def test_weekly_someone_who_only_lost_is_ranked_below_solvers_and_nonplayers_are_unranked():
    entries = [
        WeeklyEntry("1", "never", 0, 0, 0, None),
        WeeklyEntry("2", "lost once", 0, 1, 0, None),
        WeeklyEntry("3", "solved", 1, 1, 5, at(5)),
    ]
    assert order(rank_weekly(entries)) == [("solved", 1), ("lost once", 2), ("never", None)]
