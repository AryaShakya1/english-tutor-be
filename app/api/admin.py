"""The super-admin dashboard. Every route is read-only and answers 403 to anyone who is not a super admin."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_now, get_today, require_same_origin, require_super_admin
from app.db.session import get_session
from app.schemas import (
    AdminActivityOut, AdminFeedItemOut, AdminInviteOut, AdminInvitesOut, AdminModeSummaryOut, AdminGameOut, AdminHistoryOut, AdminMemberOut, AdminOverviewOut, AdminPlayerGameOut, AdminPlayerGamesOut, AdminPlayerOut,
    AdminPlayersOut, AdminStepOut, AdminTeamOut, AdminTeamRowOut, AdminTeamsOut,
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


@router.get("/players", response_model=AdminPlayersOut)
def players(
    q: str | None = Query(None, max_length=100),
    solo: bool = False,
    cursor: str | None = Query(None, max_length=100),
    session: Session = Depends(get_session),
    today: int = Depends(get_today),
):
    page = admin_service.players_page(session, q, solo, cursor, today)
    return AdminPlayersOut(players=[AdminPlayerOut.model_validate(p) for p in page.players], next_cursor=page.next_cursor)


@router.get("/players/{user_id}/games", response_model=AdminPlayerGamesOut)
def player_games(user_id: str, session: Session = Depends(get_session)):
    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        raise GameError("unknown-team", "That person does not exist.") from None
    d = admin_service.player_games(session, uid)
    games = [
        AdminPlayerGameOut(
            game_id=pg.game.id, mode=pg.game.mode, day=pg.game.day, word=pg.game.word, status=pg.game.status, won=pg.game.won,
            started_at=pg.game.created_at, finished_at=pg.game.finished_at, timed=pg.timed, total_seconds=pg.total_seconds,
            guesses=list(pg.game.guesses), steps=[AdminStepOut.model_validate(st) for st in pg.steps],
        )
        for pg in d.games
    ]
    return AdminPlayerGamesOut(user_id=d.user_id, email=d.email, name=d.name, games=games)


@router.get("/activity", response_model=AdminActivityOut)
def activity(session: Session = Depends(get_session), today: int = Depends(get_today)):
    a = admin_service.activity(session, today)
    return AdminActivityOut(
        word=AdminModeSummaryOut.model_validate(a.word), crossword=AdminModeSummaryOut.model_validate(a.crossword),
        recent=[AdminFeedItemOut.model_validate(i) for i in a.recent],
    )


@router.get("/invites", response_model=AdminInvitesOut)
def invites(session: Session = Depends(get_session), now: datetime = Depends(get_now)):
    return AdminInvitesOut(invites=[AdminInviteOut.model_validate(i) for i in admin_service.invites(session, now)])
