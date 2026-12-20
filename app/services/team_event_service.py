"""The team activity feed's writes. One thing a person does becomes one row in each team they are in right now.

Rows hold counts and results only: never a word, a guess or an email. A repeat (same team, kind, person and `ref`)
is ignored, and a failed insert is rolled back on its own, so recording can never break the action that caused it.
"""
import logging
import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import TeamEvent, TeamMember, User

log = logging.getLogger(__name__)


def record(
    session: Session, user_id: uuid.UUID, kind: str, detail: dict, ref: str, now: datetime, only_team: uuid.UUID | None = None,
    replaces: str | None = None,
) -> None:
    """Records the event in every team of `user_id` (or only `only_team`). Never raises for a database problem.

    `replaces` names a kind whose line for the same person and `ref` goes in the same step: a finish replaces "started"."""
    # Lock order is user, then team: take the person's row first, so a leave or removal in flight (which holds it) finishes
    # before this reads who is in which team, and no line can land in a team they have just left.
    session.execute(select(User.id).where(User.id == user_id).with_for_update())
    team_ids = [only_team] if only_team is not None else list(session.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user_id)))
    if not team_ids:
        return
    try:
        with session.begin_nested():
            if replaces is not None:
                session.execute(
                    delete(TeamEvent).where(
                        TeamEvent.team_id.in_(team_ids), TeamEvent.user_id == user_id, TeamEvent.kind == replaces, TeamEvent.ref == ref
                    )
                )
            for team_id in team_ids:
                session.execute(
                    insert(TeamEvent)
                    .values(team_id=team_id, user_id=user_id, kind=kind, detail=detail, ref=ref, created_at=now)
                    .on_conflict_do_nothing()  # any unique rule: a repeat, or a milestone already told
                )
    except SQLAlchemyError:
        log.exception("could not record a team event")


def remove_user_events(session: Session, team_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Whoever leaves or is removed takes their feed lines with them."""
    session.execute(delete(TeamEvent).where(TeamEvent.team_id == team_id, TeamEvent.user_id == user_id))
