"""The Dashboard check-in rule: the streak of check-in days and the week row (TC-004 to TC-007, TC-010 to TC-013)."""
from datetime import date

from app.domain.checkin import checkin_streak, week_states
from app.domain.clock import day_number_of

D = 100
SAT = day_number_of(date(2026, 12, 19))  # a Saturday
MON = SAT - 5


def test_counts_consecutive_days_ending_today():  # TC-004
    assert checkin_streak({D - 2, D - 1, D}, D) == 3


def test_an_empty_today_does_not_read_zero():  # TC-005
    assert checkin_streak({D - 2, D - 1}, D) == 2


def test_a_gap_breaks_the_streak():  # TC-006
    assert checkin_streak({D - 2, D}, D) == 1
    assert checkin_streak(set(), D) == 0


def test_a_team_day_is_any_members_day():  # TC-007
    a, b = {D - 1, D}, {D - 2}
    assert checkin_streak(a | b, D) == 3


def test_a_one_member_team_equals_that_members_streak():  # TC-010
    mine = {D - 1, D}
    team_days = set().union(*[mine])  # a team of one: the union of one member's days
    assert checkin_streak(team_days, D) == checkin_streak(mine, D) == 2


def test_a_normal_week():  # TC-011
    days = {MON, MON + 1, MON + 3, MON + 4}
    week = week_states(days, SAT)
    assert [w.state for w in week] == ["done", "done", "missed", "done", "done", "today", "upcoming"]
    assert [w.weekday for w in week] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    assert [w.day for w in week] == list(range(MON, MON + 7))


def test_a_finished_today_is_done():  # TC-012
    week = week_states({MON + 5}, SAT)
    assert week[5].state == "done"
    assert week[6].state == "upcoming"


def test_monday_with_nothing_finished():  # TC-013
    week = week_states(set(), MON)
    assert [w.state for w in week] == ["today"] + ["upcoming"] * 6


def test_sunday_closes_the_week():  # TC-013
    sunday = MON + 6
    week = week_states({MON}, sunday)
    assert [w.state for w in week] == ["done"] + ["missed"] * 5 + ["today"]
    assert week[0].day == MON


def test_days_outside_the_week_are_ignored():  # TC-013
    week = week_states({MON - 1, SAT + 1}, SAT)
    assert [w.state for w in week] == ["missed"] * 5 + ["today", "upcoming"]
