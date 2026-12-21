"""Sign up and log in over HTTP (TC-A01 to A08, A16, A17)."""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.services import auth_service
from app.services.passwords import verify_password
from tests.api.conftest import (
    DAILY_WORD,
    PASSWORD,
    guess,
    login,
    me,
    only_cookie,
    refresh,
    register,
    set_cookies,
    signup,
    start,
    verify,
)
from tests.conftest import DEFAULT_NOW


def scalar(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def users(engine) -> int:
    return scalar(engine, "SELECT count(*) FROM users")


# ---------------------------------------------------------------- sign up


def test_signup_makes_the_user_and_player_but_starts_no_session(client, engine):  # TC-A01, TC-001, TC-002
    res = signup(client, email="Asha@Example.com ", name="Asha")
    assert res.status_code == 200
    assert res.json() == {"verificationRequired": True, "email": "asha@example.com"}  # no token or user in the body
    assert res.headers.get_list("set-cookie") == []
    assert (users(engine), scalar(engine, "SELECT count(*) FROM players"), scalar(engine, "SELECT count(*) FROM refresh_tokens")) == (1, 1, 0)
    assert scalar(engine, "SELECT provider FROM auth_identities") == "password"
    assert scalar(engine, "SELECT email_verified FROM users") is False
    assert scalar(engine, "SELECT user_id FROM players") == scalar(engine, "SELECT id FROM users")
    assert me(client, {}).status_code == 401
    assert [to for to, _ in client.mailer.sent] == ["asha@example.com"]
    assert scalar(engine, "SELECT count(*) FROM email_verifications WHERE used_at IS NULL AND expires_at = :t", t=DEFAULT_NOW + timedelta(hours=24)) == 1


def test_opening_the_emailed_link_verifies_the_address_and_signs_in(client, engine):  # TC-A01, TC-009
    signup(client, email="Asha@Example.com ", name="Asha")
    res = verify(client, client.mailer.token())
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"user"}
    assert set(body["user"]) == {"id", "email", "name", "username", "provider", "picture", "role"}
    assert (body["user"]["email"], body["user"]["name"], body["user"]["provider"]) == ("asha@example.com", "Asha", "password")
    assert set(set_cookies(res)) == {"access_token", "refresh_token"}
    assert scalar(engine, "SELECT email_verified FROM users") is True
    assert scalar(engine, "SELECT count(*) FROM refresh_tokens") == 1
    mine = me(client, {}).json()  # the cookie jar carries the session
    assert mine["user"]["email"] == "asha@example.com"
    assert (mine["stats"]["wins"], mine["stats"]["streak"], mine["stats"]["played"]) == (0, 0, 0)


@pytest.mark.parametrize("again", ["asha@example.com", "ASHA@example.com", "  asha@example.com  "])
def test_signup_with_a_taken_email_is_409(client, engine, again):  # TC-A02
    assert signup(client).status_code == 200
    res = signup(client, email=again, name=None)
    assert res.status_code == 409
    assert res.json()["error"] == "email-taken" and res.json()["message"]
    assert res.headers.get_list("set-cookie") == []  # a refused signup starts no session
    assert users(engine) == 1


@pytest.mark.parametrize(("length", "status"), [(7, 400), (8, 200), (128, 200), (129, 400)])
def test_password_length_bounds(client, engine, length, status):  # TC-A03
    res = signup(client, password="x" * length)
    assert res.status_code == status, res.text
    if status == 400:
        assert res.json() == {"error": "bad-request", "message": "Use 8 to 128 characters."}
        assert users(engine) == 0
    else:
        assert users(engine) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"email": "nope", "password": PASSWORD},
        {"email": "", "password": PASSWORD},
        {"email": "a@", "password": PASSWORD},
        {"email": "a b@example.com", "password": PASSWORD},
        {"email": "a@@example.com", "password": PASSWORD},
        {"email": 5, "password": PASSWORD},
        {"email": None, "password": PASSWORD},
        {"password": PASSWORD},
        {"email": "a@example.com"},
        {"email": "a@example.com", "password": 12345678},
        {"email": "a@example.com", "password": PASSWORD, "name": 5},
        {},
    ],
)
def test_bad_signup_input_is_400_and_creates_nothing(client, engine, body):  # TC-A04
    res = client.post("/api/auth/signup", json=body)
    assert res.status_code == 400 and res.json()["error"] == "bad-request" and res.json()["message"]
    assert users(engine) == 0 and res.headers.get_list("set-cookie") == []


def test_a_signup_body_that_is_not_an_object_is_400(client, engine):  # TC-A04
    assert client.post("/api/auth/signup", json=["a@example.com", PASSWORD]).status_code == 400
    assert users(engine) == 0


def test_the_name_is_optional_unicode_and_limited(client, engine):  # TC-A05
    assert register(client, email="a@example.com", name=None).json()["user"]["name"] is None
    assert register(client, email="b@example.com", name="आशा").json()["user"]["name"] == "आशा"
    assert register(client, email="c@example.com", name="n" * 100).status_code == 200
    too_long = signup(client, email="d@example.com", name="n" * 101)
    assert too_long.status_code == 400 and too_long.json()["error"] == "bad-request"
    assert me(client, {}).json()["user"]["email"] == "c@example.com"  # the last successful signup is the signed-in one
    assert users(engine) == 3


def test_two_simultaneous_signups_with_one_email(make_client, engine):  # TC-A06
    clients = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def attempt(c):
        barrier.wait()
        return signup(c, email="race@example.com").status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(attempt, clients))
    assert statuses == [200, 409]  # one account, never a 500
    assert (users(engine), scalar(engine, "SELECT count(*) FROM players")) == (1, 1)


# ---------------------------------------------------------------- log in


def test_login_gives_the_users_own_progress(client, make_client, engine):  # TC-A07
    assert register(client).status_code == 200
    gid = start(client, {}).json()["gameId"]
    assert guess(client, {}, gid, DAILY_WORD).json()["won"] is True
    other_device = make_client()
    res = login(other_device)
    assert res.status_code == 200 and set(set_cookies(res)) == {"access_token", "refresh_token"}
    stats = me(other_device, {}).json()["stats"]
    assert stats["wins"] == 1 and stats["learned"] == [DAILY_WORD] and stats["badges"]
    assert scalar(engine, "SELECT count(DISTINCT family_id) FROM refresh_tokens") == 2  # one session per login


def test_a_wrong_password_and_an_unknown_email_look_the_same(client, make_client):  # TC-A08
    signup(client)
    wrong_password = login(make_client(), password="not the password")
    unknown_email = login(make_client(), email="nobody@example.com")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == {"error": "unauthorized", "message": auth_service.BAD_LOGIN}
    assert wrong_password.content == unknown_email.content  # byte for byte
    assert wrong_password.headers.get_list("set-cookie") == unknown_email.headers.get_list("set-cookie") == []


@pytest.mark.parametrize("body", [{}, {"email": "a@example.com"}, {"password": PASSWORD}, {"email": 1, "password": 2}, {"email": "", "password": ""}, {"email": "a@example.com", "password": "p" * 129}])
def test_login_input_that_cannot_be_a_login_is_400(client, body):
    res = client.post("/api/auth/login", json=body)
    assert res.status_code == 400 and res.json() == {"error": "bad-request", "message": "Enter your email and password."}


# ---------------------------------------------------------------- secrets


def test_the_password_is_stored_only_as_an_argon2_hash(client, engine):  # TC-A16
    signup(client, password="a very secret phrase")
    stored = scalar(engine, "SELECT password_hash FROM users")
    assert stored.startswith("$argon2") and "very secret" not in stored
    assert verify_password("a very secret phrase", stored) is True
    assert verify_password("another phrase", stored) is False
    with engine.connect() as conn:  # and the plain text is in no column of any table
        for table in ("users", "auth_identities", "refresh_tokens", "players"):
            rows = conn.execute(text(f"SELECT t::text FROM {table} t")).scalars().all()
            assert not any("very secret" in r for r in rows), table


def test_no_credentials_reach_the_logs_or_the_bodies(client, make_client, clock, caplog, monkeypatch):  # TC-A17
    secret = "S3cret pass phrase 42"
    caplog.set_level(logging.DEBUG)
    seen = []  # every response body, to be searched together with the log

    first = register(client, password=secret)
    link_token = client.mailer.token()
    seen.append(first.text)
    t1 = first.cookies.get("refresh_token")
    access = first.cookies.get("access_token")
    seen.append(login(make_client(), password="a wrong password").text)
    second = refresh(client)  # T1 -> T2
    seen.append(second.text)
    t2 = second.cookies.get("refresh_token")
    clock.set(DEFAULT_NOW.replace(second=30))  # past the grace window
    seen.append(refresh(make_client(), headers=only_cookie("refresh_token", t1)).text)  # a replayed token: reuse is logged
    monkeypatch.setattr(auth_service, "hash_password", lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    boom = signup(make_client(), email="b@example.com", password=secret)  # a 500 on the way
    assert boom.status_code == 500
    seen.append(boom.text)

    everything = "\n".join(seen) + "\n" + caplog.text
    assert "reuse" in caplog.text  # the case really ran
    for value in (secret, "a wrong password", access, t1, t2, link_token):
        assert value and value not in everything


def test_a_password_user_has_no_picture_in_the_database_or_in_any_answer(client, make_client, engine):  # TC-S10, TC-S12
    signed_up = register(client)
    assert signed_up.json()["user"]["picture"] is None
    assert scalar(engine, "SELECT picture FROM users") is None
    assert login(make_client()).json()["user"]["picture"] is None
    assert me(client, {}).json()["user"]["picture"] is None


# ---------------------------------------------------------------- terms and conditions (terms-page)


@pytest.mark.parametrize("accepted", [None, False, "true", 1, "yes"])
def test_signup_without_a_real_true_acceptedterms_is_400_and_stores_nothing(client, engine, accepted):  # TC-B1, TC-B2
    res = signup(client, accepted_terms=accepted)
    assert res.status_code == 400
    assert res.json()["error"] == "bad-request"
    assert res.json()["message"] == auth_service.TERMS_REQUIRED
    assert users(engine) == 0


def test_signup_records_when_and_which_terms_were_accepted(client, engine):  # TC-B3
    assert signup(client).status_code == 200
    row = scalar(engine, "SELECT terms_version FROM users WHERE email = 'asha@example.com'")
    assert row == auth_service.TERMS_VERSION
    assert scalar(engine, "SELECT terms_accepted_at FROM users WHERE email = 'asha@example.com'") is not None
