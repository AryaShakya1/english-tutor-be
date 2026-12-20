"""A team's streak boards: the word streak and the crossword streak, each ranked on its own.

What a teammate learns is a streak length and a best, never a word, a guess or a crossword letter.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Player, Team, User
from app.domain.crossword_streak import best_streak, streak
from app.domain.leaderboard import ScoreEntry, rank_scores
from app.domain.progression import Stats, live_streak
from app.services.leaderboard_service import _members, display_name


@dataclass(frozen=True)
class StreakEntry:
    user_id: uuid.UUID
    name: str
    picture: str | None
    is_you: bool
    rank: int | None
    streak: int
    best: int


@dataclass(frozen=True)
class StreakBoards:
    team_id: uuid.UUID
    word: list[StreakEntry]
    crossword: list[StreakEntry]


def solved_days(session: Session, player_ids: list[uuid.UUID], today: int) -> dict[uuid.UUID, set[int]]:
    """The days each player solved the crossword, up to `today`: one query."""
    days: dict[uuid.UUID, set[int]] = {pid: set() for pid in player_ids}
    rows = session.execute(
        select(CrosswordRun.player_id, CrosswordRun.day).where(
            CrosswordRun.player_id.in_(player_ids), CrosswordRun.status == "solved", CrosswordRun.day <= today
        )
    )
    for player_id, day in rows:
        days[player_id].add(day)
    return days


def crossword_streak_of(session: Session, player: Player, today: int) -> int:
    return streak(solved_days(session, [player.id], today)[player.id], today)


def _ranked(rows: list[tuple[User, str, int, int]], viewer: User) -> list[StreakEntry]:
    """rows: (user, name, streak, best). Equal streaks share a rank; inside a tie the longer best goes first."""
    by_id = {str(u.id): (u, current, best) for u, _, current, best in rows}
    scores = [ScoreEntry(str(u.id), name, float(current), current > 0, best) for u, name, current, best in rows]
    out = []
    for r in rank_scores(scores):
        user, current, best = by_id[r.entry.user_id]
        out.append(StreakEntry(user.id, r.entry.name, user.picture, user.id == viewer.id, r.rank, current, best))
    return out


def boards(session: Session, team: Team, viewer: User, today: int) -> StreakBoards:
    members = _members(session, team)
    days = solved_days(session, [p.id for _, _, p in members], today)
    word, crossword = [], []
    for _, user, player in members:
        stats = Stats(streak=player.streak, best=player.best, last_played_day=player.last_played_day)
        word.append((user, display_name(user), live_streak(stats, today), player.best))
        mine = days[player.id]
        crossword.append((user, display_name(user), streak(mine, today), best_streak(mine)))
    return StreakBoards(team.id, _ranked(word, viewer), _ranked(crossword, viewer))
