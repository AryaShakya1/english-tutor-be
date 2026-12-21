"""Accounts and sessions: sign up, sign in (password or Google), refresh, sign out.

Nothing here knows about HTTP or cookies; the API layer turns an `AuthResult` into cookies.

Two things differ from the game services, on purpose:
  * Rate-limit counts are committed at once. `get_session` rolls back when a request raises, which would
    otherwise erase the very failures the limit exists to count.
  * A refresh that revokes a session family commits before it raises, for the same reason.
Everything else is left to the request's own commit.
"""
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AuthIdentity, Player, RefreshToken, User
from app.services import rate_limit, tokens, verification_service
from app.services.errors import GameError
from app.services.mailer import Mailer
from app.services.google_identity import GoogleClaims, IdTokenError, IdTokenVerifier
from app.services.passwords import hash_password, verify_password
from app.services.player_service import create_player_for_user

log = logging.getLogger("english_tutor")

MIN_PASSWORD, MAX_PASSWORD = 8, 128
MAX_NAME, MAX_EMAIL = 100, 320
TERMS_VERSION = "2026-12-21"  # bump with the text on the frontend's /terms page
TERMS_REQUIRED = "Agree to the Terms and Conditions to create an account."
EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")  # a sanity check, not a deliverability check

# A refresh token used again within this long of its first use is a second tab racing the first, not a thief.
REFRESH_GRACE = timedelta(seconds=10)
BAD_LOGIN = "Email or password is incorrect."
NOT_VERIFIED = "Confirm your email to log in. Check your inbox for the link."
MAIL_OFF = "Email is not available right now, so accounts cannot be confirmed. Try again later."


@dataclass(frozen=True)
class PendingVerification:
    """A password sign-up that has no session yet: the link in the email starts it."""

    email: str


@dataclass(frozen=True)
class AuthResult:
    user: User
    player: Player
    access_token: str
    # None when a refresh inside the grace window only renews the access token and leaves the refresh cookie alone.
    refresh_token: str | None


def check_signup_input(email: Any, password: Any, name: Any, accepted_terms: Any) -> tuple[str, str, str | None]:
    """The sign-up fields if they are usable, else a `bad-request` whose message says what to fix."""
    if not isinstance(email, str) or len(email.strip()) > MAX_EMAIL or not EMAIL_SHAPE.match(email.strip()):
        raise GameError("bad-request", "Enter a valid email address.")
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise GameError("bad-request", f"Use {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    if name is not None and (not isinstance(name, str) or len(name.strip()) > MAX_NAME):
        raise GameError("bad-request", f"Use {MAX_NAME} characters or fewer for the name.")
    if accepted_terms is not True:  # only a real `true`: not "true", 1 or a missing field
        raise GameError("bad-request", TERMS_REQUIRED)
    return email, password, name


def check_login_input(email: Any, password: Any) -> tuple[str, str]:
    """Rejects what cannot be a login at all (not text, empty, or too long to be a password we would have accepted)."""
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
        raise GameError("bad-request", "Enter your email and password.")
    if len(email.strip()) > MAX_EMAIL or len(password) > MAX_PASSWORD:
        raise GameError("bad-request", "Enter your email and password.")  # never hash something enormous
    return email, password


def check_verify_input(token: Any) -> str:
    if not isinstance(token, str):
        raise GameError("bad-request", "The link is missing its code.")
    return token


def check_resend_input(email: Any) -> str:
    if not isinstance(email, str) or len(email.strip()) > MAX_EMAIL or not EMAIL_SHAPE.match(email.strip()):
        raise GameError("bad-request", "Enter a valid email address.")
    return email


def check_google_input(credential: Any) -> str:
    if not isinstance(credential, str) or not credential.strip():
        raise GameError("bad-request", "Google sign-in did not send a credential.")
    return credential


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _clean_name(name: str | None) -> str | None:
    name = (name or "").strip()
    return name or None


def _count_attempt(session: Session, rule: rate_limit.Rule, key: str, now: datetime) -> None:
    rate_limit.check_and_hit(session, rule, key, now)
    session.commit()


def _start_session(
    session: Session, now: datetime, user: User, user_agent: str | None, family_id: uuid.UUID | None = None
) -> AuthResult:
    """A new refresh token (in `family_id`'s family, or a new one) plus a fresh access token for `user`."""
    raw = tokens.new_refresh_token()
    session.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id or uuid.uuid4(),
            token_hash=tokens.hash_refresh_token(raw),
            expires_at=now + timedelta(days=get_settings().refresh_token_ttl_days),
            user_agent=(user_agent or None) and user_agent[:255],
        )
    )
    _sync_account(user, now)
    session.flush()
    return AuthResult(user, user.player, tokens.issue_access_token(user.id, now), raw)


def _sync_account(user: User, now: datetime) -> None:
    """Whenever a session starts or renews: remember when, and make the role match SUPER_ADMIN_EMAILS."""
    user.last_login_at = now
    listed = user.email.lower() in get_settings().super_admin_set
    # Only a VERIFIED address can be promoted: anyone could otherwise register a listed address before its owner does.
    # An address is verified by opening the emailed link (password sign-up) or by Google sign-in. Demotion needs no flag.
    if listed and user.email_verified and user.role != "super_admin":
        user.role = "super_admin"
    elif not listed and user.role == "super_admin":
        user.role = "user"


def _revoke_family(session: Session, family_id: uuid.UUID, now: datetime) -> None:
    session.execute(
        update(RefreshToken).where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now)
    )


def _revoke_all(session: Session, user_id: uuid.UUID, now: datetime) -> None:
    session.execute(
        update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now)
    )


# ---------------------------------------------------------------- sign up and sign in


def signup(
    session: Session, now: datetime, *, mailer: Mailer, email: str, password: str, name: str | None, ip: str
) -> PendingVerification:
    """Creates the account and emails the link. No session starts: the address has to be confirmed first."""
    if not mailer.configured:  # before anything is stored: an account nobody can confirm is no use
        raise GameError("email-unavailable", MAIL_OFF)
    _count_attempt(session, rate_limit.ATTEMPTS_PER_IP, ip, now)
    _count_attempt(session, rate_limit.SIGNUPS_PER_IP, ip, now)
    user = User(
        email=normalize_email(email),
        password_hash=hash_password(password),
        name=_clean_name(name),
        terms_accepted_at=now,
        terms_version=TERMS_VERSION,
    )
    try:
        with session.begin_nested():  # a savepoint, so a duplicate leaves the session usable
            session.add(user)
            session.flush()
    except IntegrityError:  # the unique email index also settles two signups arriving at once
        raise GameError("email-taken", "That email already has an account. Log in instead.") from None
    session.add(AuthIdentity(user_id=user.id, provider="password", provider_user_id=str(user.id)))
    create_player_for_user(session, user)
    verification_service.reserve(session, user.email, now)  # also commits the new account
    verification_service.send_link(session, mailer, user, now)
    return PendingVerification(user.email)


def login(
    session: Session, now: datetime, *, mailer: Mailer, email: str, password: str, ip: str, user_agent: str | None
) -> AuthResult:
    _count_attempt(session, rate_limit.ATTEMPTS_PER_IP, ip, now)
    email = normalize_email(email)
    rate_limit.check(session, rate_limit.LOGIN_FAILURES_PER_EMAIL, email, now)  # also blocks the right password
    user = session.scalar(select(User).where(User.email == email))
    # Always exactly one verification, even for an unknown email or a Google-only account (see passwords.py).
    if not verify_password(password, user.password_hash if user else None) or user is None:
        rate_limit.hit(session, rate_limit.LOGIN_FAILURES_PER_EMAIL, email, now)
        session.commit()
        raise GameError("unauthorized", BAD_LOGIN)
    if not user.email_verified:  # the password was right, so this is the owner of the account (or someone who knows it)
        _ask_to_verify(session, now, mailer, user)
    return _start_session(session, now, user, user_agent)


def _ask_to_verify(session: Session, now: datetime, mailer: Mailer, user: User) -> None:
    """Sends a fresh link (unless today's allowance for the address is used up: the last link still works), then refuses."""
    if not mailer.configured:
        raise GameError("email-unavailable", MAIL_OFF)
    try:
        verification_service.reserve(session, user.email, now)
    except GameError:
        pass
    else:
        verification_service.send_link(session, mailer, user, now)
    raise GameError("email-not-verified", NOT_VERIFIED)


def verify_email(session: Session, now: datetime, *, raw_token: str, ip: str, user_agent: str | None) -> AuthResult:
    """A clicked link proves the address: verify it and sign the person in."""
    _count_attempt(session, rate_limit.ATTEMPTS_PER_IP, ip, now)
    user = verification_service.consume(session, now, raw_token)
    return _start_session(session, now, user, user_agent)


def resend_verification(session: Session, now: datetime, *, mailer: Mailer, email: str, ip: str) -> None:
    """Sends a new link if the address belongs to an unverified account. Answers the same either way."""
    if not mailer.configured:
        raise GameError("email-unavailable", MAIL_OFF)
    _count_attempt(session, rate_limit.ATTEMPTS_PER_IP, ip, now)
    email = normalize_email(email)
    verification_service.reserve(session, email, now)  # counted for any address, so the limit tells nothing about it
    user = session.scalar(select(User).where(User.email == email))
    if user is None or user.email_verified:
        return
    try:
        verification_service.send_link(session, mailer, user, now)
    except GameError:
        pass  # logged by send_link; the answer must not tell whether the address has an account


def google_sign_in(
    session: Session, now: datetime, *, verifier: IdTokenVerifier, credential: str, ip: str, user_agent: str | None
) -> AuthResult:
    """Signs in with a Google ID token, creating the account on first use.

    `NotConfigured` and `IdTokenUnavailable` from the verifier are not caught: they are not the user's fault.
    """
    _count_attempt(session, rate_limit.ATTEMPTS_PER_IP, ip, now)
    try:
        claims = verifier.verify(credential)
    except IdTokenError:
        raise GameError("unauthorized", "Google sign-in failed. Try again.") from None
    return _start_session(session, now, _user_for_google(session, now, claims), user_agent)


def _google_identity(session: Session, sub: str) -> AuthIdentity | None:
    return session.scalar(
        select(AuthIdentity).where(AuthIdentity.provider == "google", AuthIdentity.provider_user_id == sub)
    )


def _user_for_google(session: Session, now: datetime, claims: GoogleClaims) -> User:
    identity = _google_identity(session, claims.sub)
    if identity is not None:
        user = session.get(User, identity.user_id)
        assert user is not None  # the foreign key guarantees it
        user.picture = claims.picture  # Google's current answer: a new photo replaces the old, no photo clears it
        return user
    email = normalize_email(claims.email)
    user = session.scalar(select(User).where(User.email == email))
    try:
        with session.begin_nested():
            if user is None:
                user = User(
                    email=email,
                    name=_clean_name(claims.name),
                    email_verified=True,
                    picture=claims.picture,
                    terms_accepted_at=now,  # the screen says continuing means agreeing
                    terms_version=TERMS_VERSION,
                )
                session.add(user)
                session.flush()
                create_player_for_user(session, user)
            else:
                _take_over_email(session, now, user, claims)
            session.add(AuthIdentity(user_id=user.id, provider="google", provider_user_id=claims.sub))
            session.flush()
    except IntegrityError:
        # The same Google account signed in twice at once and the other request won: use what it created.
        identity = _google_identity(session, claims.sub)
        if identity is None:
            raise
        user = session.get(User, identity.user_id)
        assert user is not None
    return user


def _take_over_email(session: Session, now: datetime, user: User, claims: GoogleClaims) -> None:
    """Google has proven the address is theirs, so the account that has it becomes theirs too.

    A password account stays unverified until its emailed link is opened. If it is unverified, whoever registered the
    address with a password may be someone else, so that password is deleted and the sessions it started are ended.
    """
    if not user.email_verified:
        if user.password_hash is not None:
            user.password_hash = None
            _revoke_all(session, user.id, now)
        verification_service.purge(session, user.id)  # their links must not work after the password is gone
        user.email_verified = True
    if user.name is None:
        user.name = _clean_name(claims.name)
    user.picture = claims.picture


# ---------------------------------------------------------------- sessions


def refresh(session: Session, now: datetime, *, raw_token: str, user_agent: str | None) -> AuthResult:
    """Swaps a refresh token for a new one (same family) and a new access token.

    A token that was already used and shows up again after the grace window means two parties hold it: the whole
    family is revoked.
    """
    row = session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == tokens.hash_refresh_token(raw_token)).with_for_update()
    )  # the row lock makes two simultaneous refreshes take turns, so the second sees `used_at`
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        raise GameError("unauthorized", "Your session has ended. Log in again.")
    user = session.get(User, row.user_id)
    assert user is not None  # the foreign key guarantees it
    if not user.email_verified:  # a session from before email verification: log in again, which asks for the link
        _revoke_family(session, row.family_id, now)
        session.commit()
        raise GameError("unauthorized", "Your session has ended. Log in again.")
    if row.used_at is not None:
        if now - row.used_at <= REFRESH_GRACE:
            # A second tab that sent the old cookie just before the first one's answer arrived. Renew the access
            # token only; the refresh cookie, which the first answer already replaced, is left alone.
            return AuthResult(user, user.player, tokens.issue_access_token(user.id, now), None)
        _revoke_family(session, row.family_id, now)
        session.commit()
        log.warning("Refresh token reuse for user %s: the session family was revoked.", user.id)
        raise GameError("unauthorized", "Your session has ended. Log in again.")
    row.used_at = now
    return _start_session(session, now, user, user_agent, family_id=row.family_id)


def logout(session: Session, now: datetime, *, raw_token: str) -> None:
    """Ends the session this token belongs to. Unknown or already revoked tokens are fine: the user is signed out either way."""
    row = session.scalar(select(RefreshToken).where(RefreshToken.token_hash == tokens.hash_refresh_token(raw_token)))
    if row is not None:
        _revoke_family(session, row.family_id, now)


def logout_all(session: Session, now: datetime, *, user_id: uuid.UUID) -> None:
    _revoke_all(session, user_id, now)
