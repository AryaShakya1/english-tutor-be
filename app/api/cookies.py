"""The two session cookies. The browser holds them; frontend JavaScript never sees a token (both are HttpOnly)."""
from fastapi import Response

from app.config import get_settings

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
# The access cookie goes with every API call; the refresh cookie only to the auth routes that use it.
ACCESS_PATH = "/api"
REFRESH_PATH = "/api/auth"


def set_session_cookies(response: Response, access: str, refresh: str | None) -> None:
    """Sets the access cookie, and the refresh cookie unless `refresh` is None (a refresh that only renewed access)."""
    settings = get_settings()
    response.set_cookie(
        ACCESS_COOKIE, access, max_age=settings.access_token_ttl_seconds, path=ACCESS_PATH,
        httponly=True, samesite="lax", secure=settings.cookie_secure,
    )
    if refresh is not None:
        response.set_cookie(
            REFRESH_COOKIE, refresh, max_age=settings.refresh_token_ttl_days * 86400, path=REFRESH_PATH,
            httponly=True, samesite="lax", secure=settings.cookie_secure,
        )


def clear_session_cookies(response: Response) -> None:
    """Expires both cookies. A cookie is only removed by a Set-Cookie with the same path."""
    secure = get_settings().cookie_secure
    response.delete_cookie(ACCESS_COOKIE, path=ACCESS_PATH, httponly=True, samesite="lax", secure=secure)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH, httponly=True, samesite="lax", secure=secure)
