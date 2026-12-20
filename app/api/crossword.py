from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_now, get_today, require_same_origin
from app.db.models import Player
from app.db.session import get_session
from app.schemas import CrosswordCheckIn, CrosswordCheckOut, CrosswordHintIn, CrosswordHintOut, CrosswordOut, CrosswordSaveIn
from app.services import crossword_service

router = APIRouter(prefix="/api/crossword/today")


@router.get("", response_model=CrosswordOut)
def today_puzzle(player: Player = Depends(current_player), session: Session = Depends(get_session), today: int = Depends(get_today)):
    return CrosswordOut.model_validate(crossword_service.today_view(session, player, today))


@router.put("", response_model=CrosswordOut, dependencies=[Depends(require_same_origin)])
def save(
    body: CrosswordSaveIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    view = crossword_service.save(session, player, today, body.puzzle_id, body.letters, now)
    session.commit()
    return CrosswordOut.model_validate(view)


@router.post("/check", response_model=CrosswordCheckOut, dependencies=[Depends(require_same_origin)])
def check(
    body: CrosswordCheckIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    view = crossword_service.check(session, player, today, body.puzzle_id, now)
    session.commit()
    return CrosswordCheckOut.model_validate(view)


@router.post("/hint", response_model=CrosswordHintOut, dependencies=[Depends(require_same_origin)])
def hint(
    body: CrosswordHintIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    view = crossword_service.hint(session, player, today, body.puzzle_id, body.mode, body.cell, body.direction, body.number, now)
    session.commit()
    return CrosswordHintOut.model_validate(view)
