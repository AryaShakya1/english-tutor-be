"""Fixed-window rate limits for sign-in and sign-up, counted in Postgres so every app instance agrees.

A window is a fixed slot of the clock (for 15 minutes: :00-:15, :15-:30, ...), not a sliding one, so a burst
that straddles a boundary can briefly get twice the limit. That is accepted for a brute-force guard.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import AuthAttempt
from app.services.errors import GameError


@dataclass(frozen=True)
class Rule:
    scope: str
    limit: int
    window: timedelta


LOGIN_FAILURES_PER_EMAIL = Rule("login-email", 5, timedelta(minutes=15))
ATTEMPTS_PER_IP = Rule("auth-ip", 20, timedelta(minutes=15))
SIGNUPS_PER_IP = Rule("signup-ip", 10, timedelta(hours=1))
JOINS_PER_USER = Rule("join-user", 10, timedelta(minutes=15))
JOINS_PER_IP = Rule("join-ip", 30, timedelta(minutes=15))
# Invite emails: a team cannot be used to flood anyone, and one inbox cannot be flooded from many teams.
EMAIL_INVITES_PER_TEAM = Rule("email-invite-team", 20, timedelta(days=1))
EMAIL_INVITES_PER_ADDRESS = Rule("email-invite-addr", 5, timedelta(days=1))
# Verification emails: one inbox cannot be flooded, whichever of signup, login or resend asks for the link.
VERIFICATION_EMAILS_PER_ADDRESS = Rule("verify-email-addr", 5, timedelta(days=1))
# Per sender too: deleting and re-creating teams must not reset the team allowance.
EMAIL_INVITES_PER_USER = Rule("email-invite-user", 30, timedelta(days=1))


def _window_start(rule: Rule, now: datetime) -> datetime:
    seconds = int(rule.window.total_seconds())
    return datetime.fromtimestamp(int(now.timestamp()) // seconds * seconds, tz=UTC)


def count(session: Session, rule: Rule, key: str, now: datetime) -> int:
    n = session.scalar(
        select(AuthAttempt.count).where(
            AuthAttempt.scope == rule.scope, AuthAttempt.key == key, AuthAttempt.window_start == _window_start(rule, now)
        )
    )
    return n or 0


def hit(session: Session, rule: Rule, key: str, now: datetime) -> int:
    """Counts one more event for `key` in the current window and returns the new total (atomic across instances)."""
    stmt = pg_insert(AuthAttempt).values(scope=rule.scope, key=key, window_start=_window_start(rule, now), count=1)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_auth_attempts_scope_key_window", set_={"count": AuthAttempt.count + 1}
    ).returning(AuthAttempt.count)
    return session.execute(stmt).scalar_one()


def too_many() -> GameError:
    return GameError("rate-limited", "Too many attempts. Wait a few minutes and try again.")


def check(session: Session, rule: Rule, key: str, now: datetime) -> None:
    """Raises `rate-limited` when `key` has already used up the rule's limit in this window."""
    if count(session, rule, key, now) >= rule.limit:
        raise too_many()


def check_and_hit(session: Session, rule: Rule, key: str, now: datetime) -> None:
    """For limits on attempts: counts this one, and refuses it if that goes over the limit.

    Counting first and comparing the returned total keeps the limit exact when requests arrive together.
    """
    if hit(session, rule, key, now) > rule.limit:
        raise too_many()
