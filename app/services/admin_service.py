"""What a super admin sees: usage numbers, every team, and per-person game history. Read-only.

A super admin sees everything about play (including the word and guesses of any game, finished or not), plus emails.
Never passwords, password hashes, session tokens or invite codes: none of those are ever read here.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, distinct, exists, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Game, GameEvent, HuntRun, Player, Team, TeamInvite, TeamMember, User, WhereRun
from app.domain.clock import next_daily_at, npt_day_number
from app.domain.crossword_streak import streak as crossword_streak
from app.domain.progression import Stats, live_streak
from app.domain.rules import score_guess
from app.domain.scoring import crossword_points, hunt_points, word_points, world_points
from app.services.errors import GameError

FINISHED = ("won", "lost")
HISTORY_LIMIT = 100


@dataclass(frozen=True)
class Overview:
    total_users: int
    logged_in_today: int
    logged_in_7_days: int
    total_teams: int
    played_today: int  # people who finished the word or solved the crossword today
    new_this_week: int
    avg_team_size: float | None
    played_word_today: int
    played_crossword_today: int


def _word_players_today(session: Session, today: int) -> set[uuid.UUID]:
    return set(session.scalars(select(Game.player_id).where(Game.mode == "daily", Game.day == today, Game.status.in_(FINISHED))))


def _crossword_players_today(session: Session, today: int) -> set[uuid.UUID]:
    return set(session.scalars(select(CrosswordRun.player_id).where(CrosswordRun.day == today, CrosswordRun.status == "solved")))


def overview(session: Session, now: datetime, today: int) -> Overview:
    day_start = next_daily_at(today - 1)  # the Nepal midnight that began today
    teams = session.scalar(select(func.count()).select_from(Team)) or 0
    memberships = session.scalar(select(func.count()).select_from(TeamMember)) or 0
    word, crossword = _word_players_today(session, today), _crossword_players_today(session, today)
    count = lambda *where: session.scalar(select(func.count()).select_from(User).where(*where)) or 0  # noqa: E731
    return Overview(
        total_users=count(),
        logged_in_today=count(User.last_login_at >= day_start),
        logged_in_7_days=count(User.last_login_at >= now - timedelta(days=7)),
        total_teams=teams,
        played_today=len(word | crossword),
        new_this_week=count(User.created_at >= now - timedelta(days=7)),
        avg_team_size=round(memberships / teams, 1) if teams else None,
        played_word_today=len(word),
        played_crossword_today=len(crossword),
    )


@dataclass(frozen=True)
class TeamRow:
    id: uuid.UUID
    name: str
    member_count: int
    created_at: datetime
    played_today: int
    last_activity: datetime | None
    captain: str | None  # the creator's name, else their email
    streak: int  # the longest live word streak among the members


def _live_streaks(session: Session, today: int, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Each user's live word streak (0 once a day has been missed)."""
    out: dict[uuid.UUID, int] = {}
    if not user_ids:
        return out
    for uid, p in session.execute(select(Player.user_id, Player).where(Player.user_id.in_(user_ids))).all():
        out[uid] = live_streak(Stats(streak=p.streak, best=p.best, last_played_day=p.last_played_day), today)
    return out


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
    creators = {u.id: u.name or u.email for u in session.scalars(select(User).where(User.id.in_({t.created_by for t in teams})))}
    pairs = session.execute(select(TeamMember.team_id, TeamMember.user_id).where(TeamMember.team_id.in_(ids))).all()
    live = _live_streaks(session, today, list({uid for _, uid in pairs}))
    best: dict[uuid.UUID, int] = {}
    for tid, uid in pairs:
        best[tid] = max(best.get(tid, 0), live.get(uid, 0))
    return [
        TeamRow(t.id, t.name, members.get(t.id, 0), t.created_at, played.get(t.id, 0), last.get(t.id), creators.get(t.created_by), best.get(t.id, 0))
        for t in teams
    ]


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
    invited_by: str | None = None  # who made the invite they joined a team with
    streak: int = 0
    points: int = 0
    today_word: str = "not_started"  # not_started | in_progress | solved | not_solved
    today_crossword: str = "not_started"  # not_started | in_progress | solved | revealed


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


def players_page(session: Session, query: str | None, solo: bool, cursor: str | None, today: int = 0) -> PlayersPage:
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
    uids = [u.id for u, _, _ in rows]
    extra = _player_extras(session, uids, today)
    players = [PlayerRow(u.id, u.email, u.name, names.get(u.id, []), n, last, u.last_login_at, **extra[u.id]) for u, n, last in rows]
    tail = rows[-1] if more else None
    next_cursor = f"{tail[2].isoformat() if tail[2] else '-'}|{tail[0].id}" if tail else None
    return PlayersPage(players, next_cursor)


def _player_extras(session: Session, user_ids: list[uuid.UUID], today: int) -> dict[uuid.UUID, dict]:
    """Streak, points, today's two games and who invited each person, for one page of players."""
    out: dict[uuid.UUID, dict] = {uid: {} for uid in user_ids}
    if not user_ids:
        return out
    players = {p.user_id: p for p in session.scalars(select(Player).where(Player.user_id.in_(user_ids)))}
    pids = {p.id: uid for uid, p in players.items()}
    word = {
        pids[pid]: ("in_progress" if status == "in_progress" else "solved" if won else "not_solved")
        for pid, status, won in session.execute(
            select(Game.player_id, Game.status, Game.won).where(Game.player_id.in_(list(pids)), Game.mode == "daily", Game.day == today)
        )
    }
    cross = {
        pids[pid]: status
        for pid, status in session.execute(
            select(CrosswordRun.player_id, CrosswordRun.status).where(CrosswordRun.player_id.in_(list(pids)), CrosswordRun.day == today)
        )
    }
    inviters = {
        used_by: (name or email)
        for used_by, name, email in session.execute(
            select(TeamInvite.used_by, User.name, User.email).join(User, User.id == TeamInvite.created_by)
            .where(TeamInvite.used_by.in_(user_ids)).order_by(TeamInvite.used_at)
        )
    }
    points: dict[uuid.UUID, int] = {uid: 0 for uid in user_ids}  # everything they have earned: finished daily words, crosswords, "Where am I?" days and Clue Hunts
    for pid, won, guesses, bought in session.execute(
        select(Game.player_id, Game.won, Game.guesses, Game.bought).where(Game.player_id.in_(list(pids)), Game.mode == "daily", Game.status.in_(FINISHED))
    ):
        points[pids[pid]] += word_points(bool(won), len(guesses), len(bought))
    for pid, status, hints in session.execute(
        select(CrosswordRun.player_id, CrosswordRun.status, CrosswordRun.hints_used)
        .where(CrosswordRun.player_id.in_(list(pids)), CrosswordRun.status.in_(("solved", "revealed")))
    ):
        points[pids[pid]] += crossword_points(status, hints)
    for pid, score in session.execute(
        select(WhereRun.player_id, WhereRun.score).where(WhereRun.player_id.in_(list(pids)), WhereRun.finished_at.is_not(None))
    ):
        points[pids[pid]] += world_points(score)
    for pid, score in session.execute(
        select(HuntRun.player_id, HuntRun.score).where(HuntRun.player_id.in_(list(pids)), HuntRun.finished_at.is_not(None))
    ):
        points[pids[pid]] += hunt_points(score)
    for uid in user_ids:
        p = players.get(uid)
        stats = Stats(streak=p.streak, best=p.best, last_played_day=p.last_played_day) if p else None
        out[uid] = {
            "invited_by": inviters.get(uid), "streak": live_streak(stats, today) if stats else 0, "points": points[uid],
            "today_word": word.get(uid, "not_started"), "today_crossword": cross.get(uid, "not_started"),
        }
    return out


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



# ---------------------------------------------------------------- today's play and the recent feed

FEED_LIMIT = 25


@dataclass(frozen=True)
class ModeSummary:
    finished: int  # people who finished today
    active: int  # people who started today
    average: float | None  # word: guesses of solved games; crossword: seconds to solve
    win_rate: float | None  # word only, 0..1
    hints: int  # crossword only


@dataclass(frozen=True)
class FeedItem:
    user_id: uuid.UUID
    player: str
    mode: str  # word | crossword
    status: str  # solved | not_solved | in_progress | revealed
    guesses: int | None
    seconds: int | None
    hints: int | None
    at: datetime


@dataclass(frozen=True)
class Activity:
    word: ModeSummary
    crossword: ModeSummary
    recent: list[FeedItem]


def activity(session: Session, today: int) -> Activity:
    who = {p.id: (u.id, u.name or u.email) for p, u in session.execute(select(Player, User).join(User, User.id == Player.user_id))}
    games = session.scalars(select(Game).where(Game.mode == "daily", Game.day == today)).all()
    runs = session.scalars(select(CrosswordRun).where(CrosswordRun.day == today)).all()
    done = [g for g in games if g.status in FINISHED]
    won = [g for g in done if g.won]
    solved = [r for r in runs if r.status == "solved" and r.solved_at is not None]
    secs = [max(0, round((r.solved_at - r.created_at).total_seconds())) for r in solved]
    word = ModeSummary(
        len(done), len(games), round(sum(len(g.guesses) for g in won) / len(won), 1) if won else None,
        round(len(won) / len(done), 3) if done else None, 0,
    )
    cross = ModeSummary(len(solved), len(runs), round(sum(secs) / len(secs)) if secs else None, None, sum(r.hints_used for r in runs))
    items: list[FeedItem] = []
    for g in games:
        uid, name = who.get(g.player_id, (None, None))
        if uid is None:
            continue
        status = "in_progress" if g.status == "in_progress" else "solved" if g.won else "not_solved"
        secs_g = _seconds(g.finished_at, g.created_at) if g.finished_at else None
        items.append(FeedItem(uid, name, "word", status, len(g.guesses), secs_g, None, g.finished_at or g.created_at))
    for r in runs:
        uid, name = who.get(r.player_id, (None, None))
        if uid is None:
            continue
        s_r = _seconds(r.solved_at, r.created_at) if r.solved_at else None
        items.append(FeedItem(uid, name, "crossword", r.status, None, s_r, r.hints_used, r.solved_at or r.created_at))
    items.sort(key=lambda i: i.at, reverse=True)
    return Activity(word, cross, items[:FEED_LIMIT])


# ---------------------------------------------------------------- who invited whom

INVITES_LIMIT = 100


@dataclass(frozen=True)
class InviteRow:
    id: uuid.UUID
    inviter: str
    invited: str | None  # who joined with it, else the address it was emailed to
    team: str
    kind: str  # code | email (never the code or link itself: only a hash is stored)
    status: str  # accepted | pending | expired | revoked
    created_at: datetime


def invites(session: Session, now: datetime) -> list[InviteRow]:
    used = User.__table__.alias("joined")
    rows = session.execute(
        select(TeamInvite, User, Team, used.c.name, used.c.email)
        .join(User, User.id == TeamInvite.created_by).join(Team, Team.id == TeamInvite.team_id)
        .outerjoin(used, used.c.id == TeamInvite.used_by)
        .order_by(TeamInvite.created_at.desc()).limit(INVITES_LIMIT)
    ).all()
    out: list[InviteRow] = []
    for inv, inviter, team, uname, uemail in rows:
        status = "accepted" if inv.used_at else "revoked" if inv.revoked_at else "expired" if inv.expires_at <= now else "pending"
        out.append(InviteRow(inv.id, inviter.name or inviter.email, (uname or uemail) if inv.used_at else inv.email, team.name, inv.kind, status, inv.created_at))
    return out
