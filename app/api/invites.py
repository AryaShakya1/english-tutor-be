"""Emailed team invites, from the invitee's side: look at an invite, accept it.

The secret token is in the URL path, like any magic link. This app never logs it (refusals are logged by route
template); the host's own access log (uvicorn, a proxy) does record request paths, so keep those logs private. A token
works once, only for the invited address, and only for 3 days.
The rules (who may use it, expiry, caps) live in `team_service`.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, get_now, require_same_origin
from app.db.models import User
from app.db.session import get_session
from app.schemas import InvitePreviewOut, TeamOut
from app.services import team_service

router = APIRouter(prefix="/api/invites", dependencies=[Depends(require_same_origin)])


@router.get("/{token}", response_model=InvitePreviewOut)
def preview(token: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    found = team_service.preview_email_invite(session, user, token, now)
    return InvitePreviewOut(
        team_name=found.team_name, inviter_name=found.inviter_name, member_count=found.member_count,
        max_members=found.max_members, expires_at=found.expires_at,
        expires_in_seconds=max(0, int((found.expires_at - now).total_seconds())),
    )


@router.post("/{token}/accept", response_model=TeamOut)
def accept(
    token: str, request: Request, user: User = Depends(current_user), session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
):
    team = team_service.accept_email_invite(session, user, token, now, client_ip(request))
    session.commit()
    return TeamOut.model_validate(team)
