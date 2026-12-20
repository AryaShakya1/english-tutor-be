"""The Leaderboard page's cross-team and global boards. Any signed-in person may read them; what leaves is limited by
`rankings_service` (team names, sizes and totals; player display names, photos, streaks and totals)."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_now, get_today
from app.db.models import User
from app.db.session import get_session
from app.schemas import PlayerRankingsOut, TeamRankingsOut
from app.services import rankings_service

router = APIRouter(prefix="/api/leaderboard")


@router.get("/teams", response_model=TeamRankingsOut)
def teams(
    range: str = Query("week"), user: User = Depends(current_user), session: Session = Depends(get_session),
    today: int = Depends(get_today), now: datetime = Depends(get_now),
):
    return TeamRankingsOut.model_validate(rankings_service.team_rankings(session, user, range, today, now))


@router.get("/players", response_model=PlayerRankingsOut)
def players(
    range: str = Query("week"), user: User = Depends(current_user), session: Session = Depends(get_session),
    today: int = Depends(get_today), now: datetime = Depends(get_now),
):
    return PlayerRankingsOut.model_validate(rankings_service.player_rankings(session, user, range, today, now))
