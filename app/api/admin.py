"""The super-admin dashboard. Every route is read-only and answers 403 to anyone who is not a super admin."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_now, get_today, require_same_origin, require_super_admin
from app.db.session import get_session
from app.schemas import (
    AdminGameOut, AdminHistoryOut, AdminMemberOut, AdminOverviewOut, AdminTeamOut, AdminTeamRowOut, AdminTeamsOut,
)
from app.services import admin_service
from app.services.errors import GameError

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_same_origin), Depends(require_super_admin)])


@router.get("/overview", response_model=AdminOverviewOut)
def overview(session: Session = Depends(get_session), now: datetime = Depends(get_now), today: int = Depends(get_today)):
    return AdminOverviewOut.model_validate(admin_service.overview(session, now, today))


@router.get("/teams", response_model=AdminTeamsOut)
def teams(q: str | None = Query(None, max_length=100), session: Session = Depends(get_session), today: int = Depends(get_today)):
    return AdminTeamsOut(teams=[AdminTeamRowOut.model_validate(t) for t in admin_service.list_teams(session, today, q)])


@router.get("/teams/{team_id}", response_model=AdminTeamOut)
def team(team_id: str, session: Session = Depends(get_session), today: int = Depends(get_today)):
    d = admin_service.team_detail(session, team_id, today)
    return AdminTeamOut(**{**d.__dict__, "members": [AdminMemberOut.model_validate(m) for m in d.members]})


@router.get("/teams/{team_id}/members/{user_id}/history", response_model=AdminHistoryOut)
def history(team_id: str, user_id: str, session: Session = Depends(get_session)):
    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        raise GameError("unknown-team", "That person is not in this team.") from None
    h = admin_service.member_history(session, team_id, uid)
    games = [
        AdminGameOut(
            game_id=g.id, mode=g.mode, day=g.day, word=g.word, guesses=list(g.guesses), status=g.status, won=g.won,
            started_at=g.created_at, finished_at=g.finished_at,
        )
        for g in h.games
    ]
    return AdminHistoryOut(user_id=h.user_id, email=h.email, games=games)
