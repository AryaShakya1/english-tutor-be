"""Team streak milestones for the activity feed: after someone finishes a daily game, each of their teams whose streak
is now 3, 7, 14, 30, 50 or 100 days gets one line (once per team, milestone and day)."""
import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Player, TeamMember
from app.domain.checkin import checkin_streak
from app.domain.clock import npt_day_number
from app.domain.team_events import is_milestone
from app.services import team_event_service
from app.services.finished_days import finished_days


log = logging.getLogger(__name__)


def record_milestones(session: Session, user_id: uuid.UUID, today: int, now: datetime) -> None:
    """Never raises for a database problem: a feed line must not break the game that was just finished."""
    try:
        with session.begin_nested():
            _record(session, user_id, today, now)
    except SQLAlchemyError:
        log.exception("could not record team streak milestones")


def _record(session: Session, user_id: uuid.UUID, today: int, now: datetime) -> None:
    team_ids = list(session.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user_id)))
    for team_id in team_ids:
        rows = session.execute(
            select(TeamMember.joined_at, Player.id).join(Player, Player.user_id == TeamMember.user_id).where(TeamMember.team_id == team_id)
        ).all()
        days = finished_days(session, [pid for _, pid in rows], today)
        union: set[int] = set()
        for joined_at, pid in rows:
            joined = npt_day_number(joined_at)
            union |= {d for d in days[pid] if d >= joined}
        streak = checkin_streak(union, today)
        if is_milestone(streak):
            team_event_service.record(session, user_id, "streak", {"days": streak}, f"{streak}:{today}", now, only_team=team_id)
