"""The Nepal calendar (UTC+05:45), which decides when the daily word changes."""
from datetime import UTC, date, datetime, timedelta

NPT_OFFSET = timedelta(hours=5, minutes=45)
DAY = timedelta(days=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EPOCH_DATE = date(1970, 1, 1)


def npt_day_number(at: datetime) -> int:
    """Whole days since 1970-01-01 on the Nepal Time calendar. `at` must be timezone-aware."""
    if at.tzinfo is None:
        raise ValueError("npt_day_number needs a timezone-aware datetime")
    return (at.astimezone(UTC) - _EPOCH + NPT_OFFSET) // DAY


def next_daily_at(today: int) -> datetime:
    """When the next daily word arrives: the next Nepal midnight, in UTC."""
    return _EPOCH + (today + 1) * DAY - NPT_OFFSET


def day_number_of(d: date) -> int:
    """The Nepal day number of a calendar date (a date in Nepal is the same day number at its local midnight)."""
    return (d - _EPOCH_DATE).days


def date_of(day: int) -> date:
    return _EPOCH_DATE + timedelta(days=day)


def range_bounds(name: str, today: int) -> tuple[int | None, int]:
    """Inclusive Nepal day numbers (first, last) of "day", "week" (Monday to Sunday), "month" or "all" (no first day)."""
    if name == "day":
        return today, today
    if name == "all":
        return None, today
    if name == "week":
        monday = today - (today + 3) % 7  # day 0, 1970-01-01, was a Thursday
        return monday, monday + 6
    if name == "month":
        d = date_of(today)
        first = d.replace(day=1)
        following = (first.replace(year=first.year + 1, month=1) if first.month == 12 else first.replace(month=first.month + 1))
        return day_number_of(first), day_number_of(following) - 1
    raise ValueError(f"unknown range {name!r}")
