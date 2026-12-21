"""Google sign-in over HTTP, with a fake verifier in place of Google (TC-A10, A11, A12, A14, A15, A52, A74).

The verifier's own checks (audience, issuer, expiry, signature) are TC-A13 in tests/services.
"""
import pytest
from sqlalchemy import text

from app.services import auth_service
from app.services.google_identity import GoogleClaims, IdTokenError, IdTokenUnavailable, get_id_token_verifier
from tests.api.conftest import PASSWORD, login, me, only_cookie, post, refresh, set_cookies, register, signup

PHOTO = "https://lh3.googleusercontent.com/a/ACg8ocK=s96-c"
GITA = GoogleClaims(sub="g-1", email="gita@example.com", name="Gita", picture=PHOTO)


class FakeVerifier:
    def __init__(self, claims=None, error=None):
        self.claims, self.error = claims, error

    def verify(self, credential: str) -> GoogleClaims:
        if self.error:
            raise self.error
        return self.claims


def use_verifier(client, claims=None, error=None):
    client.app.dependency_overrides[get_id_token_verifier] = lambda: FakeVerifier(claims, error)


def google(client, credential="fake-credential", **kw):
    return post(client, "/api/auth/google", {"credential": credential}, **kw)


def scalar(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def count(engine, table: str) -> int:
    return scalar(engine, f"SELECT count(*) FROM {table}")


def test_a_first_google_sign_in_makes_a_verified_account_without_a_password(client, engine):  # TC-A10
    use_verifier(client, GITA)
    res = google(client)
    assert res.status_code == 200
    assert res.json() == {"user": {"id": scalar(engine, "SELECT id::text FROM users"), "email": "gita@example.com", "name": "Gita", "username": None, "provider": "google", "picture": PHOTO, "role": "user"}}
    assert set(set_cookies(res)) == {"access_token", "refresh_token"}
    row = scalar(engine, "SELECT (email_verified, password_hash IS NULL)::text FROM users")
    assert row == "(t,t)"  # verified, and no password
    assert scalar(engine, "SELECT provider || ':' || provider_user_id FROM auth_identities") == "google:g-1"
    assert (count(engine, "users"), count(engine, "players")) == (1, 1)
    assert me(client, {}).json()["user"]["provider"] == "google"  # the cookies it set are a working session


def test_the_same_google_account_is_the_same_user(client, make_client, engine):  # TC-A11
    use_verifier(client, GITA)
    first = google(client).json()["user"]["id"]
    other_device = make_client()
    use_verifier(other_device, GoogleClaims(sub="g-1", email="renamed@example.com", name="Someone Else"))
    again = google(other_device)
    assert again.status_code == 200 and again.json()["user"]["id"] == first
    assert again.json()["user"]["email"] == "gita@example.com"  # not overwritten by what Google says later
    assert (count(engine, "users"), count(engine, "players")) == (1, 1)


@pytest.mark.parametrize(
    ("credential", "error", "status", "code"),
    [
        ("bad", IdTokenError("wrong aud"), 401, "unauthorized"),
        ("bad", IdTokenError("expired"), 401, "unauthorized"),
        ("bad", IdTokenError("email not verified"), 401, "unauthorized"),
        ("ok-token", IdTokenUnavailable("google keys unreachable"), 502, "upstream"),
    ],
)
def test_a_rejected_google_token_creates_nothing(client, engine, credential, error, status, code):  # TC-A12
    use_verifier(client, error=error)
    res = google(client, credential)
    assert res.status_code == status and res.json()["error"] == code and res.json()["message"]
    assert res.headers.get_list("set-cookie") == []
    assert (count(engine, "users"), count(engine, "players"), count(engine, "auth_identities")) == (0, 0, 0)


@pytest.mark.parametrize("body", [{}, {"credential": ""}, {"credential": "   "}, {"credential": None}, {"credential": 5}, {"credential": ["x"]}])
def test_a_missing_or_empty_credential_is_400(client, engine, body):  # TC-A12
    use_verifier(client, GITA)  # a verifier that would accept anything must not even be asked
    res = client.post("/api/auth/google", json=body)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"
    assert count(engine, "users") == 0


def test_google_links_to_an_unverified_password_account_and_deletes_its_password(client, make_client, engine):  # TC-A14
    assert signup(client, email="gita@example.com", name=None).status_code == 200  # the link is never opened
    with engine.begin() as conn:
        conn.execute(text("UPDATE players SET wins = 7"))
    device = make_client()
    use_verifier(device, GITA)
    res = google(device)
    assert res.status_code == 200
    assert count(engine, "users") == 1  # one person, one account
    assert set(engine_all(engine, "SELECT provider FROM auth_identities")) == {"password", "google"}
    assert scalar(engine, "SELECT (email_verified, password_hash IS NULL)::text FROM users") == "(t,t)"
    assert scalar(engine, "SELECT name FROM users") == "Gita"  # the account had none, so Google's is used
    assert me(device, {}).json()["stats"]["wins"] == 7  # the same player and progress


def test_after_linking_the_old_password_and_old_sessions_are_dead(client, make_client, engine):  # TC-A15
    signed_up = register(client, email="gita@example.com", name=None)
    with engine.begin() as conn:  # make it an account from before email verification: a session, an unconfirmed address
        conn.execute(text("UPDATE users SET email_verified = false"))
    old_refresh = signed_up.cookies.get("refresh_token")
    device = make_client()
    use_verifier(device, GITA)
    google(device)

    stale = login(make_client(), email="gita@example.com")  # whoever chose that password first
    assert stale.status_code == 401 and stale.json()["error"] == "unauthorized"
    assert refresh(make_client(), headers=only_cookie("refresh_token", old_refresh)).status_code == 401
    assert google(device).status_code == 200  # Google keeps working
    assert count(engine, "users") == 1


def test_google_sign_in_is_off_without_a_client_id_and_email_still_works(client, engine):  # TC-A52
    # No verifier override and GOOGLE_CLIENT_ID is empty in the test environment.
    res = google(client)
    assert res.status_code == 503
    assert res.json() == {"error": "not-configured", "message": "Google sign-in is not set up."}
    assert res.headers.get_list("set-cookie") == [] and count(engine, "users") == 0
    assert register(client).status_code == 200
    assert login(client).status_code == 200


def test_a_google_only_account_cannot_log_in_with_a_password(client, make_client):  # TC-A74 (API half)
    use_verifier(client, GITA)
    google(client)
    for_google_only = login(make_client(), email="gita@example.com", password=PASSWORD)
    for_unknown = login(make_client(), email="nobody@example.com", password=PASSWORD)
    assert for_google_only.status_code == 401
    assert for_google_only.json() == {"error": "unauthorized", "message": auth_service.BAD_LOGIN}
    assert for_google_only.content == for_unknown.content  # indistinguishable from an unknown email


def engine_all(engine, sql: str) -> list:
    with engine.connect() as conn:
        return list(conn.execute(text(sql)).scalars())


def test_the_google_answer_carries_the_picture_and_it_is_stored(client, engine):  # TC-S06 (API half), TC-S12
    use_verifier(client, GITA)
    res = google(client)
    assert res.json()["user"]["picture"] == PHOTO
    assert scalar(engine, "SELECT picture FROM users") == PHOTO
    assert me(client, {}).json()["user"]["picture"] == PHOTO


def test_a_google_user_without_a_picture_answers_null(client, engine):  # TC-S12
    use_verifier(client, GoogleClaims(sub="g-2", email="nopic@example.com", name="No Pic", picture=None))
    assert google(client).json()["user"]["picture"] is None
    assert scalar(engine, "SELECT picture FROM users") is None


def test_a_new_google_account_records_terms_but_an_existing_one_keeps_its_stamp(client, engine):  # TC-B4
    use_verifier(client, GITA)
    assert google(client).status_code == 200
    q = "SELECT terms_version FROM users WHERE email = 'gita@example.com'"
    assert scalar(engine, q) == auth_service.TERMS_VERSION
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET terms_version = 'older' WHERE email = 'gita@example.com'"))
    assert google(client).status_code == 200  # signing in again is not a new acceptance
    assert scalar(engine, q) == "older"
