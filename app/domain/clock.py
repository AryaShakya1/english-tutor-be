"""The Nepal calendar (UTC+05:45), which decides when the daily word changes."""
from datetime import UTC, datetime, timedelta

NPT_OFFSET = timedelta(hours=5, minutes=45)
DAY = timedelta(days=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def npt_day_number(at: datetime) -> int:
    """Whole days since 1970-01-01 on the Nepal Time calendar. `at` must be timezone-aware."""
    if at.tzinfo is None:
        raise ValueError("npt_day_number needs a timezone-aware datetime")
    return (at.astimezone(UTC) - _EPOCH + NPT_OFFSET) // DAY


def next_daily_at(today: int) -> datetime:
    """When the next daily word arrives: the next Nepal midnight, in UTC."""
    return _EPOCH + (today + 1) * DAY - NPT_OFFSET
