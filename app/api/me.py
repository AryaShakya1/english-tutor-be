from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_now
from app.db.models import Player
from app.db.session import get_session
from app.schemas import MeOut
from app.services.player_service import me_view

router = APIRouter()


@router.get("/api/me", response_model=MeOut)
def me(
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
):
    view = me_view(session, player, now)
    session.commit()  # saves a player created by this call
    return MeOut.model_validate(view)
