"""The days people finished a daily game. Shared by the check-in and the boards, so both use one rule."""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Game


def finished_days(session: Session, player_ids: list[uuid.UUID], today: int) -> dict[uuid.UUID, set[int]]:
    """The days each player finished a daily game, up to `today`: two queries for everyone."""
    days: dict[uuid.UUID, set[int]] = {pid: set() for pid in player_ids}
    words = select(Game.player_id, Game.day).where(
        Game.player_id.in_(player_ids), Game.mode == "daily", Game.status.in_(("won", "lost")), Game.day <= today
    )
    runs = select(CrosswordRun.player_id, CrosswordRun.day).where(
        CrosswordRun.player_id.in_(player_ids), CrosswordRun.status.in_(("solved", "revealed")), CrosswordRun.day <= today
    )
    for query in (words, runs):
        for player_id, day in session.execute(query):
            days[player_id].add(day)
    return days
