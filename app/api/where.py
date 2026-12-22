from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_now, get_today, require_same_origin
from app.db.models import Player
from app.db.session import get_session
from app.schemas import WhereGuessIn, WhereOut
from app.services import where_service

router = APIRouter(prefix="/api/where/today")


@router.get("", response_model=WhereOut)
def today_game(player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today)):
    return WhereOut.model_validate(where_service.today_view(session, player, today))


@router.post("/guess", response_model=WhereOut, dependencies=[Depends(require_same_origin)])
def guess(
    body: WhereGuessIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    view = where_service.guess(session, player, today, body.day, body.at, body.shown, body.guess, now)
    session.commit()
    return WhereOut.model_validate(view)
