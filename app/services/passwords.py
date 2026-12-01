"""Password hashing. Argon2id with the library's default parameters; nothing else in the app touches a password."""
from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


@cache
def _dummy_hash() -> str:
    return _hasher.hash("a password nobody has")


def verify_password(password: str, password_hash: str | None) -> bool:
    """True if `password` matches the hash.

    With no hash (an unknown email, or an account that only has Google) it still does one full verification
    against a dummy hash, so the answer takes as long as a real one and does not reveal whether the account exists.
    """
    try:
        _hasher.verify(password_hash or _dummy_hash(), password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None
