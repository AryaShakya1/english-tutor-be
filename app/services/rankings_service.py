"""Rankings across teams and across players, for the Leaderboard page.

Both come from one pass over every finished daily word, crossword, "Where am I?" and Clue Hunt in the range (a fixed number of queries, however many
teams or players there are), with the same point rules as a team's own board (`app/domain/scoring.py`). A team's total only
counts a member's days from the day they joined, like the team boards. Only what the page needs leaves this module: a team's
name, size and totals, and a player's display name, photo, streak and totals. Never an email, a word or a guess.

The ranked lists are kept for 60 seconds per range (per process), because All Time reads all history (the page offers today, the week and the month; `alltime` stays accepted). The viewer's own
flags (`is_yours`, `is_you`) and the pinned row are applied on top of the kept list, so they are never stale.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Game, HuntRun, Player, Team, TeamMember, User, WhereRun
from app.domain.checkin import checkin_streak
from app.domain.clock import date_of, npt_day_number, range_bounds
from app.domain.scoring import crossword_points, hunt_points, word_points, world_points
from app.services.errors import GameError
from app.services.finished_days import finished_days
from app.services.leaderboard_service import display_name

RANGES = ("day", "week", "month", "alltime")
TOP = 20
CACHE_FOR = timedelta(seconds=60)


@dataclass(frozen=True)
class TeamRank:
    rank: int
    team_id: uuid.UUID
    name: str
    members: int
    crossword_points: int
    word_points: int
    world_points: int
    hunt_points: int
    points: int
    is_yours: bool = False


@dataclass(frozen=True)
class PlayerRank:
    rank: int
    user_id: uuid.UUID
    name: str
    picture: str | None
    streak: int
    crossword_points: int
    word_points: int
    world_points: int
    hunt_points: int
    points: int
    is_you: bool = False


@dataclass(frozen=True)
class TeamRankings:
    range: str
    from_date: date
    to_date: date
    teams: list[TeamRank]


@dataclass(frozen=True)
class PlayerRankings:
    range: str
    from_date: date
    to_date: date
    players: list[PlayerRank]


@dataclass
class _Built:
    at: datetime
    first: int
    teams: list[TeamRank]
    players: list[PlayerRank]


_CACHE: dict[tuple[str, int], _Built] = {}


def clear_cache() -> None:
    _CACHE.clear()


def _bounds(range_name: str, today: int) -> int:
    if range_name not in RANGES:
        raise GameError("bad-request", "Choose day, week, month or alltime.")
    first, _ = range_bounds({"day": "day", "week": "week", "month": "month", "alltime": "all"}[range_name], today)
    return 0 if first is None else first


def _build(session: Session, first: int, today: int, now: datetime) -> _Built:
    people = {
        pid: (uid, display_name(u), u.picture)
        for pid, uid, u in session.execute(select(Player.id, User.id, User).join(User, User.id == Player.user_id)).all()
    }
    # Points per player and day, and the time of each player's last finished game.
    per_day: dict[uuid.UUID, dict[int, list[int]]] = {}
    last: dict[uuid.UUID, datetime] = {}
    games = select(Game.player_id, Game.day, Game.won, Game.guesses, Game.bought, Game.finished_at).where(
        Game.mode == "daily", Game.status.in_(("won", "lost")), Game.day >= first, Game.day <= today
    )
    for pid, day, won, guesses, bought, finished_at in session.execute(games):
        per_day.setdefault(pid, {}).setdefault(day, [0, 0, 0, 0])[0] += word_points(bool(won), len(guesses), len(bought))
        if finished_at is not None and (pid not in last or finished_at > last[pid]):
            last[pid] = finished_at
    runs = select(CrosswordRun.player_id, CrosswordRun.day, CrosswordRun.status, CrosswordRun.hints_used, CrosswordRun.solved_at).where(
        CrosswordRun.status.in_(("solved", "revealed")), CrosswordRun.day >= first, CrosswordRun.day <= today
    )
    for pid, day, status, hints, solved_at in session.execute(runs):
        per_day.setdefault(pid, {}).setdefault(day, [0, 0, 0, 0])[1] += crossword_points(status, hints)
        if solved_at is not None and (pid not in last or solved_at > last[pid]):
            last[pid] = solved_at
    where = select(WhereRun.player_id, WhereRun.day, WhereRun.score, WhereRun.finished_at).where(
        WhereRun.finished_at.is_not(None), WhereRun.day >= first, WhereRun.day <= today
    )
    for pid, day, score, finished_at in session.execute(where):
        per_day.setdefault(pid, {}).setdefault(day, [0, 0, 0, 0])[2] += world_points(score)
        if pid not in last or finished_at > last[pid]:
            last[pid] = finished_at
    hunts = select(HuntRun.player_id, HuntRun.day, HuntRun.score, HuntRun.finished_at).where(
        HuntRun.finished_at.is_not(None), HuntRun.day >= first, HuntRun.day <= today
    )
    for pid, day, score, finished_at in session.execute(hunts):
        per_day.setdefault(pid, {}).setdefault(day, [0, 0, 0, 0])[3] += hunt_points(score)
        if pid not in last or finished_at > last[pid]:
            last[pid] = finished_at

    # Players: everyone who finished something in the range.
    active = [pid for pid in per_day if pid in people and sum(sum(v) for v in per_day[pid].values()) > 0]  # points in the range only (FR-12)
    days = finished_days(session, active, today) if active else {}
    def stamp(pid):  # no stamp: after everyone with one
        return last.get(pid) or datetime.max.replace(tzinfo=now.tzinfo)

    rows = []
    for pid in active:
        rows.append((pid, *(sum(v[game] for v in per_day[pid].values()) for game in range(4))))
    rows.sort(key=lambda r: (-sum(r[1:]), stamp(r[0]), people[r[0]][1].lower()))
    players = [
        PlayerRank(i + 1, people[pid][0], people[pid][1], people[pid][2], checkin_streak(days[pid], today), cp, wp, world, hunt, wp + cp + world + hunt)
        for i, (pid, wp, cp, world, hunt) in enumerate(rows)
    ]

    # Teams: members' points from their own join day on.
    names = dict(session.execute(select(Team.id, Team.name)).all())
    totals: dict[uuid.UUID, list[int]] = {tid: [0, 0, 0, 0, 0] for tid in names}  # members, word, crossword, world, hunt
    for tid, uid, joined_at, pid in session.execute(
        select(TeamMember.team_id, TeamMember.user_id, TeamMember.joined_at, Player.id).join(Player, Player.user_id == TeamMember.user_id)
    ):
        joined = npt_day_number(joined_at)
        t = totals[tid]
        t[0] += 1
        for day, (wp, cp, world, hunt) in per_day.get(pid, {}).items():
            if day >= joined:
                t[1] += wp
                t[2] += cp
                t[3] += world
                t[4] += hunt
    ordered = sorted(totals.items(), key=lambda kv: (-sum(kv[1][1:]), -kv[1][0], names[kv[0]].lower()))
    teams = [TeamRank(i + 1, tid, names[tid], m, cp, wp, world, hunt, wp + cp + world + hunt) for i, (tid, (m, wp, cp, world, hunt)) in enumerate(ordered)]
    return _Built(now, first, teams, players)


def _built(session: Session, range_name: str, today: int, now: datetime) -> _Built:
    first = _bounds(range_name, today)
    key = (range_name, today)
    kept = _CACHE.get(key)
    if kept is None or now - kept.at >= CACHE_FOR or now < kept.at:
        for old in [k for k in _CACHE if k[1] != today]:
            del _CACHE[old]  # other days are never asked for again
        kept = _CACHE[key] = _build(session, first, today, now)
    return kept


def _dates(range_name: str, today: int, first: int) -> tuple[date, date]:
    last = range_bounds({"day": "day", "week": "week", "month": "month", "alltime": "all"}[range_name], today)[1]
    return date_of(first), date_of(today if range_name == "alltime" else last)


def team_rankings(session: Session, user: User, range_name: str, today: int, now: datetime) -> TeamRankings:
    built = _built(session, range_name, today, now)
    mine = set(session.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id)))
    shown = [t for t in built.teams if t.rank <= TOP or t.team_id in mine]
    out = [TeamRank(**{**t.__dict__, "is_yours": t.team_id in mine}) for t in shown]
    frm, to = _dates(range_name, today, built.first)
    return TeamRankings(range_name, frm, to, out)


def player_rankings(session: Session, user: User, range_name: str, today: int, now: datetime) -> PlayerRankings:
    built = _built(session, range_name, today, now)
    shown = [p for p in built.players if p.rank <= TOP or p.user_id == user.id]
    out = [PlayerRank(**{**p.__dict__, "is_you": p.user_id == user.id}) for p in shown]
    frm, to = _dates(range_name, today, built.first)
    return PlayerRankings(range_name, frm, to, out)
