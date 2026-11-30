import uuid
from datetime import datetime

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.db.models import Player
from app.db.session import get_session
from app.domain.clock import npt_day_number
from app.services.errors import GameError
from app.services.player_service import get_or_create_player


def get_player_id(x_player_id: str | None = Header(default=None)) -> uuid.UUID:
    """The anonymous player id the browser keeps. Auth will replace this later."""
    try:
        return uuid.UUID(x_player_id or "")
    except ValueError:
        raise GameError("bad-request", "Missing or invalid X-Player-Id.") from None


def current_player(
    session: Session = Depends(get_session), player_id: uuid.UUID = Depends(get_player_id)
) -> Player:
    return get_or_create_player(session, player_id)


def get_now(request: Request) -> datetime:
    return request.app.state.now()


def get_today(now: datetime = Depends(get_now)) -> int:
    """Today's day number on the Nepal calendar, by the server's clock."""
    return npt_day_number(now)
