from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_player, current_user, get_now, get_today, require_same_origin
from app.db.models import Player, User
from app.db.session import get_session
from app.schemas import CheckinOut, MeOut, OkOut
from app.services import checkin_service, team_service
from app.services.player_service import me_view

router = APIRouter()


@router.get("/api/me", response_model=MeOut)
def me(
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
):
    return MeOut.model_validate(me_view(session, player, now))


@router.put("/api/me/solo", response_model=OkOut, dependencies=[Depends(require_same_origin)])
def choose_solo(user: User = Depends(current_user), session: Session = Depends(get_session)):
    """Remembers that the person picked "play solo" on the team chooser, so it is not shown again."""
    team_service.choose_solo(user)
    session.commit()
    return OkOut(ok=True)


@router.get("/api/me/checkin", response_model=CheckinOut)
def checkin(
    team_id: str | None = Query(None, alias="teamId"),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    """The Dashboard's streaks and week. No `teamId` is the solo shape; a team the person is not in is a 404."""
    return CheckinOut.model_validate(checkin_service.checkin(session, user, team_id, today))
