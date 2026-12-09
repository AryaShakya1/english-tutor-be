import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_player, get_now, get_today, require_same_origin
from app.db.models import Player
from app.db.session import get_session
from app.domain.progression import level_for
from app.schemas import DailyLimitOut, FinishResultOut, GameViewOut, GuessIn, GuessOut, StartGameIn, StatsOut
from app.services import game_service
from app.services.errors import GameError

router = APIRouter(prefix="/api/games", dependencies=[Depends(require_same_origin)])


def _game_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise GameError("unknown-puzzle", "Unknown puzzle.") from None


@router.post("", response_model=GameViewOut)
def start(
    body: StartGameIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    view = game_service.start_game(session, player, body.mode, today, remember=body.remember)
    session.commit()
    return GameViewOut.model_validate(view)


@router.post("/{game_id}/guesses", response_model=GuessOut)
def guess(
    game_id: str,
    body: GuessIn,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    outcome = game_service.submit_guess(session, player, _game_id(game_id), body.guess, today, now)
    session.commit()
    data = GameViewOut.model_validate(outcome.view).model_dump()
    result = None
    if outcome.result is not None:
        r = outcome.result
        result = FinishResultOut(
            stats=StatsOut.model_validate(r.stats),
            level=level_for(r.stats.xp),
            gained=r.gained,
            hint_cost=r.hint_cost,
            unlocked=r.unlocked,
            level_up=r.level_up,
            daily_limit=DailyLimitOut.model_validate(outcome.daily_limit),
        )
    return GuessOut(**data, result=result)


@router.post("/{game_id}/hints", response_model=GameViewOut)
def hint(
    game_id: str,
    player: Player = Depends(current_player),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
    now: datetime = Depends(get_now),
):
    view = game_service.buy_hint(session, player, _game_id(game_id), today, now)
    session.commit()
    return GameViewOut.model_validate(view)
