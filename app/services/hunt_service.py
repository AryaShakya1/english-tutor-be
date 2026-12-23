"""Today's Clue Hunt for a player: begin, find one clue after the other, and the treasure at the end.

The page knows the clues found so far and the riddle that leads to the next, and nothing about the rest of the trail.
Every change locks the run, and sending a request again changes nothing.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import HuntRun, Player
from app.domain import hunt as h
from app.domain.clock import next_daily_at
from app.domain.crossword_streak import best_streak, streak
from app.services.errors import GameError


def _bad(message: str) -> GameError:
    return GameError("bad-request", message)


def _score(run: HuntRun) -> int:
    return h.score_of(run.wrong_searches, len(run.hints))


def _next(run: HuntRun) -> dict | None:
    """The clue the player is looking for. They are found in order."""
    clues = run.mystery["clues"]
    return clues[len(run.found)] if len(run.found) < len(clues) else None


def _view(session: Session, player: Player, today: int, run: HuntRun | None) -> dict:
    m = run.mystery if run and "who" in run.mystery else h.mystery_of(today)  # one solved before the hunt moved to Nepal has no trail to show
    ahead = _next(run) if run else None
    in_sight = ahead is not None and (ahead["id"] == 0 or run.pointed == ahead["id"])
    solved = run is not None and run.finished_at is not None
    mine = select(HuntRun).where(HuntRun.player_id == player.id, HuntRun.finished_at.is_not(None), HuntRun.day <= today).subquery()
    days = set(session.scalars(select(mine.c.day)))
    seconds = func.extract("epoch", mine.c.finished_at - mine.c.started_at)
    total, best, fastest = session.execute(select(func.coalesce(func.sum(mine.c.score), 0), func.coalesce(func.max(mine.c.score), 0), func.min(seconds))).one()
    return {
        "day": today,
        "title": m["title"],
        "intro": m["intro"],
        "treasure": {"id": m["treasure"], "name": m["treasure_name"]},
        "scene": m["scene"],
        "halls": [name for _, name in h.HALLS],
        "places": [{"id": p["id"], "name": p["name"], "hall": next(i for i, (key, _) in enumerate(h.HALLS) if key == p["hall"])} for p in h.PLACES],
        "clues": [{"id": c["id"], "place": c["place"], "text": c["text"]} for c in m["clues"][: len(run.found)]] if run else [],
        "total": len(m["clues"]),
        "riddle": ahead["riddle"] if ahead and ahead["id"] > 0 else None,
        "stage": "solved" if solved else "explore" if run else "new",
        "pointed": ahead["place"] if in_sight else None,
        "wrong_searches": run.wrong_searches if run else 0,
        "hints": len(run.hints) if run else 0,
        "score": run.score if solved else _score(run) if run else h.START,
        "costs": {"search": h.WRONG_SEARCH, "hint": h.HINT},
        "started_at": run.started_at if run else None,
        "ending": {"who": {"id": m["who"], "name": h.FIGURES[m["who"]]}, "story": m["story"], "seconds": int((run.finished_at - run.started_at).total_seconds())} if solved else None,
        "streak": streak(days, today),
        "best_streak": best_streak(days),
        "best_score": best,
        "best_seconds": int(fastest) if fastest is not None else None,
        "total_score": total,
        "next_at": next_daily_at(today),
    }


def today_view(session: Session, player: Player, today: int) -> dict:
    return _view(session, player, today, session.get(HuntRun, (player.id, today)))


def _check_day(today: int, day: object) -> None:
    if type(day) is not int:
        raise _bad("Say which hunt this is about.")
    if day != today:
        raise GameError("puzzle-changed", "A new hunt has arrived. Open today's hunt to play it.")


def _run(session: Session, player: Player, today: int, day: object) -> HuntRun:
    """Today's run, locked."""
    _check_day(today, day)
    run = session.execute(
        select(HuntRun).where(HuntRun.player_id == player.id, HuntRun.day == today).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if run is None:
        raise _bad("Begin the hunt first.")
    return run


def begin(session: Session, player: Player, today: int, day: object, now: datetime) -> dict:
    _check_day(today, day)
    session.execute(
        pg_insert(HuntRun)
        .values(player_id=player.id, day=today, mystery=h.mystery_of(today), found=[], hints=[], started_at=now)
        .on_conflict_do_nothing()
    )
    return today_view(session, player, today)


def search(session: Session, player: Player, today: int, day: object, place: object, had: object, now: datetime) -> dict:
    """Looks for the next clue in one place, and ends the hunt with the last. `had` is how many wrong searches the player has seen, so sending one again
    costs nothing more. A place that has given up its clue is empty, and looking there again is free."""
    run = _run(session, player, today, day)
    if type(place) is not int or not 0 <= place < len(h.PLACES):
        raise _bad("Choose a place to search.")
    ahead = _next(run)
    if ahead is None or place in [c["place"] for c in run.mystery["clues"][: len(run.found)]]:
        return _view(session, player, today, run)
    if place == ahead["place"]:
        run.found = [*run.found, ahead["id"]]
        if _next(run) is None:
            run.score, run.finished_at = _score(run), now
    elif had == run.wrong_searches:
        run.wrong_searches += 1
    session.flush()
    return _view(session, player, today, run)


def hint(session: Session, player: Player, today: int, day: object, had: object) -> dict:
    """Shows the next place, for points. `had` is how many hints the player has seen, so a double tap buys one."""
    run = _run(session, player, today, day)
    ahead = _next(run)
    if had != len(run.hints) or ahead is None or ahead["id"] == 0 or run.pointed == ahead["id"]:
        return _view(session, player, today, run)  # over, seen already, or in the light already
    run.pointed = ahead["id"]
    run.hints = [*run.hints, ahead["id"]]
    session.flush()
    return _view(session, player, today, run)
