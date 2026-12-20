"""Team rankings. Pure functions: no database, no clock, no HTTP.

Every board is ranked by one number: the day's points (daily) or the average points per day played (weekly), from
`app/domain/scoring.py`. Anyone who finished at least one game is ranked; equal scores share a rank and the next rank
follows without a gap (1, 1, 2, 3). Inside a tie the list shows more days played first, then the name. Everyone else is
listed after them, unranked.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ScoreEntry:
    user_id: str
    name: str
    score: float  # daily: points; weekly: average points per day played
    ranked: bool  # finished at least one game in the range
    days_played: int = 0  # only orders the display inside a tie


@dataclass(frozen=True)
class Ranked:
    entry: ScoreEntry
    rank: int | None


def rank_scores(entries: list[ScoreEntry]) -> list[Ranked]:
    def key(e: ScoreEntry):
        if e.ranked:
            return (0, -e.score, -e.days_played, e.name.lower())
        return (1, 0.0, 0, e.name.lower())

    out: list[Ranked] = []
    place = 0
    previous: float | None = None
    for e in sorted(entries, key=key):
        if not e.ranked:
            out.append(Ranked(e, None))
            continue
        if previous is None or e.score != previous:
            place += 1
            previous = e.score
        out.append(Ranked(e, place))
    return out
