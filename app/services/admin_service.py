"""What a super admin sees: usage numbers, every team, and per-person game history. Read-only.

A super admin sees everything about play (including the word and guesses of any game, finished or not), plus emails.
Never passwords, password hashes, session tokens or invite codes: none of those are ever read here.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.db.models import Game, Player, Team, TeamMember, User
from app.domain.clock import next_daily_at, npt_day_number
from app.services.errors import GameError

FINISHED = ("won", "lost")
HISTORY_LIMIT = 100


@dataclass(frozen=True)
class Overview:
    total_users: int
    logged_in_today: int
    logged_in_7_days: int
    total_teams: int
    played_today: int


def overview(session: Session, now: datetime, today: int) -> Overview:
    day_start = next_daily_at(today - 1)  # the Nepal midnight that began today
    count = lambda *where: session.scalar(select(func.count()).select_from(User).where(*where)) or 0  # noqa: E731
    return Overview(
        total_users=count(),
        logged_in_today=count(User.last_login_at >= day_start),
        logged_in_7_days=count(User.last_login_at >= now - timedelta(days=7)),
        total_teams=session.scalar(select(func.count()).select_from(Team)) or 0,
        played_today=session.scalar(
            select(func.count(distinct(Game.player_id))).where(Game.mode == "daily", Game.day == today, Game.status.in_(FINISHED))
        ) or 0,
    )


@dataclass(frozen=True)
class TeamRow:
    id: uuid.UUID
    name: str
    member_count: int
    created_at: datetime
    played_today: int
    last_activity: datetime | None


def list_teams(session: Session, today: int, query: str | None) -> list[TeamRow]:
    stmt = select(Team).order_by(Team.created_at.desc(), Team.name)
    if query and query.strip():
        like = "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(Team.name.ilike(like, escape="\\"))
    teams = session.scalars(stmt).all()
    if not teams:
        return []
    ids = [t.id for t in teams]
    members = dict(session.execute(select(TeamMember.team_id, func.count()).where(TeamMember.team_id.in_(ids)).group_by(TeamMember.team_id)).all())
    played = dict(
        session.execute(
            select(TeamMember.team_id, func.count(distinct(Game.player_id)))
            .join(Player, Player.user_id == TeamMember.user_id).join(Game, Game.player_id == Player.id)
            .where(TeamMember.team_id.in_(ids), Game.mode == "daily", Game.day == today, Game.status.in_(FINISHED))
            .group_by(TeamMember.team_id)
        ).all()
    )
    last = dict(
        session.execute(
            select(TeamMember.team_id, func.max(Game.finished_at))
            .join(Player, Player.user_id == TeamMember.user_id).join(Game, Game.player_id == Player.id)
            .where(TeamMember.team_id.in_(ids), Game.mode == "daily", Game.status.in_(FINISHED))
            .group_by(TeamMember.team_id)
        ).all()
    )
    return [TeamRow(t.id, t.name, members.get(t.id, 0), t.created_at, played.get(t.id, 0), last.get(t.id)) for t in teams]


@dataclass(frozen=True)
class MemberRow:
    user_id: uuid.UUID
    email: str
    name: str | None
    role: str
    joined_at: datetime
    played_today: bool
    last_login_at: datetime | None


@dataclass(frozen=True)
class TeamDetail:
    id: uuid.UUID
    name: str
    created_at: datetime
    member_count: int
    played_today: int
    average_guesses: float | None
    solve_rate: float | None
    last_activity: datetime | None
    members: list[MemberRow]


def _team(session: Session, raw_id: str) -> Team:
    try:
        team = session.get(Team, uuid.UUID(raw_id))
    except ValueError:
        team = None
    if team is None:
        raise GameError("unknown-team", "That team does not exist.")
    return team


def team_detail(session: Session, raw_id: str, today: int) -> TeamDetail:
    team = _team(session, raw_id)
    rows = session.execute(
        select(TeamMember, User, Player).join(User, User.id == TeamMember.user_id).join(Player, Player.user_id == User.id)
        .where(TeamMember.team_id == team.id).order_by(TeamMember.joined_at, TeamMember.id)
    ).all()
    games = session.scalars(
        select(Game).where(Game.player_id.in_([p.id for _, _, p in rows]), Game.mode == "daily", Game.status.in_(FINISHED))
    ).all()
    by_player: dict[uuid.UUID, list[Game]] = {}
    for g in games:
        by_player.setdefault(g.player_id, []).append(g)
    members: list[MemberRow] = []
    counted: list[Game] = []
    for m, u, p in rows:
        since = npt_day_number(m.joined_at)
        mine = [g for g in by_player.get(p.id, []) if g.day is not None and g.day >= since]
        counted += mine
        members.append(MemberRow(u.id, u.email, u.name, m.role, m.joined_at, any(g.day == today for g in mine), u.last_login_at))
    solved = [g for g in counted if g.won]
    stamps = [g.finished_at for g in counted if g.finished_at is not None]
    return TeamDetail(
        id=team.id, name=team.name, created_at=team.created_at, member_count=len(members),
        played_today=sum(1 for m in members if m.played_today),
        average_guesses=round(sum(len(g.guesses) for g in solved) / len(solved), 2) if solved else None,
        solve_rate=round(len(solved) / len(counted), 3) if counted else None,
        last_activity=max(stamps) if stamps else None, members=members,
    )


@dataclass(frozen=True)
class History:
    user_id: uuid.UUID
    email: str
    games: list[Game]


def member_history(session: Session, raw_team_id: str, user_id: uuid.UUID) -> History:
    team = _team(session, raw_team_id)
    row = session.execute(
        select(User, Player).join(Player, Player.user_id == User.id)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team.id, User.id == user_id)
    ).first()
    if row is None:
        raise GameError("unknown-team", "That person is not in this team.")
    user, player = row
    games = session.scalars(
        select(Game).where(Game.player_id == player.id).order_by(Game.created_at.desc()).limit(HISTORY_LIMIT)
    ).all()
    return History(user.id, user.email, list(games))
