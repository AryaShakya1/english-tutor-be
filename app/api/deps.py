from datetime import datetime
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.api.cookies import ACCESS_COOKIE
from app.config import get_settings
from app.db.models import Player, User
from app.db.session import get_session
from app.domain.clock import npt_day_number
from app.services import tokens
from app.services.errors import GameError
from app.services.tokens import TokenError


def client_ip(request: Request) -> str:
    """The address rate limits are counted against.

    With TRUSTED_PROXY_HOPS = n, the client is the n-th entry from the right of X-Forwarded-For: the one the
    first trusted proxy wrote. Entries further left were supplied by the caller and are never believed. With 0,
    or a header shorter than n, the socket address is used.
    """
    hops = get_settings().trusted_proxy_hops
    if hops > 0:
        chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(chain) >= hops:
            return chain[-hops][:64]
    return (request.client.host if request.client else "unknown")[:64]


def get_now(request: Request) -> datetime:
    return request.app.state.now()


def get_today(now: datetime = Depends(get_now)) -> int:
    """Today's day number on the Nepal calendar, by the server's clock."""
    return npt_day_number(now)


def current_user(
    request: Request, session: Session = Depends(get_session), now: datetime = Depends(get_now)
) -> User:
    """The signed-in user, from the access cookie. Never creates anything: no valid token means 401."""
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise GameError("unauthorized", "Log in to continue.")
    try:
        claims = tokens.verify_access_token(token, now)
    except TokenError:
        raise GameError("unauthorized", "Your session has ended. Log in again.") from None
    user = session.get(User, claims.user_id)  # a deleted user's token stops working here
    if user is None:
        raise GameError("unauthorized", "Your session has ended. Log in again.")
    return user


def require_super_admin(user: User = Depends(current_user)) -> User:
    """Only a super admin. The role is read from the database on every request, never from the token, so taking
    someone off SUPER_ADMIN_EMAILS (and their next session renewal) ends their access without waiting for a token to expire."""
    if user.role != "super_admin":
        raise GameError("forbidden", "You do not have access to this page.")
    return user


def current_player(user: User = Depends(current_user)) -> Player:
    """The player (progress) of the signed-in user. Every game, word and stats route depends on this."""
    if user.player is None:
        raise RuntimeError(f"User {user.id} has no player.")  # signup always creates one, so this is a bug
    return user.player


def require_same_origin(request: Request) -> None:
    """CSRF defence for state-changing routes, on top of SameSite=Lax.

    A browser request that names an Origin must name this site. The browser reaches us through the frontend's
    /api rewrite, so "this site" is X-Forwarded-Host when present, else Host. A request with no Origin header
    (curl, tests, server-to-server) is let through: SameSite already keeps browsers from sending the cookie
    cross-site, and a non-browser caller has no cookie to abuse. A body must be JSON, which a plain HTML form
    cannot send.
    """
    origin = request.headers.get("origin")
    if origin is not None:
        site = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
        if urlsplit(origin).netloc.lower() != site.lower():
            raise GameError("forbidden", "This request did not come from this site.")
    has_body = request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers
    if has_body and request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise GameError("bad-request", "Send the request as JSON.")
