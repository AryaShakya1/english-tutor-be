from typing import Literal

Code = Literal[
    "bad-request", "not-a-word", "unknown-puzzle", "unauthorized", "forbidden", "email-taken", "rate-limited"
]

# HTTP status for each error code; the API layer maps with this.
STATUS: dict[str, int] = {
    "bad-request": 400,
    "unauthorized": 401,
    "forbidden": 403,
    "unknown-puzzle": 404,
    "email-taken": 409,
    "not-a-word": 422,
    "rate-limited": 429,
}


class GameError(Exception):
    """A request the game refuses. `message` is written for players."""

    def __init__(self, code: Code, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
