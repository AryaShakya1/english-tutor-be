"""The Dashboard's check-in: the viewer's streak, the team's streak and this week's row.

A day is a check-in day for someone when they finished the daily word (won or lost) or the daily crossword (solved or
revealed) on it; practice words do not count. The team's days are the union of its members' days, each counted only
from the day that member joined, so history from before someone joined never lifts the team's streak. What leaves the
server is two streak lengths, a date and seven day states: no names, no days of anyone else.
"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.db.models import User
from app.domain.checkin import WeekDay, checkin_streak, week_states
from app.domain.clock import date_of, npt_day_number
from app.services.finished_days import finished_days
from app.services.leaderboard_service import _members
from app.services.team_service import member_team


@dataclass(frozen=True)
class CheckinWeekDay:
    date: date
    weekday: str
    state: str


@dataclass(frozen=True)
class Checkin:
    personal_streak: int
    team_streak: int | None  # null without a team
    today: date
    week: list[CheckinWeekDay]


def _week(week: list[WeekDay]) -> list[CheckinWeekDay]:
    return [CheckinWeekDay(date_of(w.day), w.weekday, w.state) for w in week]


def checkin(session: Session, user: User, raw_team_id: str | None, today: int) -> Checkin:
    """`raw_team_id` None gives the solo shape. A team the viewer is not in is a 404 (`member_team`), like every team route."""
    me = user.player
    if raw_team_id is None:
        mine = finished_days(session, [me.id], today)[me.id]
        return Checkin(checkin_streak(mine, today), None, date_of(today), _week(week_states(mine, today)))
    team, _ = member_team(session, user, raw_team_id)
    members = _members(session, team)
    days = finished_days(session, [p.id for _, _, p in members], today)
    union: set[int] = set()
    for member, _, player in members:
        joined = npt_day_number(member.joined_at)
        union |= {d for d in days[player.id] if d >= joined}
    mine = days[me.id]
    return Checkin(checkin_streak(mine, today), checkin_streak(union, today), date_of(today), _week(week_states(mine, today)))
