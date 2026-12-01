"""Checking a Google ID token. `auth_service` depends on the `IdTokenVerifier` Protocol, not on google-auth."""
from dataclasses import dataclass
from typing import Any, Protocol

from google.auth import exceptions as google_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from app.config import get_settings


class IdTokenError(Exception):
    """The token is not a valid, verified Google sign-in for this app."""


class NotConfigured(Exception):
    """No GOOGLE_CLIENT_ID is set, so Google sign-in is switched off."""


class IdTokenUnavailable(Exception):
    """Google's signing keys could not be fetched; the token itself was not judged."""


@dataclass(frozen=True)
class GoogleClaims:
    sub: str
    email: str
    name: str | None
    picture: str | None = None  # the profile picture's https link, or None when Google sent none or an unusable one


class IdTokenVerifier(Protocol):
    def verify(self, credential: str) -> GoogleClaims:
        """The claims of a valid token, or raise IdTokenError, NotConfigured or IdTokenUnavailable."""
        ...


class GoogleIdTokenVerifier:
    """Verifies signature, audience (our client id), issuer and expiry with google-auth, then insists on a verified email."""

    def __init__(self, client_id: str, request: Any = None):
        self._client_id = client_id.strip()
        self._request = request  # tests pass a fake that serves their own signing keys

    def verify(self, credential: str) -> GoogleClaims:
        if not self._client_id:
            # google-auth skips the audience check when it is None, so never go on without a client id.
            raise NotConfigured("GOOGLE_CLIENT_ID is not set.")
        try:
            info = id_token.verify_oauth2_token(
                credential, self._request or google_requests.Request(), self._client_id, clock_skew_in_seconds=30
            )
        except google_exceptions.TransportError as e:
            raise IdTokenUnavailable("Could not reach Google to check the sign-in.") from e
        except (ValueError, google_exceptions.GoogleAuthError) as e:
            raise IdTokenError("The Google sign-in is not valid.") from e
        if info.get("email_verified") not in (True, "true"):
            raise IdTokenError("The Google account's email is not verified.")
        sub, email = info.get("sub"), info.get("email")
        if not isinstance(sub, str) or not sub or not isinstance(email, str) or not email:
            raise IdTokenError("The Google sign-in has no account id or email.")
        name = info.get("name")
        return GoogleClaims(
            sub=sub,
            email=email,
            name=name if isinstance(name, str) and name.strip() else None,
            picture=_safe_picture(info.get("picture")),
        )


MAX_PICTURE_LENGTH = 2048  # the length of users.picture


def _safe_picture(value: object) -> str | None:
    """The picture link if it is one we will store and show: a plain https link of sensible length, else None.

    A bad picture never fails a sign-in; the person simply has no picture.
    """
    if not isinstance(value, str) or len(value) > MAX_PICTURE_LENGTH:
        return None
    if not value.startswith("https://") or len(value) <= len("https://"):
        return None
    if any(c.isspace() or ord(c) < 32 for c in value):
        return None
    return value


def get_id_token_verifier() -> IdTokenVerifier:
    """FastAPI dependency; tests replace it with a fake."""
    return GoogleIdTokenVerifier(get_settings().google_client_id)
