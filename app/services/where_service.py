"""Today's "Where am I?" for a player: the clues so far, one guess at a time, the score and the streak.

A run is created with the first guess or clue, never by just opening the page, and keeps the day's countries. The country
being asked leaves this module only once it is answered or given up. Every change locks the run, and says which question
and clue it is about, so a double tap or a request sent again changes nothing.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Player, WhereRun
from app.domain import where as w
from app.domain.clock import next_daily_at
from app.domain.crossword_streak import best_streak, streak
from app.domain.world import BY_CODE
from app.services.errors import GameError


def _bad(message: str) -> GameError:
    return GameError("bad-request", message)


def _view(session: Session, player: Player, today: int, run: WhereRun | None) -> dict:
    codes = run.codes if run else w.countries_of(today)
    points = run.points if run else []
    shown = run.shown if run else 1
    at = len(points)
    open_ = at < len(codes)
    here = BY_CODE[codes[at]] if open_ else None
    misses = []
    for code in run.misses if run and here else []:
        km, direction = w.way(BY_CODE[code], here)
        misses.append({"code": code, "km": km, "direction": direction})
    days = set(session.scalars(select(WhereRun.day).where(WhereRun.player_id == player.id, WhereRun.finished_at.is_not(None), WhereRun.day <= today)))
    total, best = session.execute(select(func.coalesce(func.sum(WhereRun.score), 0), func.coalesce(func.max(WhereRun.score), 0)).where(WhereRun.player_id == player.id)).one()
    return {
        "day": today,
        "total": len(codes),
        "worth": list(w.POINTS),
        "at": at,
        "shown": shown if open_ else 0,
        "clues": w.clues_of(codes[at])[:shown] if open_ else [],
        "misses": misses,
        "answers": [{"code": c, "points": p} for c, p in zip(codes, points)],
        "finished": not open_,
        "score": sum(points),
        "streak": streak(days, today),
        "best_streak": best_streak(days),
        "best_score": best,
        "total_score": total,
        "next_at": next_daily_at(today),
    }


def today_view(session: Session, player: Player, today: int) -> dict:
    return _view(session, player, today, session.get(WhereRun, (player.id, today)))


def guess(session: Session, player: Player, today: int, day: object, at: object, shown: object, code: object, now: datetime) -> dict:
    """One guess, or null for "the next clue, please" (after the last clue: give up)."""
    if type(day) is not int or type(at) is not int or type(shown) is not int:
        raise _bad("Say which question this is about.")
    if day != today:
        raise GameError("puzzle-changed", "Five new countries have arrived. Open today's game to play it.")
    if code is not None and (not isinstance(code, str) or code not in BY_CODE):
        raise _bad("Choose a country.")
    session.execute(
        pg_insert(WhereRun).values(player_id=player.id, day=today, codes=w.countries_of(today), points=[], misses=[]).on_conflict_do_nothing()
    )
    run = session.execute(
        select(WhereRun).where(WhereRun.player_id == player.id, WhereRun.day == today).with_for_update().execution_options(populate_existing=True)
    ).scalar_one()
    if at == len(run.points) and shown == run.shown and at < len(run.codes) and code not in run.misses:
        right = code == run.codes[at]
        if right or run.shown == len(w.POINTS):
            run.points = [*run.points, w.POINTS[run.shown - 1] if right else 0]
            run.score, run.shown, run.misses = sum(run.points), 1, []
            if len(run.points) == len(run.codes):
                run.finished_at = now
        else:
            run.shown += 1
            if code is not None:
                run.misses = [*run.misses, code]
        session.flush()
    return _view(session, player, today, run)
