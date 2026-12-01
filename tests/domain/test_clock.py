"""Nepal calendar helpers: dates to day numbers, and the Day / Week / Month / All ranges (TC-C33)."""
from datetime import date

import pytest

from app.domain.clock import day_number_of, range_bounds


def d(s: str) -> int:
    return day_number_of(date.fromisoformat(s))


def test_a_date_is_its_days_since_the_epoch():
    assert day_number_of(date(1970, 1, 1)) == 0
    assert d("2026-12-01") == 20788


@pytest.mark.parametrize(
    ("today", "first", "last"),
    [
        ("2026-12-07", "2026-12-07", "2026-12-13"),  # a Monday starts its own week
        ("2026-12-06", "2026-11-30", "2026-12-06"),  # a Sunday ends the week that began on Monday 30 Nov
        ("2026-12-03", "2026-11-30", "2026-12-06"),  # midweek, across a month end
        ("2027-01-01", "2026-12-28", "2027-01-03"),  # across the year end
    ],
)
def test_the_week_runs_monday_to_sunday(today, first, last):  # TC-C33
    assert range_bounds("week", d(today)) == (d(first), d(last))


@pytest.mark.parametrize(
    ("today", "first", "last"),
    [
        ("2026-12-01", "2026-12-01", "2026-12-31"),  # the 1st
        ("2026-12-31", "2026-12-01", "2026-12-31"),  # the last day of a 31-day month
        ("2026-02-15", "2026-02-01", "2026-02-28"),  # a short month
        ("2028-02-29", "2028-02-01", "2028-02-29"),  # a leap year
        ("2026-12-15", "2026-12-01", "2026-12-31"),  # December rolls into January for the end bound
    ],
)
def test_the_month_is_the_calendar_month(today, first, last):  # TC-C33
    assert range_bounds("month", d(today)) == (d(first), d(last))


def test_day_and_all():  # TC-C33
    assert range_bounds("day", 20788) == (20788, 20788)
    assert range_bounds("all", 20788) == (None, 20788)


@pytest.mark.parametrize("bad", ["year", "", "Day", None])
def test_an_unknown_range_is_refused(bad):  # TC-C33
    with pytest.raises(ValueError):
        range_bounds(bad, 20788)
