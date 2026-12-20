"""The team activity feed's read: the newest lines for a member of the team. Names are display names (never any part of an
email); each line carries counts and results only. `age_seconds` is worked out here so the browser needs no clock."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import TeamEvent, User
from app.services.leaderboard_service import display_name
from app.services.team_service import member_team

FEED_SIZE = 10


@dataclass(frozen=True)
class ActivityItem:
    id: int
    kind: str
    name: str
    picture: str | None
    is_you: bool
    detail: dict
    age_seconds: int


def list_events(session: Session, user: User, raw_team_id: str, now: datetime) -> list[ActivityItem]:
    """A team the viewer is not in is a 404 (`member_team`), like every team route."""
    team, _ = member_team(session, user, raw_team_id)
    rows = session.execute(
        select(TeamEvent, User)
        .join(User, User.id == TeamEvent.user_id)
        .where(TeamEvent.team_id == team.id)
        .order_by(TeamEvent.created_at.desc(), TeamEvent.id.desc())
        .limit(FEED_SIZE)
    ).all()
    return [
        ActivityItem(e.id, e.kind, display_name(u), u.picture, u.id == user.id, e.detail, max(0, int((now - e.created_at).total_seconds())))
        for e, u in rows
    ]
