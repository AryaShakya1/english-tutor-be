"""A team's daily and weekly boards, read from members' daily games and ranked by `app/domain/leaderboard.py`.

What a teammate learns about someone else is only: played / playing / not played, and for a FINISHED game whether it
was solved, how many guesses it took and when it ended. Never the word, never a guess, never anything from a game
still in progress beyond the fact that it is.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Game, Player, Team, TeamMember, User
from app.domain.clock import date_of, npt_day_number, range_bounds
from app.domain.leaderboard import DailyEntry, WeeklyEntry, rank_daily, rank_weekly
from app.domain.rules import MAX_GUESSES, score_guess
from app.services.errors import GameError

RANGES = ("daily", "weekly", "yesterday")


def display_name(user: User) -> str:
    """What teammates see: the name, or a neutral "Player 1a2b" for someone who gave none. Never any part of the email."""
    return (user.name or "").strip() or f"Player {str(user.id)[:4]}"


@dataclass(frozen=True)
class BoardEntry:
    user_id: uuid.UUID
    name: str
    is_you: bool
    is_creator: bool
    rank: int | None
    status: str | None = None  # daily: finished | playing | not-played
    won: bool | None = None
    guesses: int | None = None
    finished_at: datetime | None = None
    days_solved: int | None = None  # weekly
    days_played: int | None = None
    total_guesses: int | None = None
    last_solved_at: datetime | None = None
    picture: str | None = None
    # The colours of each guess row (hit/near/miss), never the letters. Sent for a finished game, and only to someone
    # who has finished today's word themselves (or to the player): the pattern could otherwise hint at the answer.
    marks: list[list[str]] | None = None
    day_results: list[str | None] | None = None  # weekly: "won" / "lost" / None for each of the 7 days, Monday first


@dataclass(frozen=True)
class DayStat:
    date: date
    solved: int
    played: int


@dataclass(frozen=True)
class Summary:
    members: int
    played: int  # finished today (daily) / finished at least one this week (weekly)
    solved: int
    average_guesses: float | None = None
    distribution: list[int] | None = None  # daily: solved in 1..6 guesses, then "not solved"
    days: list[DayStat] | None = None  # weekly: one per day, Monday first


@dataclass(frozen=True)
class Board:
    range: str
    team_id: uuid.UUID
    team_name: str
    from_date: date
    to_date: date
    entries: list[BoardEntry]
    summary: Summary


def _members(session: Session, team: Team) -> list[tuple[TeamMember, User, Player]]:
    rows = session.execute(
        select(TeamMember, User, Player)
        .join(User, User.id == TeamMember.user_id)
        .join(Player, Player.user_id == User.id)
        .where(TeamMember.team_id == team.id)
    ).all()
    return [(m, u, p) for m, u, p in rows]


def board(session: Session, team: Team, viewer: User, range_name: str, today: int) -> Board:
    if range_name not in RANGES:
        raise GameError("bad-request", "Choose daily, weekly or yesterday.")
    members = _members(session, team)
    if range_name in ("daily", "yesterday"):
        day = today if range_name == "daily" else today - 1
        # Yesterday's board is for the congratulations screen: no colour grids, they are not shown there.
        entries, summary = _daily(session, members, viewer, day, with_marks=range_name == "daily")
        first = last = day
    else:
        first, last = range_bounds("week", today)
        entries, summary = _weekly(session, members, viewer, first, today)
    return Board(range_name, team.id, team.name, date_of(first), date_of(last), entries, summary)


def _daily(
    session: Session, members: list[tuple[TeamMember, User, Player]], viewer: User, today: int, with_marks: bool = True
) -> tuple[list[BoardEntry], Summary]:
    games = {
        g.player_id: g
        for g in session.scalars(
            select(Game).where(Game.player_id.in_([p.id for _, _, p in members]), Game.mode == "daily", Game.day == today)
        )
    }
    viewer_player = next(p for _, u, p in members if u.id == viewer.id)
    mine = games.get(viewer_player.id)
    viewer_done = mine is not None and mine.status in ("won", "lost")  # the grids of others are shown only after this
    by_user = {str(u.id): (u, games.get(p.id)) for _, u, p in members}
    domain: list[DailyEntry] = []
    for _, user, player in members:
        g = games.get(player.id)
        if g is None or g.status == "abandoned":
            domain.append(DailyEntry(str(user.id), display_name(user), "not-played"))
        elif g.status == "in_progress":
            domain.append(DailyEntry(str(user.id), display_name(user), "playing"))
        else:
            domain.append(DailyEntry(str(user.id), display_name(user), "finished", g.won, len(g.guesses), g.finished_at))
    info = {str(u.id): m for m, u, _ in members}
    out = []
    for r in rank_daily(domain):
        e: DailyEntry = r.entry  # type: ignore[assignment]
        finished = e.status == "finished"
        user, game = by_user[e.user_id]
        you = e.user_id == str(viewer.id)
        marks = [list(score_guess(w, game.word)) for w in game.guesses] if with_marks and finished and game and (you or viewer_done) else None
        out.append(
            BoardEntry(
                user_id=uuid.UUID(e.user_id), name=e.name, is_you=you,
                is_creator=info[e.user_id].role == "creator", rank=r.rank, status=e.status,
                won=e.won if finished else None, guesses=e.guesses if finished else None,
                finished_at=e.finished_at if finished else None, picture=user.picture, marks=marks,
            )
        )
    finished_games = [g for _, g in by_user.values() if g is not None and g.status in ("won", "lost")]
    won = [g for g in finished_games if g.won]
    distribution = [0] * (MAX_GUESSES + 1)
    for g in finished_games:
        distribution[len(g.guesses) - 1 if g.won else MAX_GUESSES] += 1
    summary = Summary(
        members=len(members), played=len(finished_games), solved=len(won),
        average_guesses=round(sum(len(g.guesses) for g in won) / len(won), 2) if won else None, distribution=distribution,
    )
    return out, summary


def _weekly(
    session: Session, members: list[tuple[TeamMember, User, Player]], viewer: User, monday: int, today: int
) -> tuple[list[BoardEntry], Summary]:
    games = session.scalars(
        select(Game).where(
            Game.player_id.in_([p.id for _, _, p in members]), Game.mode == "daily",
            Game.day >= monday, Game.day <= today, Game.status.in_(("won", "lost")),
        )
    ).all()
    per_player: dict[uuid.UUID, list[Game]] = {}
    for g in games:
        per_player.setdefault(g.player_id, []).append(g)
    domain: list[WeeklyEntry] = []
    results: dict[str, list[str | None]] = {}
    pictures = {str(u.id): u.picture for _, u, _ in members}
    day_solved, day_played = [0] * 7, [0] * 7
    for member, user, player in members:
        joined_day = npt_day_number(member.joined_at)  # games before the person joined do not count
        mine = [g for g in per_player.get(player.id, []) if g.day is not None and g.day >= joined_day]
        week: list[str | None] = [None] * 7
        for g in mine:
            week[g.day - monday] = "won" if g.won else "lost"  # type: ignore[operator]
            day_played[g.day - monday] += 1  # type: ignore[operator]
            day_solved[g.day - monday] += 1 if g.won else 0  # type: ignore[operator]
        results[str(user.id)] = week
        solved = [g for g in mine if g.won]
        stamps = [g.finished_at for g in solved if g.finished_at is not None]
        domain.append(
            WeeklyEntry(
                str(user.id), display_name(user), len(solved), len(mine), sum(len(g.guesses) for g in solved),
                max(stamps) if stamps else None,
            )
        )
    info = {str(u.id): m for m, u, _ in members}
    out = []
    for r in rank_weekly(domain):
        e: WeeklyEntry = r.entry  # type: ignore[assignment]
        out.append(
            BoardEntry(
                user_id=uuid.UUID(e.user_id), name=e.name, is_you=e.user_id == str(viewer.id),
                is_creator=info[e.user_id].role == "creator", rank=r.rank, days_solved=e.days_solved,
                days_played=e.days_played, total_guesses=e.guesses_on_solved, last_solved_at=e.last_solved_at,
                picture=pictures[e.user_id], day_results=results[e.user_id],
            )
        )
    days = [DayStat(date_of(monday + i), day_solved[i], day_played[i]) for i in range(7)]
    summary = Summary(
        members=len(members), played=sum(1 for e in domain if e.days_played), solved=sum(1 for e in domain if e.days_solved),
        days=days,
    )
    return out, summary
