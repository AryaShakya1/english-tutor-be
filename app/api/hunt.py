from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_now, get_today, require_same_origin
from app.db.models import Player
from app.db.session import get_session
from app.schemas import HuntDayIn, HuntHintIn, HuntOut, HuntSearchIn
from app.services import hunt_service

router = APIRouter(prefix="/api/hunt/today")
writes = [Depends(require_same_origin)]


@router.get("", response_model=HuntOut)
def today_hunt(player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today)):
    return HuntOut.model_validate(hunt_service.today_view(session, player, today))


@router.post("/begin", response_model=HuntOut, dependencies=writes)
def begin(body: HuntDayIn, player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today), now: datetime = Depends(get_now)):
    view = hunt_service.begin(session, player, today, body.day, now)
    session.commit()
    return HuntOut.model_validate(view)


@router.post("/search", response_model=HuntOut, dependencies=writes)
def search(body: HuntSearchIn, player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today), now: datetime = Depends(get_now)):
    view = hunt_service.search(session, player, today, body.day, body.place, body.had, now)
    session.commit()
    return HuntOut.model_validate(view)


@router.post("/hint", response_model=HuntOut, dependencies=writes)
def hint(body: HuntHintIn, player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today)):
    view = hunt_service.hint(session, player, today, body.day, body.had)
    session.commit()
    return HuntOut.model_validate(view)
