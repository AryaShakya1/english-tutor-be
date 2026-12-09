"""What a super admin sees: usage numbers, every team, and per-person game history. Read-only.

A super admin sees everything about play (including the word and guesses of any game, finished or not), plus emails.
Never passwords, password hashes, session tokens or invite codes: none of those are ever read here.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, distinct, exists, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Game, GameEvent, Player, Team, TeamMember, User
from app.domain.clock import next_daily_at, npt_day_number
from app.domain.rules import score_guess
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


# ---------------------------------------------------------------- every player, solo or in a team

PLAYERS_PAGE = 50


@dataclass(frozen=True)
class PlayerRow:
    user_id: uuid.UUID
    email: str
    name: str | None
    teams: list[str]  # empty: plays solo
    games_played: int
    last_played_at: datetime | None
    last_login_at: datetime | None


@dataclass(frozen=True)
class PlayersPage:
    players: list[PlayerRow]
    next_cursor: str | None


def _like(raw: str) -> str:
    return "%" + raw.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _read_cursor(cursor: str | None) -> tuple[datetime | None, uuid.UUID] | None:
    """The cursor is "<last played, ISO or ->|<user id>". Anything else is a bad request."""
    if cursor is None:
        return None
    stamp, _, raw_id = cursor.partition("|")
    try:
        return (None if stamp == "-" else datetime.fromisoformat(stamp)), uuid.UUID(raw_id)
    except ValueError:
        raise GameError("bad-request", "That page does not exist.") from None


def players_page(session: Session, query: str | None, solo: bool, cursor: str | None) -> PlayersPage:
    """Newest activity first; people who never played last. Keyset paging on (last played, user id)."""
    mine = (
        select(User.id.label("uid"), func.count(Game.id).label("n"), func.max(Game.created_at).label("last"))
        .select_from(User).outerjoin(Player, Player.user_id == User.id).outerjoin(Game, Game.player_id == Player.id)
        .group_by(User.id)
    )
    if query and query.strip():
        like = _like(query)
        mine = mine.where(or_(User.email.ilike(like, escape="\\"), User.name.ilike(like, escape="\\")))
    if solo:
        mine = mine.where(~exists().where(TeamMember.user_id == User.id))
    sub = mine.subquery()
    stmt = select(User, sub.c.n, sub.c.last).join(sub, sub.c.uid == User.id)
    after = _read_cursor(cursor)
    if after is not None:
        last, uid = after
        if last is None:
            stmt = stmt.where(sub.c.last.is_(None), User.id > uid)
        else:
            stmt = stmt.where(or_(sub.c.last < last, and_(sub.c.last == last, User.id > uid), sub.c.last.is_(None)))
    rows = session.execute(stmt.order_by(sub.c.last.desc().nulls_last(), User.id).limit(PLAYERS_PAGE + 1)).all()
    more = len(rows) > PLAYERS_PAGE
    rows = rows[:PLAYERS_PAGE]
    names: dict[uuid.UUID, list[str]] = {}
    if rows:
        for uid, team_name in session.execute(
            select(TeamMember.user_id, Team.name).join(Team, Team.id == TeamMember.team_id)
            .where(TeamMember.user_id.in_([u.id for u, _, _ in rows])).order_by(Team.name)
        ).all():
            names.setdefault(uid, []).append(team_name)
    players = [PlayerRow(u.id, u.email, u.name, names.get(u.id, []), n, last, u.last_login_at) for u, n, last in rows]
    tail = rows[-1] if more else None
    next_cursor = f"{tail[2].isoformat() if tail[2] else '-'}|{tail[0].id}" if tail else None
    return PlayersPage(players, next_cursor)


@dataclass(frozen=True)
class Step:
    kind: str  # "guess" or "hint"
    value: str
    marks: list[str] | None  # a guess's marks against the answer; None for a hint
    seconds_since_previous: int


@dataclass(frozen=True)
class PlayerGame:
    game: Game
    timed: bool  # false for games from before the activity log
    total_seconds: int | None
    steps: list[Step]


@dataclass(frozen=True)
class PlayerGames:
    user_id: uuid.UUID
    email: str
    name: str | None
    games: list[PlayerGame]


def _seconds(later: datetime, earlier: datetime) -> int:
    return max(0, round((later - earlier).total_seconds()))


def player_games(session: Session, user_id: uuid.UUID) -> PlayerGames:
    row = session.execute(select(User, Player).outerjoin(Player, Player.user_id == User.id).where(User.id == user_id)).first()
    if row is None:
        raise GameError("unknown-team", "That person does not exist.")
    user, player = row
    games = (
        list(session.scalars(select(Game).where(Game.player_id == player.id).order_by(Game.created_at.desc()).limit(HISTORY_LIMIT)).all())
        if player is not None  # listed people always have one, but never 404 on someone the list showed
        else []
    )
    events: dict[uuid.UUID, list[GameEvent]] = {}
    if games:
        for e in session.scalars(
            select(GameEvent).where(GameEvent.game_id.in_([g.id for g in games])).order_by(GameEvent.created_at, GameEvent.id)
        ).all():
            events.setdefault(e.game_id, []).append(e)
    out: list[PlayerGame] = []
    for g in games:
        mine = events.get(g.id, [])
        steps: list[Step] = []
        # The start is the database's clock and events use the request's; they are the same clock in production
        # (one host), and a step that would come out negative is shown as 0 s.
        before = g.created_at
        for e in mine:
            marks = list(score_guess(e.value, g.word)) if e.kind == "guess" else None
            steps.append(Step(e.kind, e.value, marks, _seconds(e.created_at, before)))
            before = e.created_at
        total = _seconds(g.finished_at, g.created_at) if mine and g.finished_at is not None else None
        # A game that began before the log existed has only some of its events: show it as untimed.
        complete = len(mine) >= len(g.guesses) + len(g.bought)
        out.append(PlayerGame(g, bool(mine) and complete, total if complete else None, steps if complete else []))
    return PlayerGames(user.id, user.email, user.name, out)
