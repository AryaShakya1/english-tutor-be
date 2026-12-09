"""Teams: create, invite, join, leave, remove, delete, and the default team.

Every cap is enforced here, under row locks, so two requests arriving together cannot slip past it:
  * a user is in at most MAX_TEAMS_PER_USER teams (created and joined together),
  * a team has at most MAX_MEMBERS members and at most MAX_LIVE_INVITES unused, unexpired, unrevoked codes.
Lock order is always user, then team, then invite. Names are unique through the `name_key` index and "one default
team per user" through a partial unique index, so the database settles those races.

Rate-limit counts and nothing else are committed early (like the sign-in limits): `get_session` rolls back whenever a
request raises, which would otherwise erase the very attempts the limit counts.
"""
import hashlib
import hmac
import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Team, TeamInvite, TeamMember, User
from app.services import rate_limit
from app.services.errors import GameError

MAX_TEAMS_PER_USER = 3
MAX_MEMBERS = 12
MAX_LIVE_INVITES = 10
INVITE_TTL = timedelta(minutes=3)
NAME_MIN, NAME_MAX = 3, 40
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: unambiguous when read aloud or copied by hand
CODE_LENGTH = 6
_ALLOWED_PUNCTUATION = " .,'&!?()-_"
_CODE_SHAPE = re.compile(f"^[{CODE_ALPHABET}]{{{CODE_LENGTH}}}$")


@dataclass(frozen=True)
class TeamSummary:
    id: uuid.UUID
    name: str
    is_creator: bool
    is_default: bool
    member_count: int
    max_members: int = MAX_MEMBERS


# ---------------------------------------------------------------- small helpers


def clean_name(raw: object) -> tuple[str, str]:
    """(name to show, key to compare): spaces collapsed, 3-40 characters, no markup. Anything else is a `bad-request`."""
    if not isinstance(raw, str):
        raise GameError("bad-request", "Enter a team name.")
    name = " ".join(unicodedata.normalize("NFKC", raw).split())  # composed and look-alike forms are one name
    if not NAME_MIN <= len(name) <= NAME_MAX:
        raise GameError("bad-request", f"Use {NAME_MIN} to {NAME_MAX} characters for the team name.")
    for ch in name:
        if not (ch.isalnum() or unicodedata.category(ch).startswith("M") or ch in _ALLOWED_PUNCTUATION):
            raise GameError("bad-request", "Team names can use letters, numbers, spaces and . , ' & ! ? ( ) - _ only.")
    return name, name.casefold()


def normalize_code(raw: object) -> str:
    return re.sub(r"[\s-]", "", raw).upper() if isinstance(raw, str) else ""


def hash_code(code: str) -> str:
    """Keyed with the server secret: a leaked table of hashes cannot be reversed by trying all 31^6 codes."""
    return hmac.new(get_settings().jwt_secret.encode(), code.encode(), hashlib.sha256).hexdigest()


def display_code(code: str) -> str:
    return f"{code[:3]}-{code[3:]}"


def _lock_user(session: Session, user_id: uuid.UUID) -> User:
    stmt = select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
    return session.execute(stmt).scalar_one()


def _lock_user_if_any(session: Session, user_id: uuid.UUID) -> None:
    session.execute(select(User.id).where(User.id == user_id).with_for_update())


def _lock_team(session: Session, team_id: uuid.UUID) -> Team | None:
    stmt = select(Team).where(Team.id == team_id).with_for_update().execution_options(populate_existing=True)
    return session.execute(stmt).scalar_one_or_none()


def _parse_team_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise GameError("unknown-team", "That team does not exist.") from None


def _membership(session: Session, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamMember | None:
    return session.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == user_id))


def _count_memberships(session: Session, user_id: uuid.UUID) -> int:
    return session.scalar(select(func.count()).select_from(TeamMember).where(TeamMember.user_id == user_id)) or 0


def _count_members(session: Session, team_id: uuid.UUID) -> int:
    return session.scalar(select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team_id)) or 0


def _has_default(session: Session, user_id: uuid.UUID) -> bool:
    return bool(session.scalar(select(func.count()).select_from(TeamMember).where(TeamMember.user_id == user_id, TeamMember.is_default)))


def member_team(session: Session, user: User, raw_team_id: str, *, lock: bool = False) -> tuple[Team, TeamMember]:
    """The team and the user's membership of it. A team the user is not in does not exist for them (404)."""
    team_id = _parse_team_id(raw_team_id)
    team = _lock_team(session, team_id) if lock else session.get(Team, team_id)
    member = _membership(session, team_id, user.id) if team is not None else None
    if team is None or member is None:
        raise GameError("unknown-team", "That team does not exist.")
    return team, member


def _require_creator(member: TeamMember) -> None:
    if member.role != "creator":
        raise GameError("forbidden", "Only the person who created the team can do that.")


def _ensure_default(session: Session, user_id: uuid.UUID) -> None:
    """After a user loses a team: if they have teams left and none is the default, the oldest becomes it."""
    if _has_default(session, user_id):
        return
    oldest = session.scalar(select(TeamMember).where(TeamMember.user_id == user_id).order_by(TeamMember.joined_at, TeamMember.id).limit(1))
    if oldest is not None:
        oldest.is_default = True
        session.flush()


# ---------------------------------------------------------------- reading


def teams_of(session: Session, user: User) -> list[TeamSummary]:
    """The user's teams, default first, then in the order they joined."""
    rows = session.execute(
        select(TeamMember, Team).join(Team, Team.id == TeamMember.team_id).where(TeamMember.user_id == user.id)
        .order_by(TeamMember.is_default.desc(), TeamMember.joined_at, TeamMember.id)
    ).all()
    counts = dict(
        session.execute(
            select(TeamMember.team_id, func.count()).where(TeamMember.team_id.in_([t.id for _, t in rows])).group_by(TeamMember.team_id)
        ).all()
    ) if rows else {}
    return [TeamSummary(t.id, t.name, m.role == "creator", m.is_default, counts.get(t.id, 0)) for m, t in rows]


def summary_of(session: Session, user: User, team_id: uuid.UUID) -> TeamSummary:
    return next(s for s in teams_of(session, user) if s.id == team_id)


# ---------------------------------------------------------------- teams


def create_team(session: Session, user: User, raw_name: object, now: datetime) -> TeamSummary:
    name, key = clean_name(raw_name)
    _lock_user(session, user.id)
    if _count_memberships(session, user.id) >= MAX_TEAMS_PER_USER:
        raise GameError("team-limit", f"You can be in at most {MAX_TEAMS_PER_USER} teams. Leave one first.")
    taken = GameError("name-taken", "That team name is taken. Try another.")
    if session.scalar(select(Team.id).where(Team.name_key == key)) is not None:
        raise taken
    try:
        with session.begin_nested():  # a savepoint: a simultaneous duplicate leaves the session usable
            team = Team(name=name, name_key=key, created_by=user.id, created_at=now)
            session.add(team)
            session.flush()
    except IntegrityError:
        raise taken from None
    session.add(
        TeamMember(team_id=team.id, user_id=user.id, role="creator", is_default=not _has_default(session, user.id), joined_at=now)
    )
    session.flush()
    return summary_of(session, user, team.id)


def delete_team(session: Session, user: User, raw_team_id: str) -> None:
    _lock_user(session, user.id)  # their default team may move: take turns with anything else changing their teams
    team, member = member_team(session, user, raw_team_id, lock=True)
    _require_creator(member)
    if _count_members(session, team.id) > 1:
        raise GameError("team-not-empty", "Remove everyone else from the team before deleting it.")
    session.delete(team)
    session.flush()
    _ensure_default(session, user.id)


def leave_team(session: Session, user: User, raw_team_id: str) -> None:
    _lock_user(session, user.id)
    team, member = member_team(session, user, raw_team_id, lock=True)
    if member.role == "creator":
        if _count_members(session, team.id) > 1:
            raise GameError("creator-cannot-leave", "Remove the other members first, or delete the team once you are alone.")
        session.delete(team)  # a creator alone in the team leaving is the same as deleting it
    else:
        session.delete(member)
    session.flush()
    _ensure_default(session, user.id)


def remove_member(session: Session, user: User, raw_team_id: str, target_id: uuid.UUID) -> None:
    _lock_user_if_any(session, target_id)  # the person losing the team: their default may move
    team, member = member_team(session, user, raw_team_id, lock=True)
    _require_creator(member)
    if target_id == user.id:
        raise GameError("bad-request", "To leave, delete the team once you are alone.")
    target = _membership(session, team.id, target_id)
    if target is None:
        raise GameError("unknown-team", "That person is not in this team.")
    session.delete(target)
    session.flush()
    _ensure_default(session, target_id)


def set_default(session: Session, user: User, raw_team_id: str) -> None:
    _lock_user(session, user.id)
    team, _ = member_team(session, user, raw_team_id)
    session.execute(update(TeamMember).where(TeamMember.user_id == user.id, TeamMember.is_default).values(is_default=False))
    session.execute(update(TeamMember).where(TeamMember.user_id == user.id, TeamMember.team_id == team.id).values(is_default=True))
    session.flush()


def choose_solo(user: User) -> None:
    user.solo_chosen = True


# ---------------------------------------------------------------- invites


def create_invite(session: Session, user: User, raw_team_id: str, now: datetime) -> tuple[TeamInvite, str]:
    """A new single-use code. The plain code exists only in this return value: only its hash is stored."""
    team, member = member_team(session, user, raw_team_id, lock=True)
    _require_creator(member)
    if _count_members(session, team.id) >= MAX_MEMBERS:
        raise GameError("team-full", f"The team already has {MAX_MEMBERS} members.")
    live = session.scalar(
        select(func.count()).select_from(TeamInvite).where(
            TeamInvite.team_id == team.id, TeamInvite.used_at.is_(None), TeamInvite.revoked_at.is_(None), TeamInvite.expires_at > now
        )
    ) or 0
    if live >= MAX_LIVE_INVITES:
        raise GameError("invite-limit", f"The team already has {MAX_LIVE_INVITES} live invite codes. Wait for some to expire or revoke them.")
    for _ in range(5):  # a collision with a live or old code is astronomically unlikely, but costs only a retry
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        try:
            with session.begin_nested():
                invite = TeamInvite(
                    team_id=team.id, created_by=user.id, token_hash=hash_code(code), expires_at=now + INVITE_TTL, created_at=now
                )
                session.add(invite)
                session.flush()
            return invite, code
        except IntegrityError:
            continue
    raise RuntimeError("Could not generate a unique invite code.")


def revoke_invite(session: Session, user: User, raw_team_id: str, invite_id: uuid.UUID, now: datetime) -> None:
    team, member = member_team(session, user, raw_team_id, lock=True)
    _require_creator(member)
    invite = session.get(TeamInvite, invite_id)
    if invite is None or invite.team_id != team.id:
        raise GameError("invite-invalid", "That invite code does not exist.")
    if invite.used_at is None and invite.revoked_at is None:
        invite.revoked_at = now
        session.flush()


def join_team(session: Session, user: User, raw_code: object, now: datetime, ip: str) -> TeamSummary:
    # Every attempt counts, right or wrong, and is committed before anything can raise.
    rate_limit.check_and_hit(session, rate_limit.JOINS_PER_USER, str(user.id), now)
    session.commit()
    rate_limit.check_and_hit(session, rate_limit.JOINS_PER_IP, ip, now)
    session.commit()

    code = normalize_code(raw_code)
    wrong = GameError("invite-invalid", "That invite code is not right. Check it and try again.")
    if not _CODE_SHAPE.match(code):
        raise wrong
    found = session.scalar(select(TeamInvite).where(TeamInvite.token_hash == hash_code(code)))
    if found is None:
        raise wrong

    _lock_user(session, user.id)
    team = _lock_team(session, found.team_id)
    if team is None:
        raise wrong
    invite = session.execute(
        select(TeamInvite).where(TeamInvite.id == found.id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if invite is None:
        raise wrong
    if invite.revoked_at is not None:
        raise GameError("invite-revoked", "That invite code was cancelled. Ask for a new one.")
    if invite.used_at is not None:
        raise GameError("invite-used", "That invite code was already used. Ask for a new one.")
    if invite.expires_at <= now:
        raise GameError("invite-expired", "That invite code has expired. Ask for a new one.")
    if _membership(session, team.id, user.id) is not None:
        raise GameError("already-member", "You are already in this team.")
    if _count_memberships(session, user.id) >= MAX_TEAMS_PER_USER:
        raise GameError("team-limit", f"You can be in at most {MAX_TEAMS_PER_USER} teams. Leave one first.")
    if _count_members(session, team.id) >= MAX_MEMBERS:
        raise GameError("team-full", f"This team already has {MAX_MEMBERS} members.")

    invite.used_at, invite.used_by = now, user.id
    session.add(
        TeamMember(team_id=team.id, user_id=user.id, role="member", is_default=not _has_default(session, user.id), joined_at=now)
    )
    session.flush()
    return summary_of(session, user, team.id)
