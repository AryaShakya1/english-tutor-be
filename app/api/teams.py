"""Teams: create and manage, invite codes and emailed invites, join, and the daily and weekly boards.

Handlers stay thin: one service call, then a commit. The rules (caps, expiry, who may do what) live in
`team_service`; the ranking lives in `app/domain/leaderboard.py`.
"""
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, get_now, get_today, require_same_origin
from app.config import get_settings
from app.db.models import User
from app.db.session import get_session
from app.schemas import (
    ActivityOut, BoardOut, CreateTeamIn, DefaultTeamIn, EmailInviteIn, EmailInviteOut, EmailInvitesOut, InviteOut, JoinTeamIn, OkOut,
    StreaksOut, TeamOut, TeamsOut,
)
from app.services import activity_service, leaderboard_service, streak_service, team_service
from app.services.errors import GameError
from app.services.mailer import Mailer, MailError, build_invite_message, get_mailer, invite_link

log = logging.getLogger("english_tutor")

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
def leave(team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    team_service.leave_team(session, user, team_id, now)
    session.commit()
    return OkOut(ok=True)


@router.delete("/{team_id}/members/{user_id}", response_model=OkOut)
def remove_member(
    team_id: str, user_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)
):
    team_service.remove_member(session, user, team_id, _id(user_id), now)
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


def _left(invite, now: datetime) -> int:
    return max(0, int((invite.expires_at - now).total_seconds()))


@router.post("/{team_id}/invites/email", response_model=EmailInviteOut)
def create_email_invite(
    team_id: str, body: EmailInviteIn, user: User = Depends(current_user), session: Session = Depends(get_session),
    now: datetime = Depends(get_now), mailer: Mailer = Depends(get_mailer),
):
    if not mailer.configured:  # before anything is stored
        raise GameError("email-unavailable", "Email invites are not available right now. Use an invite code instead.")
    invite, token, team_name = team_service.create_email_invite(session, user, team_id, body.email, now)
    session.commit()  # the invite exists for good before the email names it
    message = build_invite_message(user.name, team_name, invite_link(get_settings().app_base_url, token))
    try:
        mailer.send_invite(invite.email, message)
    except Exception as e:  # MailError, or anything else: either way nobody holds the link
        log.warning("Invite email could not be sent via %s: %s", mailer.name, e if isinstance(e, MailError) else type(e).__name__)  # never holds the link
        team_service.revoke_after_failed_send(session, invite.id, now)
        session.commit()
        raise GameError("email-failed", "We could not send that email. No invite was made. Please try again.") from None
    return EmailInviteOut(
        invite_id=invite.id, email=invite.email, expires_at=invite.expires_at, expires_in_seconds=_left(invite, now),
        sent_by=leaderboard_service.display_name(user),
    )


@router.get("/{team_id}/invites/email", response_model=EmailInvitesOut)
def list_email_invites(team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    invites = team_service.list_email_invites(session, user, team_id, now)
    senders = {u.id: u for u in session.scalars(select(User).where(User.id.in_({i.created_by for i in invites})))}
    return EmailInvitesOut(
        invites=[
            EmailInviteOut(
                invite_id=i.id, email=i.email, expires_at=i.expires_at, expires_in_seconds=_left(i, now),
                sent_by=leaderboard_service.display_name(senders[i.created_by]),
            )
            for i in invites
        ]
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


@router.get("/{team_id}/activity", response_model=ActivityOut)
def activity(
    team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), now: datetime = Depends(get_now),
):
    events = activity_service.list_events(session, user, team_id, now)
    return ActivityOut.model_validate({"team_id": _id(team_id), "events": events})


@router.get("/{team_id}/streaks", response_model=StreaksOut)
def streaks(
    team_id: str, user: User = Depends(current_user), session: Session = Depends(get_session), today: int = Depends(get_today),
):
    team, _ = team_service.member_team(session, user, team_id)
    return StreaksOut.model_validate(streak_service.boards(session, team, user, today))
