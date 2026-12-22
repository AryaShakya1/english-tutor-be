from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, require_same_origin
from app.db.models import Player
from app.db.session import get_session
from app.schemas import WorldAnswerIn, WorldAnswerOut, WorldOut, WorldRoundOut, WorldStartIn
from app.services import world_service

router = APIRouter(prefix="/api/world")


@router.get("", response_model=WorldOut)
def world(player: Player = Depends(current_player), session: Session = Depends(get_session)):
    return WorldOut.model_validate(world_service.world(session, player))


@router.post("/round", response_model=WorldRoundOut, dependencies=[Depends(require_same_origin)])
def start(body: WorldStartIn, player: Player = Depends(current_player), session: Session = Depends(get_session)):
    view = world_service.start(session, player, body.mode, body.region)
    session.commit()
    return WorldRoundOut.model_validate(view)


@router.post("/round/answer", response_model=WorldAnswerOut, dependencies=[Depends(require_same_origin)])
def answer(body: WorldAnswerIn, player: Player = Depends(current_player), session: Session = Depends(get_session)):
    view = world_service.answer(session, player, body.id, body.step, body.answer)
    session.commit()
    return WorldAnswerOut.model_validate(view)
