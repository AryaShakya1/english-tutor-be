"""Teams: create and manage, invite codes, join, and the daily and weekly boards.

Handlers stay thin: one service call, then a commit. The rules (caps, expiry, who may do what) live in
`team_service`; the ranking lives in `app/domain/leaderboard.py`.
"""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, get_now, get_today, require_same_origin
from app.db.models import User
from app.db.session import get_session
from app.schemas import BoardOut, CreateTeamIn, DefaultTeamIn, InviteOut, JoinTeamIn, OkOut, TeamOut, TeamsOut
from app.services import leaderboard_service, team_service
from app.services.errors import GameError

router = APIRouter(prefix="/api/teams", dependencies=[Depends(require_same_origin)])


def _id(raw: object) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        raise GameError("unknown-team", "That does not exist.") from None


@router.post("", response_model=TeamOut)
def create(body: CreateTeamIn, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    team = team_service.create_team(session, user, body.name, now)
    session.commit()
    return TeamOut.model_validate(team)


@router.get("", response_model=TeamsOut)
def mine(user: User = Depends(current_user), session: Session = Depends(get_session)):
    return TeamsOut(teams=[TeamOut.model_validate(t) for t in team_service.teams_of(session, user)])


@router.put("/default", response_model=OkOut)
def make_default(body: DefaultTeamIn, user: User = Depends(current_user), session: Session = Depends(get_session)):
    if not isinstance(body.team_id, str):
        raise GameError("bad-request", "Choose a team.")
    team_service.set_default(session, user, body.team_id)
    session.commit()
    return OkOut(ok=True)


@router.post("/join", response_model=TeamOut)
def join(
    body: JoinTeamIn, request: Request, user: User = Depends(current_user), session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
):
    team = team_service.join_team(session, user, body.code, now, client_ip(request))
    session.commit()
    return TeamOut.model_validate(team)


@router.delete("/{team_id}", response_model=OkOut)
def delete(team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    team_service.delete_team(session, user, team_id)
    session.commit()
    return OkOut(ok=True)


@router.post("/{team_id}/leave", response_model=OkOut)
def leave(team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    team_service.leave_team(session, user, team_id)
    session.commit()
    return OkOut(ok=True)


@router.delete("/{team_id}/members/{user_id}", response_model=OkOut)
def remove_member(team_id: str, user_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    team_service.remove_member(session, user, team_id, _id(user_id))
    session.commit()
    return OkOut(ok=True)


@router.post("/{team_id}/invites", response_model=InviteOut)
def create_invite(team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    invite, code = team_service.create_invite(session, user, team_id, now)
    session.commit()
    return InviteOut(
        invite_id=invite.id, code=team_service.display_code(code), expires_at=invite.expires_at,
        expires_in_seconds=int((invite.expires_at - now).total_seconds()),
    )


@router.delete("/{team_id}/invites/{invite_id}", response_model=OkOut)
def revoke_invite(
    team_id: str, invite_id: str, user: User = Depends(current_user), session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
):
    team_service.revoke_invite(session, user, team_id, _id(invite_id), now)
    session.commit()
    return OkOut(ok=True)


@router.get("/{team_id}/leaderboard", response_model=BoardOut)
def leaderboard(
    team_id: str, range: str = Query("daily"), user: User = Depends(current_user), session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    team, _ = team_service.member_team(session, user, team_id)
    return BoardOut.model_validate(leaderboard_service.board(session, team, user, range, today))
