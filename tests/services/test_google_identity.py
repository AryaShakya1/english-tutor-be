"""The real Google ID-token verifier, offline (TC-A13).

Tokens are signed with a throwaway RSA key and Google's key endpoint is replaced by a fake `request`, so no
network is touched. What is checked is that our verifier enforces audience, issuer, expiry, signature and a
verified email, and refuses to run without a client id.
"""
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services.google_identity import (
    GoogleIdTokenVerifier,
    IdTokenError,
    IdTokenUnavailable,
    NotConfigured,
)

CLIENT_ID = "1234567890-abc.apps.googleusercontent.com"
KID = "test-key-1"


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def private_pem(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def public_pem(key) -> str:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


KEY = new_key()


class FakeResponse:
    def __init__(self, status: int, body: dict):
        self.status, self.data = status, json.dumps(body).encode()


def google_certs(status: int = 200):
    """What Google's key endpoint would answer, serving our test key."""

    def request(url, method="GET", **kwargs):
        return FakeResponse(status, {KID: public_pem(KEY)})

    return request


def claims(**override) -> dict:
    now = int(time.time())
    base = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "110169484474386276334",
        "email": "gita@example.com",
        "email_verified": True,
        "name": "Gita Rai",
        "iat": now - 10,
        "exp": now + 3600,
    }
    base.update(override)
    return {k: v for k, v in base.items() if v is not None}


def token(payload: dict | None = None, key=None) -> str:
    return jwt.encode(payload or claims(), private_pem(key or KEY), algorithm="RS256", headers={"kid": KID})


def verifier(client_id: str = CLIENT_ID, request=None) -> GoogleIdTokenVerifier:
    return GoogleIdTokenVerifier(client_id, request=request or google_certs())


def test_a_valid_token_gives_the_claims():  # TC-A13
    got = verifier().verify(token())
    assert (got.sub, got.email, got.name) == ("110169484474386276334", "gita@example.com", "Gita Rai")


PICTURE = "https://lh3.googleusercontent.com/a/ACg8ocK=s96-c"


def test_a_valid_https_picture_is_carried():  # TC-S01
    got = verifier().verify(token(claims(picture=PICTURE)))
    assert got.picture == PICTURE
    assert (got.sub, got.email, got.name) == ("110169484474386276334", "gita@example.com", "Gita Rai")  # the rest is as before


def test_a_picture_of_exactly_the_longest_allowed_length_is_carried():  # TC-S01
    longest = "https://" + "a" * (2048 - len("https://"))
    assert len(longest) == 2048
    assert verifier().verify(token(claims(picture=longest))).picture == longest


@pytest.mark.parametrize(
    "unsafe",
    [
        "http://x.example/p.png",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "//x.example/p.png",
        "HTTPS://x.example/p.png",
        "https://",
        "https://x.example/has space.png",
        "https://x.example/line\nbreak.png",
        "",
        "   ",
        5,
        ["https://x.example/p.png"],
        "https://" + "a" * (2049 - len("https://")),
    ],
)
def test_an_unusable_picture_becomes_none_and_never_fails_the_sign_in(unsafe):  # TC-S02
    got = verifier().verify(token(claims(picture=unsafe)))
    assert got.picture is None
    assert got.email == "gita@example.com"  # the sign-in itself still verified


def test_a_missing_picture_claim_is_none():  # TC-S03
    assert verifier().verify(token(claims())).picture is None


@pytest.mark.parametrize("iss", ["accounts.google.com", "https://accounts.google.com"])
def test_both_google_issuers_are_accepted(iss):  # TC-A13
    assert verifier().verify(token(claims(iss=iss))).email == "gita@example.com"


def test_a_missing_name_is_none():
    assert verifier().verify(token(claims(name=None))).name is None


def test_a_token_for_another_app_is_rejected():  # TC-A13 (wrong aud)
    with pytest.raises(IdTokenError):
        verifier().verify(token(claims(aud="999-someone-else.apps.googleusercontent.com")))


def test_a_token_from_another_issuer_is_rejected():  # TC-A13 (wrong iss)
    with pytest.raises(IdTokenError):
        verifier().verify(token(claims(iss="evil.example.com")))


def test_an_expired_token_is_rejected():  # TC-A13
    now = int(time.time())
    with pytest.raises(IdTokenError):
        verifier().verify(token(claims(iat=now - 7200, exp=now - 3600)))


def test_a_token_signed_by_another_key_is_rejected():  # TC-A13 (bad signature)
    with pytest.raises(IdTokenError):
        verifier().verify(token(key=new_key()))


def test_an_unsigned_token_is_rejected():  # TC-A13
    with pytest.raises(IdTokenError):
        verifier().verify(jwt.encode(claims(), None, algorithm="none", headers={"kid": KID}))


def test_garbage_is_rejected():
    for bad in ("", "abc", "a.b.c"):
        with pytest.raises(IdTokenError):
            verifier().verify(bad)


@pytest.mark.parametrize("verified", [False, None, "false", 0])
def test_an_unverified_email_is_rejected(verified):  # TC-A13
    with pytest.raises(IdTokenError, match="not verified"):
        verifier().verify(token(claims(email_verified=verified)))


def test_a_token_without_an_account_id_or_email_is_rejected():
    for missing in ({"sub": ""}, {"email": ""}):
        with pytest.raises(IdTokenError):
            verifier().verify(token(claims(**missing)))
    for field in ("sub", "email"):
        payload = claims()
        del payload[field]
        with pytest.raises(IdTokenError):
            verifier().verify(token(payload))


@pytest.mark.parametrize("blank", ["", "   "])
def test_without_a_client_id_it_refuses_to_run(blank):  # TC-A52 (verifier half)
    # google-auth skips the audience check when it is given none, so this must stop before it gets that far.
    with pytest.raises(NotConfigured):
        verifier(client_id=blank).verify(token())


def test_unreachable_google_keys_are_not_blamed_on_the_user():
    with pytest.raises(IdTokenUnavailable):
        verifier(request=google_certs(status=500)).verify(token())
