"""Settings: change the name and username, and delete the account. The email is never changed here."""
import re
import unicodedata
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Team, TeamMember, User
from app.services.errors import GameError

NAME_MAX = 50
USERNAME_RE = re.compile(r"^[a-z0-9_]{3,20}$")


def clean_display_name(raw: Any) -> str:
    if not isinstance(raw, str):
        raise GameError("bad-request", "Enter your name.")
    name = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not name or len(name) > NAME_MAX:
        raise GameError("bad-request", f"Use 1 to {NAME_MAX} characters for your name.")
    if any(unicodedata.category(ch).startswith("C") or ch in "<>" for ch in name):
        raise GameError("bad-request", "Your name can't contain markup or control characters.")
    return name


def clean_username(raw: Any) -> str:
    username = raw.strip().lstrip("@").lower() if isinstance(raw, str) else ""
    if not USERNAME_RE.match(username):
        raise GameError("bad-request", "Use 3 to 20 letters, numbers or underscores for your username.")
    return username


def update_profile(session: Session, user: User, raw_name: Any, raw_username: Any) -> User:
    """Saves the name, and the username when it is given and different. A username someone else has is `username-taken`."""
    user.name = clean_display_name(raw_name)
    if raw_username in (None, ""):
        return user
    username = clean_username(raw_username)
    if username == user.username:
        return user
    taken = GameError("username-taken", "That username is taken. Try another.")
    if session.scalar(select(User.id).where(User.username == username, User.id != user.id)) is not None:
        raise taken
    try:
        with session.begin_nested():  # a savepoint: a simultaneous duplicate leaves the session usable
            user.username = username
            session.flush()
    except IntegrityError:
        raise taken from None
    return user


def delete_account(session: Session, user: User) -> None:
    """Removes the user and, through the database's cascades, their player, games, memberships and sessions.
    A team they created that still has other members blocks it: hand the team over by removing them first."""
    session.execute(select(User.id).where(User.id == user.id).with_for_update())
    blocking = session.scalar(
        select(Team.id)
        .where(Team.created_by == user.id, select(TeamMember.user_id).where(TeamMember.team_id == Team.id, TeamMember.user_id != user.id).exists())
        .limit(1)
    )
    if blocking is not None:
        raise GameError("team-not-empty", "Remove the other members from the teams you created, or delete those teams, before deleting your account.")
    session.delete(user)
    session.flush()
