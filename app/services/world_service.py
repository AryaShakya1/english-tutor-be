"""A player's world: the countries they know, and the round they are playing.

A player has one round at a time, kept until the next one starts, so a reload carries on where it stopped. Answering locks
it, so a double tap cannot answer twice.
"""
import uuid
from random import Random

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Player, WorldKnown, WorldRound
from app.domain import world as w
from app.services.errors import GameError


def _bad(message: str) -> GameError:
    return GameError("bad-request", message)


def _known(session: Session, player: Player) -> set[tuple[str, str]]:
    return {(code, kind) for code, kind in session.execute(select(WorldKnown.code, WorldKnown.kind).where(WorldKnown.player_id == player.id))}


def _kinds(known: set[tuple[str, str]], country: w.Country) -> list[str]:
    return [k for k in country.asks if (country.code, k) in known]


def _question(item: dict) -> dict:
    """A round started before the cities were added has none: its choices are the capitals of its countries."""
    old = [w.BY_CODE[code].capital for code in item["options"]] if item["kind"] == "capital" else []
    return {**item, "cities": item.get("cities") or old}


def _round_view(run: WorldRound) -> dict:
    step = len(run.results)
    return {
        "id": str(run.id),
        "mode": run.mode,
        "region": run.region,
        "step": step,
        "total": len(run.items),
        "results": [{"code": i["code"], "kind": i["kind"], "correct": ok} for i, ok in zip(run.items, run.results)],
        "question": _question(run.items[step]) if step < len(run.items) else None,
    }


def world(session: Session, player: Player) -> dict:
    known = _known(session, player)
    run = session.get(WorldRound, player.id)
    return {
        "countries": [
            {"code": c.code, "name": c.name, "capital": c.capital, "continent": c.continent, "lat": c.lat, "lng": c.lng,
             "note": c.note, "population": c.population, "area": c.area, "money": c.money, "languages": c.languages, "fact": c.fact, "asks": list(c.asks), "known": _kinds(known, c)}
            for c in w.COUNTRIES
        ],
        "regions": [w.WORLD, *w.CONTINENTS],
        "round": _round_view(run) if run and len(run.results) < len(run.items) else None,
    }


def start(session: Session, player: Player, mode: object, region: object) -> dict:
    """A new round, in place of any other."""
    if not isinstance(mode, str) or mode not in w.MODES:
        raise _bad("Choose a game.")
    if not isinstance(region, str) or region not in (w.WORLD, *w.CONTINENTS):
        raise _bad("Choose the world or a continent.")
    values = {"id": uuid.uuid4(), "mode": mode, "region": region, "results": [], "items": w.new_round(mode, region, _known(session, player), Random())}
    session.execute(pg_insert(WorldRound).values(player_id=player.id, **values).on_conflict_do_update(index_elements=["player_id"], set_=values))
    return _round_view(session.get_one(WorldRound, player.id, populate_existing=True))


def answer(session: Session, player: Player, round_id: object, step: object, given: object) -> dict:
    """Judges one answer: a country code (a city for a capital), or null for "I don't know". The last answered step may be sent again (a retry)."""
    run = session.execute(
        select(WorldRound).where(WorldRound.player_id == player.id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if run is None or str(run.id) != round_id:
        raise GameError("puzzle-changed", "Another round was started since. Open the map again to go on.")
    at = len(run.results)
    if type(step) is not int or step not in (at, at - 1) or not 0 <= step < len(run.items):
        raise _bad("That question is not open.")
    item = run.items[step]
    if given is not None and (not isinstance(given, str) or given not in (*w.BY_CODE, *_question(item)["cities"])):
        raise _bad("Choose one of the answers.")
    if step == at:
        correct = w.is_right(item, given)
        run.results = [*run.results, correct]
        row = {"player_id": player.id, "code": item["code"], "kind": item["kind"]}
        if correct:
            session.execute(pg_insert(WorldKnown).values(**row).on_conflict_do_nothing())
        else:  # forgotten: it will be asked again as a new one
            session.execute(delete(WorldKnown).filter_by(**row))
        session.flush()
    country = w.BY_CODE[item["code"]]
    return {
        "round": _round_view(run),
        "feedback": {"correct": run.results[step], "code": country.code, "known": _kinds(_known(session, player), country)},
    }
