"""A team's daily and weekly boards, read from members' daily games and crosswords and ranked by `app/domain/leaderboard.py`.

Every member gets points from the four daily games: word, crossword, "Where am I?" and the Clue Hunt (`app/domain/scoring.py`). What a teammate learns about someone else is only
statuses, counts and points: played / playing / not played, and for a FINISHED game whether it was solved, how many
guesses (or free reveals) it took and when it ended. Never the word, a guess, a crossword letter or answer, and
nothing from a game still in progress beyond the fact that it is.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Game, HuntRun, Player, Team, TeamMember, User, WhereRun
from app.domain.clock import date_of, npt_day_number, range_bounds
from app.domain.crossword_streak import streak
from app.domain.leaderboard import ScoreEntry, rank_scores
from app.domain.rules import MAX_GUESSES, score_guess
from app.domain.scoring import crossword_points, hunt_points, word_points, world_points
from app.domain.checkin import checkin_streak
from app.services.errors import GameError
from app.services.finished_days import finished_days

RANGES = ("daily", "weekly", "yesterday", "month", "alltime")
PERIODS = ("weekly", "month", "alltime")  # the ranges built from a span of days, ranked by total points


def display_name(user: User) -> str:
    """What teammates see: the name, or a neutral "Player 1a2b" for someone who gave none. Never any part of the email."""
    return (user.name or "").strip() or f"Player {str(user.id)[:4]}"


@dataclass(frozen=True)
class CrosswordEntry:
    """One member's crossword: statuses and counts only, never a letter or an answer."""

    streak: int  # the person's own days solved in a row, whatever team they joined when
    status: str | None = None  # daily: solved | revealed | playing | not-played
    free_reveals_used: int | None = None  # daily, finished runs only
    days_solved: int | None = None  # weekly
    days_played: int | None = None
    day_results: list[str | None] | None = None  # weekly: "solved" / "revealed" / None for each of the 7 days, Monday first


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
    crossword: CrosswordEntry | None = None  # null for the yesterday range
    points: int | None = None  # word + crossword + world + hunt points: today (daily) or the week's total (weekly)
    word_points: int | None = None
    crossword_points: int | None = None
    world_points: int | None = None  # the finished "Where am I?" days
    hunt_points: int | None = None  # the solved Clue Hunts
    hints: int | None = None  # daily: letters the member bought in a finished word (a count, never which)
    days_active: int | None = None  # weekly: days with at least one finished game
    average_points: float | None = None  # weekly: points divided by days_active, one decimal (informational; ranking uses total points)
    checkin_streak: int | None = None  # weekly, month, alltime: consecutive days with a finished daily word or crossword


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
    points: int = 0  # the whole team's points in the range
    finished_both: int = 0  # members with a finished word and a finished crossword (daily: today; weekly: this week)
    finished_one: int = 0
    finished_none: int = 0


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


def _crossword_runs(session: Session, members: list[tuple[TeamMember, User, Player]], today: int) -> dict[uuid.UUID, dict[int, CrosswordRun]]:
    """Every member's crossword runs up to `today`, by player and day: one query for the whole team."""
    runs: dict[uuid.UUID, dict[int, CrosswordRun]] = {p.id: {} for _, _, p in members}
    # Only the columns the board needs: the letters of a grid never enter this service.
    columns = select(CrosswordRun.player_id, CrosswordRun.day, CrosswordRun.status, CrosswordRun.hints_used)
    for run in session.execute(columns.where(CrosswordRun.player_id.in_(list(runs)), CrosswordRun.day <= today)):
        runs[run.player_id][run.day] = run  # type: ignore[assignment]  (a row with .status and .hints_used, like the model)
    return runs


def _world_points(session: Session, members: list[tuple[TeamMember, User, Player]], first: int, today: int) -> dict[uuid.UUID, dict[int, int]]:
    """Every member's points for each finished "Where am I?" day from `first` to `today`: one query for the whole team."""
    points: dict[uuid.UUID, dict[int, int]] = {p.id: {} for _, _, p in members}
    for player_id, day, score in session.execute(
        select(WhereRun.player_id, WhereRun.day, WhereRun.score)
        .where(WhereRun.player_id.in_(list(points)), WhereRun.finished_at.is_not(None), WhereRun.day >= first, WhereRun.day <= today)
    ):
        points[player_id][day] = world_points(score)
    return points


def _hunt_points(session: Session, members: list[tuple[TeamMember, User, Player]], first: int, today: int) -> dict[uuid.UUID, dict[int, int]]:
    """The same for each solved Clue Hunt."""
    points: dict[uuid.UUID, dict[int, int]] = {p.id: {} for _, _, p in members}
    for player_id, day, score in session.execute(
        select(HuntRun.player_id, HuntRun.day, HuntRun.score)
        .where(HuntRun.player_id.in_(list(points)), HuntRun.finished_at.is_not(None), HuntRun.day >= first, HuntRun.day <= today)
    ):
        points[player_id][day] = hunt_points(score)
    return points


def _solved_days(runs: dict[int, CrosswordRun]) -> set[int]:
    return {d for d, r in runs.items() if r.status == "solved"}


def board(session: Session, team: Team, viewer: User, range_name: str, today: int) -> Board:
    if range_name not in RANGES:
        raise GameError("bad-request", "Choose daily, weekly, month, alltime or yesterday.")
    members = _members(session, team)
    if range_name in ("daily", "yesterday"):
        day = today if range_name == "daily" else today - 1
        # Yesterday's board is for the congratulations screen: no colour grids, they are not shown there.
        entries, summary = _daily(session, members, viewer, day, with_marks=range_name == "daily", show_crossword=range_name == "daily")
        first = last = day
    else:
        first, last = range_bounds({"weekly": "week", "month": "month", "alltime": "all"}[range_name], today)
        first = 0 if first is None else first
        entries, summary = _period(session, members, viewer, first, today, weekly=range_name == "weekly")
        if range_name == "alltime":
            last = today
    return Board(range_name, team.id, team.name, date_of(first), date_of(last), entries, summary)


def _crossword_today(runs: dict[int, CrosswordRun], today: int) -> CrosswordEntry:
    run = runs.get(today)
    status = "not-played" if run is None else "playing" if run.status == "in_progress" else run.status
    finished = status in ("solved", "revealed")
    return CrosswordEntry(
        streak=streak(_solved_days(runs), today), status=status, free_reveals_used=run.hints_used if run and finished else None
    )


def _word_finished(g: Game | None) -> bool:
    return g is not None and g.status in ("won", "lost")


def _crossword_finished(run: CrosswordRun | None) -> bool:
    return run is not None and run.status in ("solved", "revealed")


def _word_pts(g: Game | None) -> int:
    return word_points(bool(g.won), len(g.guesses), len(g.bought)) if _word_finished(g) and g is not None else 0


def _crossword_pts(run: CrosswordRun | None) -> int:
    return crossword_points(run.status, run.hints_used) if _crossword_finished(run) and run is not None else 0


def _daily(
    session: Session, members: list[tuple[TeamMember, User, Player]], viewer: User, today: int, with_marks: bool = True,
    show_crossword: bool = False,
) -> tuple[list[BoardEntry], Summary]:
    cw = _crossword_runs(session, members, today)
    world = _world_points(session, members, today, today)
    hunts = _hunt_points(session, members, today, today)
    games = {
        g.player_id: g
        for g in session.scalars(
            select(Game).where(Game.player_id.in_([p.id for _, _, p in members]), Game.mode == "daily", Game.day == today)
        )
    }
    viewer_player = next(p for _, u, p in members if u.id == viewer.id)
    streaks = (  # today's board only: the yesterday card does not show a streak
        {pid: checkin_streak(d, today) for pid, d in finished_days(session, [p.id for _, _, p in members], today).items()}
        if with_marks else {}
    )
    viewer_done = _word_finished(games.get(viewer_player.id))  # the grids of others are shown only after this
    by_user = {str(u.id): (u, games.get(p.id), cw[p.id].get(today), p.id) for _, u, p in members}
    scores: list[ScoreEntry] = []
    parts: dict[str, tuple[int, int, int, int]] = {}
    for _, user, player in members:
        g, run = games.get(player.id), cw[player.id].get(today)
        wp, cp = _word_pts(g), _crossword_pts(run)
        where, hunt = world[player.id].get(today), hunts[player.id].get(today)  # None: not finished
        parts[str(user.id)] = (wp, cp, where or 0, hunt or 0)
        active = _word_finished(g) or _crossword_finished(run) or where is not None or hunt is not None
        scores.append(ScoreEntry(str(user.id), display_name(user), sum(parts[str(user.id)]), active))
    info = {str(u.id): m for m, u, _ in members}
    out = []
    for r in rank_scores(scores):
        e = r.entry
        user, g, run, player_id = by_user[e.user_id]
        you = e.user_id == str(viewer.id)
        finished = _word_finished(g)
        status = "finished" if finished else "playing" if g is not None and g.status == "in_progress" else "not-played"
        marks = [list(score_guess(w, g.word)) for w in g.guesses] if with_marks and finished and g and (you or viewer_done) else None
        wp, cp, world_pts, hunt_pts = parts[e.user_id]
        out.append(
            BoardEntry(
                user_id=uuid.UUID(e.user_id), name=e.name, is_you=you,
                is_creator=info[e.user_id].role == "creator", rank=r.rank, status=status,
                won=g.won if finished and g else None, guesses=len(g.guesses) if finished and g else None,
                finished_at=g.finished_at if finished and g else None, picture=user.picture, marks=marks,
                crossword=_crossword_today(cw[player_id], today) if show_crossword else None,
                points=wp + cp + world_pts + hunt_pts, word_points=wp, crossword_points=cp, world_points=world_pts,
                hunt_points=hunt_pts,
                hints=len(g.bought) if finished and g else None,
                checkin_streak=streaks.get(player_id),
            )
        )
    finished_games = [g for _, g, _, _ in by_user.values() if _word_finished(g)]
    won = [g for g in finished_games if g and g.won]
    distribution = [0] * (MAX_GUESSES + 1)
    for g in finished_games:
        distribution[len(g.guesses) - 1 if g.won else MAX_GUESSES] += 1  # type: ignore[union-attr]
    both = sum(1 for _, g, run, _ in by_user.values() if _word_finished(g) and _crossword_finished(run))
    either = sum(1 for _, g, run, _ in by_user.values() if _word_finished(g) or _crossword_finished(run))
    summary = Summary(
        members=len(members), played=len(finished_games), solved=len(won),
        average_guesses=round(sum(len(g.guesses) for g in won) / len(won), 2) if won else None, distribution=distribution,
        points=sum(sum(p) for p in parts.values()), finished_both=both, finished_one=either - both,
        finished_none=len(members) - either,
    )
    return out, summary


def _period(
    session: Session, members: list[tuple[TeamMember, User, Player]], viewer: User, first: int, today: int, *, weekly: bool
) -> tuple[list[BoardEntry], Summary]:
    """The week, the month or all time, from `first` (the Monday, the 1st, or day 0) to today. Only the week carries the
    seven day-by-day arrays; every period carries each member's check-in streak."""
    monday = first
    games = session.scalars(
        select(Game).where(
            Game.player_id.in_([p.id for _, _, p in members]), Game.mode == "daily",
            Game.day >= first, Game.day <= today, Game.status.in_(("won", "lost")),
        )
    ).all()
    per_player: dict[uuid.UUID, dict[int, Game]] = {}
    for g in games:
        per_player.setdefault(g.player_id, {})[g.day] = g  # type: ignore[index]
    cw = _crossword_runs(session, members, today)
    world = _world_points(session, members, first, today)
    hunts = _hunt_points(session, members, first, today)
    pictures = {str(u.id): u.picture for _, u, _ in members}
    day_solved, day_played = [0] * 7, [0] * 7
    checkin_days = finished_days(session, [p.id for _, _, p in members], today)
    results: dict[str, list[str | None]] = {}
    cw_results: dict[str, CrosswordEntry] = {}
    stats: dict[str, dict] = {}
    scores: list[ScoreEntry] = []
    team_points = both = either = 0
    for member, user, player in members:
        joined_day = npt_day_number(member.joined_at)  # games before the person joined do not count
        mine = {d: g for d, g in per_player.get(player.id, {}).items() if d >= joined_day}
        runs = cw[player.id]
        week: list[str | None] = [None] * 7
        cw_week: list[str | None] = [None] * 7
        cw_solved = cw_played = 0
        wp_total = cp_total = world_total = hunt_total = active = 0
        for d in range(max(first, joined_day), today + 1):
            g, run, where, hunt = mine.get(d), runs.get(d), world[player.id].get(d), hunts[player.id].get(d)
            if g is not None and weekly:
                week[d - monday] = "won" if g.won else "lost"
                day_played[d - monday] += 1
                day_solved[d - monday] += 1 if g.won else 0
            if _crossword_finished(run):
                if weekly:
                    cw_week[d - monday] = run.status  # type: ignore[union-attr]
                cw_played += 1
                cw_solved += 1 if run.status == "solved" else 0  # type: ignore[union-attr]
            wp_total += _word_pts(g)
            cp_total += _crossword_pts(run)
            world_total += where or 0
            hunt_total += hunt or 0
            active += 1 if g is not None or _crossword_finished(run) or where is not None or hunt is not None else 0
        id_ = str(user.id)
        results[id_] = week
        cw_results[id_] = CrosswordEntry(
            streak=streak({d for d, r in runs.items() if r.status == "solved"}, today), days_solved=cw_solved,
            days_played=cw_played, day_results=cw_week if weekly else None,
        )
        solved = [g for g in mine.values() if g.won]
        stamps = [g.finished_at for g in solved if g.finished_at is not None]
        total = wp_total + cp_total + world_total + hunt_total
        average = round(total / active, 1) if active else 0.0
        stats[id_] = {
            "wp": wp_total, "cp": cp_total, "world": world_total, "hunt": hunt_total, "total": total, "active": active, "average": average if active else None,
            "solved": len(solved), "played": len(mine), "guesses": sum(len(g.guesses) for g in solved),
            "last": max(stamps) if stamps else None, "checkin": checkin_streak(checkin_days[player.id], today),
        }
        team_points += total
        has_word, has_cw = bool(mine), cw_played > 0
        both += 1 if has_word and has_cw else 0
        either += 1 if has_word or has_cw else 0
        scores.append(ScoreEntry(id_, display_name(user), total, active > 0, active))
    info = {str(u.id): m for m, u, _ in members}
    out = []
    for r in rank_scores(scores):
        e = r.entry
        st = stats[e.user_id]
        out.append(
            BoardEntry(
                user_id=uuid.UUID(e.user_id), name=e.name, is_you=e.user_id == str(viewer.id),
                is_creator=info[e.user_id].role == "creator", rank=r.rank, days_solved=st["solved"],
                days_played=st["played"], total_guesses=st["guesses"], last_solved_at=st["last"],
                picture=pictures[e.user_id], day_results=results[e.user_id] if weekly else None, crossword=cw_results[e.user_id],
                points=st["total"], word_points=st["wp"], crossword_points=st["cp"], world_points=st["world"], hunt_points=st["hunt"], days_active=st["active"],
                average_points=st["average"], checkin_streak=st["checkin"],
            )
        )
    days = [DayStat(date_of(monday + i), day_solved[i], day_played[i]) for i in range(7)] if weekly else None
    summary = Summary(
        members=len(members), played=sum(1 for s in stats.values() if s["played"]), solved=sum(1 for s in stats.values() if s["solved"]),
        days=days, points=team_points, finished_both=both, finished_one=either - both, finished_none=len(members) - either,
    )
    return out, summary
