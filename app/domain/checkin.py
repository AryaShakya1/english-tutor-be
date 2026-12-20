"""The Dashboard's check-in: which days of this week a person finished a daily game, and the streak of such days.

Pure: no database, no clock, no HTTP. A day is a check-in day when a daily word or the daily crossword was finished on
it; building that set of day numbers is the service's job. The streak rule is the crossword's one (counted back from
today, or from yesterday while today is still empty), so a streak does not read zero before the day's games are done.
"""
from dataclasses import dataclass

from app.domain.clock import date_of, range_bounds
from app.domain.crossword_streak import streak

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class WeekDay:
    day: int  # Nepal day number
    weekday: str
    state: str  # "done" | "today" | "missed" | "upcoming"


def checkin_streak(days: set[int], today: int) -> int:
    return streak(days, today)


def week_states(days: set[int], today: int) -> list[WeekDay]:
    """Monday to Sunday of the week that holds `today`, each with the state the viewer sees."""
    monday, _ = range_bounds("week", today)
    out = []
    for offset in range(7):
        day = monday + offset
        if day > today:
            state = "upcoming"
        elif day in days:
            state = "done"
        elif day == today:
            state = "today"
        else:
            state = "missed"
        out.append(WeekDay(day, WEEKDAYS[date_of(day).weekday()], state))
    return out
