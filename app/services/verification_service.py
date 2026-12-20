"""Email verification links: issue one, send it, and turn a clicked one into a verified address.

The token is random, single use and stored only as the keyed hash `team_service.hash_code` makes, so a leaked table
cannot be used to verify anyone. The raw token exists in the emailed link and nowhere else; nothing here logs it.

Two things differ from the game services, on purpose:
  * The per-address count is committed at once (`get_session` rolls back when a request raises).
  * The link is committed before the email names it, so a link nobody can use is never sent.
"""
import logging
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import EmailVerification, User
from app.services import rate_limit
from app.services.errors import GameError
from app.services.mailer import VERIFY_HOURS, MailError, Mailer, build_verification_message, verification_link
from app.services.team_service import hash_code

log = logging.getLogger("english_tutor")

VERIFY_TTL = timedelta(hours=VERIFY_HOURS)
INVALID = "This link doesn't work. It may have expired or already been used."


def purge(session: Session, user_id: uuid.UUID) -> None:
    """Forgets every link of one user, so none of them works any more."""
    session.execute(delete(EmailVerification).where(EmailVerification.user_id == user_id))


def issue(session: Session, user: User, now: datetime) -> str:
    """A new link for `user`; links sent earlier stop working. Returns the raw token (for the email only)."""
    purge(session, user.id)
    token = secrets.token_urlsafe(32)
    session.add(EmailVerification(user_id=user.id, token_hash=hash_code(token), expires_at=now + VERIFY_TTL, created_at=now))
    session.flush()
    return token


def reserve(session: Session, email: str, now: datetime) -> None:
    """Counts one verification email for this address, or raises `rate-limited` when today's allowance is used up."""
    rate_limit.check_and_hit(session, rate_limit.VERIFICATION_EMAILS_PER_ADDRESS, email, now)
    session.commit()


def send_link(session: Session, mailer: Mailer, user: User, now: datetime) -> None:
    """Issues a link, commits it, then emails it. Any send failure is `email-failed`; the account and link stay."""
    token = issue(session, user, now)
    session.commit()
    message = build_verification_message(user.name, verification_link(get_settings().app_base_url, token))
    try:
        mailer.send(user.email, message)
    except Exception as e:  # MailError, or anything else: either way the person has no link
        log.warning("Verification email could not be sent via %s: %s", mailer.name, e if isinstance(e, MailError) else type(e).__name__)
        raise GameError("email-failed", "We could not send the email. Please try again.") from None


def consume(session: Session, now: datetime, raw_token: str) -> User:
    """Marks the link used and the address verified. Unknown, used and expired links all answer the same way."""
    row = session.scalar(
        select(EmailVerification).where(EmailVerification.token_hash == hash_code(raw_token)).with_for_update()
    )  # the row lock makes two simultaneous clicks take turns, so the second sees `used_at`
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise GameError("verification-invalid", INVALID)
    user = session.get(User, row.user_id)
    assert user is not None  # the foreign key guarantees it
    row.used_at = now
    user.email_verified = True
    return user
