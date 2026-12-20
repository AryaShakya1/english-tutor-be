from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.cookies import clear_session_cookies
from app.api.deps import current_player, current_user, get_now, get_today, require_same_origin
from app.db.models import Player, User
from app.db.session import get_session
from app.schemas import AuthOut, CheckinOut, MeOut, OkOut, ProfileIn
from app.services import checkin_service, profile_service, team_service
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


@router.get("/api/me/checkin", response_model=CheckinOut)
def checkin(
    team_id: str | None = Query(None, alias="teamId"),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    """The Dashboard's streaks and week. No `teamId` is the solo shape; a team the person is not in is a 404."""
    return CheckinOut.model_validate(checkin_service.checkin(session, user, team_id, today))


@router.patch("/api/me/profile", response_model=AuthOut, dependencies=[Depends(require_same_origin)])
def update_profile(body: ProfileIn, user: User = Depends(current_user), session: Session = Depends(get_session)):
    """Settings: the name, and a username that nobody else has. The email can't be changed."""
    profile_service.update_profile(session, user, body.name, body.username)
    session.commit()
    return AuthOut.model_validate({"user": user})


@router.delete("/api/me", response_model=OkOut, dependencies=[Depends(require_same_origin)])
def delete_account(response: Response, user: User = Depends(current_user), session: Session = Depends(get_session)):
    profile_service.delete_account(session, user)
    session.commit()
    clear_session_cookies(response)
    return OkOut(ok=True)
