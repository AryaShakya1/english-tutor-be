"""Access JWTs and refresh-token hashing (TC-A19; the hashing half of TC-A22)."""
import re
import uuid
from datetime import timedelta

import jwt
import pytest

from app.config import get_settings
from app.services import tokens
from app.services.tokens import TokenError
from tests.conftest import DEFAULT_NOW

USER = uuid.UUID("11111111-1111-4111-8111-111111111111")


def claims_of(token: str) -> dict:
    return jwt.decode(token, options={"verify_signature": False})


def test_a_token_carries_the_documented_claims_and_verifies():  # TC-A19
    token = tokens.issue_access_token(USER, DEFAULT_NOW)
    raw = claims_of(token)
    assert set(raw) == {"sub", "iat", "exp", "jti"}
    assert raw["sub"] == str(USER) and raw["exp"] - raw["iat"] == 900
    assert jwt.get_unverified_header(token)["alg"] == "HS256"
    got = tokens.verify_access_token(token, DEFAULT_NOW)
    assert got.user_id == USER and got.jti == raw["jti"]
    assert got.expires_at == DEFAULT_NOW + timedelta(seconds=900)


def test_every_token_has_its_own_jti():
    a, b = (claims_of(tokens.issue_access_token(USER, DEFAULT_NOW))["jti"] for _ in range(2))
    assert a != b


def test_a_token_is_valid_until_it_expires_plus_the_leeway():  # TC-A19
    token = tokens.issue_access_token(USER, DEFAULT_NOW)
    tokens.verify_access_token(token, DEFAULT_NOW + timedelta(minutes=14, seconds=59))
    tokens.verify_access_token(token, DEFAULT_NOW + timedelta(minutes=15, seconds=20))  # inside the 30 s leeway
    with pytest.raises(TokenError, match="expired"):
        tokens.verify_access_token(token, DEFAULT_NOW + timedelta(minutes=15, seconds=31))


def test_the_lifetime_comes_from_settings(monkeypatch, settings_cache):  # TC-A21 (token half)
    monkeypatch.setenv("ACCESS_TOKEN_TTL_SECONDS", "60")
    raw = claims_of(tokens.issue_access_token(USER, DEFAULT_NOW))
    assert raw["exp"] - raw["iat"] == 60


def sign(claims: dict, key=None, algorithm="HS256") -> str:
    return jwt.encode(claims, key if key is not None else get_settings().jwt_secret, algorithm=algorithm)


def good_claims() -> dict:
    return {
        "sub": str(USER),
        "iat": int(DEFAULT_NOW.timestamp()),
        "exp": int((DEFAULT_NOW + timedelta(minutes=15)).timestamp()),
        "jti": "abc",
    }


def test_a_flipped_signature_is_rejected():  # TC-A34
    token = tokens.issue_access_token(USER, DEFAULT_NOW)
    head, body, sig = token.split(".")
    flipped = sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")
    with pytest.raises(TokenError):
        tokens.verify_access_token(f"{head}.{body}.{flipped}", DEFAULT_NOW)


def test_a_token_signed_with_another_secret_is_rejected():  # TC-A34
    with pytest.raises(TokenError):
        tokens.verify_access_token(sign(good_claims(), key="some-other-secret-0123456789012345"), DEFAULT_NOW)


def test_an_unsigned_alg_none_token_is_rejected():  # TC-A34
    unsigned = jwt.encode(good_claims(), None, algorithm="none")
    with pytest.raises(TokenError):
        tokens.verify_access_token(unsigned, DEFAULT_NOW)


def test_a_token_with_another_algorithm_is_rejected():  # TC-A34
    with pytest.raises(TokenError):
        tokens.verify_access_token(sign(good_claims(), algorithm="HS512"), DEFAULT_NOW)


@pytest.mark.parametrize("missing", ["sub", "iat", "exp", "jti"])
def test_a_token_without_a_required_claim_is_rejected(missing):
    claims = good_claims()
    del claims[missing]
    with pytest.raises(TokenError):
        tokens.verify_access_token(sign(claims), DEFAULT_NOW)


@pytest.mark.parametrize("bad", ["", "abc", "a.b.c", "Bearer x"])
def test_garbage_is_rejected(bad):
    with pytest.raises(TokenError):
        tokens.verify_access_token(bad, DEFAULT_NOW)


def test_a_subject_that_is_not_a_uuid_is_rejected():
    with pytest.raises(TokenError):
        tokens.verify_access_token(sign({**good_claims(), "sub": "not-a-uuid"}), DEFAULT_NOW)


def test_refresh_tokens_are_random_and_only_their_hash_is_stored():  # TC-A22 (hashing half)
    a, b = tokens.new_refresh_token(), tokens.new_refresh_token()
    assert a != b and len(a) == 43
    digest = tokens.hash_refresh_token(a)
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert digest != a and a not in digest
    assert digest == tokens.hash_refresh_token(a) != tokens.hash_refresh_token(b)
