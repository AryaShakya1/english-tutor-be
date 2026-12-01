"""Access tokens (signed JWTs) and refresh tokens (random opaque values, stored only as a hash)."""
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt

from app.config import get_settings

ALGORITHM = "HS256"
LEEWAY = timedelta(seconds=30)  # clock skew allowed when checking `exp`


class TokenError(Exception):
    """The access token is missing, malformed, tampered with or expired."""


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    jti: str
    issued_at: datetime
    expires_at: datetime


def issue_access_token(user_id: uuid.UUID, now: datetime) -> str:
    settings = get_settings()
    claims = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.access_token_ttl_seconds)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=ALGORITHM)


def verify_access_token(token: str, now: datetime) -> AccessClaims:
    """The claims of a valid token. `now` is the app's clock, so expiry is testable; PyJWT's own time checks are off."""
    try:
        data = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[ALGORITHM],  # never trust the token's own `alg` (rejects "none")
            options={"require": ["sub", "iat", "exp", "jti"], "verify_exp": False, "verify_iat": False, "verify_nbf": False},
        )
        expires_at = datetime.fromtimestamp(data["exp"], tz=now.tzinfo)
        if now > expires_at + LEEWAY:
            raise TokenError("The access token has expired.")
        return AccessClaims(
            user_id=uuid.UUID(data["sub"]),
            jti=str(data["jti"]),
            issued_at=datetime.fromtimestamp(data["iat"], tz=now.tzinfo),
            expires_at=expires_at,
        )
    except TokenError:
        raise
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError) as e:
        raise TokenError("The access token is not valid.") from e


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)  # 43 characters, 256 bits


def hash_refresh_token(token: str) -> str:
    """What the database stores. A leak of the table does not give anyone a usable cookie value."""
    return hashlib.sha256(token.encode()).hexdigest()
