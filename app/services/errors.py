from typing import Literal

Code = Literal[
    "bad-request", "not-a-word", "unknown-puzzle", "unauthorized", "forbidden", "email-taken", "rate-limited",
    "daily-limit", "no-new-words", "not-scheduled",
    "unknown-team", "invite-invalid", "invite-expired", "invite-used", "invite-revoked", "invite-limit",
    "already-member", "team-limit", "team-full", "name-taken", "team-not-empty", "creator-cannot-leave",
    "invite-wrong-account", "email-unavailable", "email-failed", "puzzle-changed",
    "email-not-verified", "verification-invalid", "username-taken",
]

# HTTP status for each error code; the API layer maps with this.
STATUS: dict[str, int] = {
    "bad-request": 400,
    "verification-invalid": 400,
    "unauthorized": 401,
    "forbidden": 403,
    "email-not-verified": 403,
    "invite-wrong-account": 403,
    "unknown-puzzle": 404,
    "email-taken": 409,
    "daily-limit": 409,
    "puzzle-changed": 409,
    "no-new-words": 409,
    "not-scheduled": 409,
    "unknown-team": 404,
    "invite-invalid": 404,
    "invite-expired": 409,
    "invite-used": 409,
    "invite-revoked": 409,
    "invite-limit": 409,
    "already-member": 409,
    "team-limit": 409,
    "team-full": 409,
    "name-taken": 409,
    "username-taken": 409,
    "team-not-empty": 409,
    "creator-cannot-leave": 409,
    "not-a-word": 422,
    "rate-limited": 429,
    "email-failed": 502,
    "email-unavailable": 503,
}


class GameError(Exception):
    """A request the game refuses. `message` is written for players."""

    def __init__(self, code: Code, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
