from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player
from app.db.models import Player
from app.db.session import get_session
from app.schemas import EntryOut
from app.services.words_service import learned_entry

router = APIRouter()


@router.get("/api/words/{word}", response_model=EntryOut)
def entry(word: str, player: Player = Depends(current_player), session: Session = Depends(get_session)):
    return EntryOut.model_validate(learned_entry(session, player, word))
