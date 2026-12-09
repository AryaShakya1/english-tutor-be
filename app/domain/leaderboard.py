"""Team rankings. Pure functions: no database, no clock, no HTTP.

Daily: today's word. Solved first (fewer guesses, then earlier finish), then not solved (earlier finish), then
people still playing, then people who have not played. Only the finished are ranked.

Weekly: the Nepal week. More days solved first, then fewer guesses spent on those days, then the earlier last solve.
Everyone with at least one finished daily game that week is ranked; the rest are listed after them, unranked.
"""
from dataclasses import dataclass
from datetime import UTC, datetime

_LATEST = datetime.max.replace(tzinfo=UTC)


def _when(at: datetime | None) -> datetime:
    """A sort key where a missing time (a game from before finish times were kept) sorts last."""
    if at is None:
        return _LATEST
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at


@dataclass(frozen=True)
class DailyEntry:
    user_id: str
    name: str
    status: str  # "finished" | "playing" | "not-played"
    won: bool = False
    guesses: int = 0
    finished_at: datetime | None = None


@dataclass(frozen=True)
class Ranked:
    entry: object
    rank: int | None


def rank_daily(entries: list[DailyEntry]) -> list[Ranked]:
    def key(e: DailyEntry):
        if e.status == "finished":
            return (0, 0 if e.won else 1, e.guesses if e.won else 0, _when(e.finished_at), e.name.lower())
        return (1 if e.status == "playing" else 2, 0, 0, _LATEST, e.name.lower())

    ordered = sorted(entries, key=key)
    out: list[Ranked] = []
    place = 0
    for e in ordered:
        if e.status == "finished":
            place += 1
            out.append(Ranked(e, place))
        else:
            out.append(Ranked(e, None))
    return out


@dataclass(frozen=True)
class WeeklyEntry:
    user_id: str
    name: str
    days_solved: int = 0
    days_played: int = 0
    guesses_on_solved: int = 0
    last_solved_at: datetime | None = None


def rank_weekly(entries: list[WeeklyEntry]) -> list[Ranked]:
    def key(e: WeeklyEntry):
        if e.days_played > 0:
            return (0, -e.days_solved, e.guesses_on_solved, _when(e.last_solved_at), e.name.lower())
        return (1, 0, 0, _LATEST, e.name.lower())

    out: list[Ranked] = []
    place = 0
    for e in sorted(entries, key=key):
        if e.days_played > 0:
            place += 1
            out.append(Ranked(e, place))
        else:
            out.append(Ranked(e, None))
    return out
