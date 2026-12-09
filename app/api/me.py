from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, current_user, get_now, require_same_origin
from app.db.models import Player, User
from app.db.session import get_session
from app.schemas import MeOut, OkOut
from app.services import team_service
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
