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
from app.services import rate_limit, team_event_service
from app.services.errors import GameError

MAX_TEAMS_PER_USER = 3
MAX_MEMBERS = 12
MAX_LIVE_INVITES = 10
INVITE_TTL = timedelta(minutes=10)
EMAIL_INVITE_TTL = timedelta(days=3)
NAME_MIN, NAME_MAX = 3, 40
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: unambiguous when read aloud or copied by hand
CODE_LENGTH = 6
_ALLOWED_PUNCTUATION = " .,'&!?()-_"
_CODE_SHAPE = re.compile(f"^[{CODE_ALPHABET}]{{{CODE_LENGTH}}}$")
# The same address rule as sign-up (auth_service), repeated because auth_service imports player_service, which imports this module.
_EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL = 320
_TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")  # token_urlsafe(32) is 43 characters; anything else is not ours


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


@dataclass(frozen=True)
class InvitePreview:
    team_name: str
    inviter_name: str | None
    member_count: int
    expires_at: datetime
    max_members: int = MAX_MEMBERS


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


def _invite_scope(member: TeamMember) -> str:
    """Whose invites this member may list and cancel: every invite in the team for the creator, only their own otherwise.
    Making an invite needs no rights beyond being in the team (`member_team` already answers 404 to everyone else)."""
    return "all" if member.role == "creator" else "own"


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
    team_event_service.record(session, user.id, "joined", {"via": "created"}, "", now, only_team=team.id)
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


def _revoke_live_invites_of(session: Session, team_id: uuid.UUID, user_id: uuid.UUID, now: datetime) -> None:
    """Whoever leaves or is removed takes their unused invites with them, so nobody joins on a former member's say-so."""
    session.execute(
        update(TeamInvite)
        .where(TeamInvite.team_id == team_id, TeamInvite.created_by == user_id, TeamInvite.used_at.is_(None), TeamInvite.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def leave_team(session: Session, user: User, raw_team_id: str, now: datetime) -> None:
    _lock_user(session, user.id)
    team, member = member_team(session, user, raw_team_id, lock=True)
    if member.role == "creator":
        if _count_members(session, team.id) > 1:
            raise GameError("creator-cannot-leave", "Remove the other members first, or delete the team once you are alone.")
        session.delete(team)  # a creator alone in the team leaving is the same as deleting it
    else:
        _revoke_live_invites_of(session, team.id, user.id, now)
        team_event_service.remove_user_events(session, team.id, user.id)
        session.delete(member)
    session.flush()
    _ensure_default(session, user.id)


def remove_member(session: Session, user: User, raw_team_id: str, target_id: uuid.UUID, now: datetime) -> None:
    _lock_user_if_any(session, target_id)  # the person losing the team: their default may move
    team, member = member_team(session, user, raw_team_id, lock=True)
    _require_creator(member)
    if target_id == user.id:
        raise GameError("bad-request", "To leave, delete the team once you are alone.")
    target = _membership(session, team.id, target_id)
    if target is None:
        raise GameError("unknown-team", "That person is not in this team.")
    _revoke_live_invites_of(session, team.id, target_id, now)
    team_event_service.remove_user_events(session, team.id, target_id)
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
    _lock_user(session, user.id)  # user, then team, then invite: the new invite row points at this user, and a leave locks the user first
    team, _ = member_team(session, user, raw_team_id, lock=True)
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
    invite = session.get(TeamInvite, invite_id)
    # Someone else's invite answers exactly like one that does not exist, so a member cannot probe for other people's invites.
    if invite is None or invite.team_id != team.id or (_invite_scope(member) == "own" and invite.created_by != user.id):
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
    return _enter_team(session, user, team, invite, now)


def _enter_team(session: Session, user: User, team: Team, invite: TeamInvite, now: datetime, via: str = "code") -> TeamSummary:
    """The rest of a join, shared by codes and emailed links. The user, team and invite rows are already locked and the
    invite is known to be live; a refusal here leaves the invite unused."""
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
    team_event_service.record(session, user.id, "joined", {"via": via}, "", now, only_team=team.id)
    return summary_of(session, user, team.id)


# ---------------------------------------------------------------- email invites (a link sent to one address, 3 days)


def _clean_email(raw: object) -> str:
    if not isinstance(raw, str) or len(raw.strip()) > MAX_EMAIL or not _EMAIL_SHAPE.match(raw.strip()):
        raise GameError("bad-request", "Enter a valid email address.")
    return raw.strip().lower()


def _count_live_invites(session: Session, team_id: uuid.UUID, now: datetime) -> int:
    return session.scalar(
        select(func.count()).select_from(TeamInvite).where(
            TeamInvite.team_id == team_id, TeamInvite.used_at.is_(None), TeamInvite.revoked_at.is_(None), TeamInvite.expires_at > now
        )
    ) or 0


def _count_send(session: Session, rule: rate_limit.Rule, key: str, now: datetime) -> None:
    """Counts one send and commits the count at once (a later refusal would otherwise roll it back)."""
    if rate_limit.hit(session, rule, key, now) > rule.limit:
        session.commit()
        raise GameError("rate-limited", "You have sent a lot of invites. Try again tomorrow.")
    session.commit()


def create_email_invite(session: Session, user: User, raw_team_id: str, raw_email: object, now: datetime) -> tuple[TeamInvite, str, str]:
    """A new emailed invite: (invite, the secret token, the team's name). Only the token's keyed hash is stored; the token
    exists in this return value alone and goes straight into the email. Sending is the caller's job, after the commit."""
    email = _clean_email(raw_email)
    team, _ = member_team(session, user, raw_team_id)  # before counting, so an outsider (404) cannot use up the team's allowance
    _count_send(session, rate_limit.EMAIL_INVITES_PER_USER, str(user.id), now)
    _count_send(session, rate_limit.EMAIL_INVITES_PER_TEAM, str(team.id), now)
    _count_send(session, rate_limit.EMAIL_INVITES_PER_ADDRESS, email, now)

    _lock_user(session, user.id)  # same order as everywhere: user, then team, then invite
    team, _ = member_team(session, user, raw_team_id, lock=True)  # the commits above released every lock: look again
    if _count_members(session, team.id) >= MAX_MEMBERS:
        raise GameError("team-full", f"The team already has {MAX_MEMBERS} members.")
    invited = session.scalar(select(User.id).where(User.email == email))
    if invited is not None and _membership(session, team.id, invited) is not None:
        raise GameError("already-member", "That person is already in this team.")

    # Inviting an address again replaces its earlier invite, expired or not (the unique index counts it as live until revoked).
    session.execute(
        update(TeamInvite)
        .where(TeamInvite.team_id == team.id, TeamInvite.kind == "email", TeamInvite.email == email,
               TeamInvite.used_at.is_(None), TeamInvite.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    session.flush()
    if _count_live_invites(session, team.id, now) >= MAX_LIVE_INVITES:
        raise GameError("invite-limit", f"The team already has {MAX_LIVE_INVITES} open invites. Cancel one first.")
    token = secrets.token_urlsafe(32)
    invite = TeamInvite(
        team_id=team.id, created_by=user.id, token_hash=hash_code(token), kind="email", email=email,
        expires_at=now + EMAIL_INVITE_TTL, created_at=now,
    )
    session.add(invite)
    session.flush()
    return invite, token, team.name


def revoke_after_failed_send(session: Session, invite_id: uuid.UUID, now: datetime) -> None:
    """The email could not be sent: the invite must not stay live with nobody holding its link."""
    session.execute(update(TeamInvite).where(TeamInvite.id == invite_id, TeamInvite.used_at.is_(None)).values(revoked_at=now))
    session.flush()


def list_email_invites(session: Session, user: User, raw_team_id: str, now: datetime) -> list[TeamInvite]:
    """The open email invites this member may see, oldest first: all of the team's for the creator, only their own for a member.
    Used, cancelled and expired ones are not listed."""
    team, member = member_team(session, user, raw_team_id)
    query = select(TeamInvite).where(
        TeamInvite.team_id == team.id, TeamInvite.kind == "email", TeamInvite.used_at.is_(None),
        TeamInvite.revoked_at.is_(None), TeamInvite.expires_at > now,
    )
    if _invite_scope(member) == "own":
        query = query.where(TeamInvite.created_by == user.id)
    return list(session.scalars(query.order_by(TeamInvite.created_at, TeamInvite.id)))


def _invalid_link() -> GameError:
    return GameError("invite-invalid", "This invite link is not valid. Check the link in your email, or ask for a new invite.")


def _find_email_invite(session: Session, token: str) -> TeamInvite:
    if not isinstance(token, str) or not _TOKEN_SHAPE.match(token):
        raise _invalid_link()
    invite = session.scalar(select(TeamInvite).where(TeamInvite.token_hash == hash_code(token), TeamInvite.kind == "email"))
    if invite is None:
        raise _invalid_link()
    return invite


def _require_open_for(invite: TeamInvite, user: User, now: datetime) -> None:
    """Why this person cannot use this invite right now, as an error; returns when they can."""
    if invite.revoked_at is not None:
        raise GameError("invite-revoked", "This invite was cancelled. Ask the person who invited you for a new one.")
    if invite.used_at is not None:
        raise GameError("invite-used", "This invite was already used. Each invite works once. Ask the person who invited you for a new one.")
    if invite.expires_at <= now:
        raise GameError("invite-expired", "This invite has expired. Invites last 3 days. Ask the person who invited you to send a new one.")
    if invite.email != user.email.lower():
        raise GameError(
            "invite-wrong-account",
            "This invite was sent to a different email address. Log out and sign in with the address that received it.",
        )


def preview_email_invite(session: Session, user: User, token: str, now: datetime) -> InvitePreview:
    invite = _find_email_invite(session, token)
    _require_open_for(invite, user, now)
    if _membership(session, invite.team_id, user.id) is not None:
        raise GameError("already-member", "You are already in this team.")
    team = session.get(Team, invite.team_id)
    inviter = session.get(User, invite.created_by)
    return InvitePreview(
        team_name=team.name, inviter_name=inviter.name if inviter else None,
        member_count=_count_members(session, team.id), expires_at=invite.expires_at,
    )


def accept_email_invite(session: Session, user: User, token: str, now: datetime, ip: str) -> TeamSummary:
    # Every attempt counts, right or wrong, and is committed before anything can raise (like join codes).
    rate_limit.check_and_hit(session, rate_limit.JOINS_PER_USER, str(user.id), now)
    session.commit()
    rate_limit.check_and_hit(session, rate_limit.JOINS_PER_IP, ip, now)
    session.commit()

    found = _find_email_invite(session, token)
    _lock_user(session, user.id)
    team = _lock_team(session, found.team_id)
    if team is None:
        raise _invalid_link()
    invite = session.execute(
        select(TeamInvite).where(TeamInvite.id == found.id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if invite is None:
        raise _invalid_link()
    _require_open_for(invite, user, now)
    return _enter_team(session, user, team, invite, now, via="email")
