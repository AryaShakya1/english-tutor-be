from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_today
from app.db.models import Player
from app.db.session import get_session
from app.schemas import EntryOut, LearnedOut
from app.services.errors import GameError
from app.services.words_service import learned_entry, learned_words

router = APIRouter()


@router.get("/api/words/{word}", response_model=EntryOut)
def entry(word: str, player: Player = Depends(current_player), session: Session = Depends(get_session)):
    return EntryOut.model_validate(learned_entry(session, player, word))


@router.get("/api/learned", response_model=LearnedOut, response_model_by_alias=True)
def learned(
    range: str | None = Query(None),
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    """The signed-in player's learned words in a Nepal-time range: day, week, month or all."""
    if range is None:
        raise GameError("bad-request", "Choose day, week, month or all.")
    return LearnedOut.model_validate(learned_words(session, player, range, today))
