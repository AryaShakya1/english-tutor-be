"""Email verification over HTTP: the link, resend, who may log in, and the limits (TC-001 to TC-024, TC-034, TC-041, TC-042).

The mailer is a recording fake (`client.mailer`): nothing here reaches a provider. `client.mailer.token()` reads the
secret from the recorded email, because the API never returns it.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.services.mailer import NullMailer, get_mailer
from app.services.team_service import hash_code
from tests.api.conftest import PASSWORD, login, me, only_cookie, refresh, register, resend, set_cookies, signup, verify
from tests.api.test_auth_google import GITA, google, use_verifier
from tests.conftest import DEFAULT_NOW

EMAIL = "asha@example.com"
HOUR = timedelta(hours=1)


def scalar(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def users(engine) -> int:
    return scalar(engine, "SELECT count(*) FROM users")


def verified(engine, email=EMAIL):
    return scalar(engine, "SELECT email_verified FROM users WHERE email = :e", e=email)


# ---------------------------------------------------------------- sign up


@pytest.mark.parametrize(
    "body",
    [
        {"email": "nope", "password": PASSWORD},
        {"email": EMAIL, "password": "short"},
        {"email": EMAIL, "password": PASSWORD, "name": "n" * 101},
    ],
)
def test_bad_signup_input_is_400_and_sends_nothing(client, engine, body):  # TC-003
    res = client.post("/api/auth/signup", json=body)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"
    assert users(engine) == 0 and client.mailer.sent == []


def test_a_taken_email_is_409_and_sends_nothing_more(client):  # TC-003
    assert signup(client).status_code == 200
    again = signup(client)
    assert again.status_code == 409 and again.json()["error"] == "email-taken"
    assert len(client.mailer.sent) == 1


def test_signup_without_working_mail_is_503_and_makes_no_account(client, engine):  # TC-004
    client.app.dependency_overrides[get_mailer] = lambda: NullMailer()
    res = signup(client)
    assert res.status_code == 503 and res.json()["error"] == "email-unavailable"
    assert users(engine) == 0
    assert scalar(engine, "SELECT count(*) FROM auth_attempts WHERE scope = 'verify-email-addr'") == 0


@pytest.mark.parametrize("crash", [False, True])
def test_a_failed_send_is_502_and_the_account_stays_so_login_can_send_again(client, engine, crash):  # TC-005, TC-013
    if crash:  # not a MailError: still the same answer, and nothing about it reaches the player
        client.mailer.send = lambda to, message: (_ for _ in ()).throw(ValueError("boom"))
    else:
        client.mailer.fail = True
    res = signup(client)
    assert res.status_code == 502 and res.json()["error"] == "email-failed"
    assert res.headers.get_list("set-cookie") == []
    assert (users(engine), verified(engine)) == (1, False)
    if crash:
        del client.mailer.send  # back to the class's own
    client.mailer.fail = False
    assert login(client).status_code == 403
    assert [to for to, _ in client.mailer.sent] == [EMAIL]  # the login sent the link the signup could not


# ---------------------------------------------------------------- the link


def test_the_token_is_stored_only_as_a_hash(client, engine):  # TC-006
    signup(client)
    token = client.mailer.token()
    assert scalar(engine, "SELECT token_hash FROM email_verifications") == hash_code(token)
    assert token not in str(scalar(engine, "SELECT row_to_json(e)::text FROM email_verifications e"))


def test_a_newer_link_ends_the_older_one(client):  # TC-007
    signup(client)
    first = client.mailer.token()
    assert resend(client).status_code == 200
    second = client.mailer.token()
    assert first != second
    bad = verify(client, first)
    assert bad.status_code == 400 and bad.json()["error"] == "verification-invalid"
    assert verify(client, second).status_code == 200


def test_a_link_lasts_24_hours(client, clock):  # TC-008
    signup(client)
    token = client.mailer.token()
    signup(client, email="late@example.com")
    late = client.mailer.token("late@example.com")
    clock.set(DEFAULT_NOW + 24 * HOUR - timedelta(seconds=1))
    assert verify(client, token).status_code == 200
    clock.set(DEFAULT_NOW + 24 * HOUR + timedelta(seconds=1))
    assert verify(client, late).status_code == 400


def test_a_link_verifies_the_address_and_starts_the_session(client, engine):  # TC-009
    signup(client)
    token = client.mailer.token()
    res = verify(client, token)
    assert res.status_code == 200 and set(set_cookies(res)) == {"access_token", "refresh_token"}
    assert verified(engine) is True
    assert scalar(engine, "SELECT used_at IS NOT NULL FROM email_verifications") is True
    assert me(client, {}).status_code == 200


def test_a_link_works_once(client, make_client):  # TC-010
    signup(client)
    token = client.mailer.token()
    assert verify(client, token).status_code == 200
    again = verify(make_client(), token)
    assert again.status_code == 400 and again.json()["error"] == "verification-invalid"


def test_two_simultaneous_clicks_make_one_session(client, make_client, engine):  # TC-010
    signup(client)
    token = client.mailer.token()
    devices = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def click(c):
        barrier.wait()
        return verify(c, token).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(click, devices)) == [200, 400]
    assert scalar(engine, "SELECT count(DISTINCT family_id) FROM refresh_tokens") == 1


@pytest.mark.parametrize("token", ["x" * 43, "", "y" * 10_000])
def test_made_up_links_are_400_and_identical(client, token):  # TC-011
    res = verify(client, token)
    assert res.status_code == 400 and res.json()["error"] == "verification-invalid"
    assert res.content == verify(client, "z" * 43).content


@pytest.mark.parametrize("body", [{}, {"token": None}, {"token": 5}, {"token": ["a"]}])
def test_a_missing_or_non_text_token_is_bad_request(client, body):  # TC-011
    res = client.post("/api/auth/verify-email", json=body)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"


def test_unknown_used_and_expired_links_look_the_same(client, make_client, clock):  # TC-012
    signup(client)
    token = client.mailer.token()
    expired = client.mailer.token()
    clock.set(DEFAULT_NOW + 25 * HOUR)
    bodies = {verify(make_client(), expired).content}
    clock.set(DEFAULT_NOW)
    verify(client, token)
    bodies |= {verify(make_client(), token).content, verify(make_client(), "q" * 43).content}
    assert len(bodies) == 1


# ---------------------------------------------------------------- login and refresh


def test_the_right_password_of_an_unconfirmed_account_gets_403_and_a_new_link(client):  # TC-013
    signup(client)
    old = client.mailer.token()
    res = login(client)
    assert res.status_code == 403 and res.json()["error"] == "email-not-verified"
    assert res.headers.get_list("set-cookie") == []
    assert len(client.mailer.sent) == 2
    assert verify(client, old).status_code == 400  # the new link replaced it
    assert verify(client, client.mailer.token()).status_code == 200


def test_a_wrong_password_is_401_and_sends_nothing(client):  # TC-014
    signup(client)
    res = login(client, password="not the password")
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
    assert len(client.mailer.sent) == 1


def test_unknown_email_and_wrong_password_look_the_same_for_an_unconfirmed_account(client, make_client):  # TC-015
    signup(client)
    wrong = login(make_client(), password="not the password")
    unknown = login(make_client(), email="nobody@example.com")
    assert (wrong.status_code, wrong.content) == (unknown.status_code, unknown.content)


def test_confirmed_and_google_only_accounts_log_in_as_before(client, make_client):  # TC-016
    register(client)
    assert login(make_client()).status_code == 200
    use_verifier(client, GITA)
    google(client)
    assert login(make_client(), email="gita@example.com").status_code == 401


def test_login_of_an_unconfirmed_account_without_mail_is_503(client):  # TC-013
    signup(client)
    client.app.dependency_overrides[get_mailer] = lambda: NullMailer()
    res = login(client)
    assert res.status_code == 503 and res.json()["error"] == "email-unavailable"


def old_session(client, engine):
    """A session from before email verification: the account is signed in and its address is unconfirmed."""
    res = register(client)
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET email_verified = false"))
    return res.cookies.get("refresh_token")


def test_an_old_session_cannot_be_renewed_until_the_address_is_confirmed(client, make_client, engine):  # TC-017
    token = old_session(client, engine)
    res = refresh(make_client(), headers=only_cookie("refresh_token", token))
    assert res.status_code == 401 and {"access_token", "refresh_token"} <= {n for n, m in set_cookies(res).items() if m["max-age"] == "0"}
    assert scalar(engine, "SELECT count(*) FROM refresh_tokens WHERE revoked_at IS NULL") == 0  # committed before it raised
    assert login(make_client()).status_code == 403  # logging in again is how they get the link


def test_confirmed_users_keep_renewing(client):  # TC-018
    register(client)
    assert refresh(client).status_code == 200


# ---------------------------------------------------------------- resend


def test_resend_answers_the_same_for_every_address_and_sends_only_to_the_unconfirmed(client, make_client):  # TC-019
    signup(client)  # unconfirmed
    register(make_client(), email="done@example.com")  # confirmed
    use_verifier(make_client(), GITA)
    g = make_client()
    use_verifier(g, GITA)
    google(g)  # Google-only
    before = len(client.mailer.sent)
    answers = [resend(client, email=e) for e in (EMAIL, "done@example.com", "gita@example.com", "nobody@example.com")]
    assert [a.status_code for a in answers] == [200] * 4
    assert len({a.content for a in answers}) == 1
    assert [to for to, _ in client.mailer.sent[before:]] == [EMAIL]


def test_resend_validates_and_needs_mail(client):  # TC-020
    assert resend(client, email="nope").status_code == 400
    client.app.dependency_overrides[get_mailer] = lambda: NullMailer()
    res = resend(client)
    assert res.status_code == 503 and res.json()["error"] == "email-unavailable"


def test_a_failed_resend_still_answers_200(client):  # TC-019
    signup(client)
    client.mailer.fail = True
    assert resend(client).status_code == 200


# ---------------------------------------------------------------- limits


def test_five_emails_a_day_to_one_address(client):  # TC-021
    signup(client)  # 1
    for _ in range(4):  # 2 to 5, by resend and by login
        assert resend(client).status_code == 200
    assert len(client.mailer.sent) == 5
    res = resend(client)  # the 6th
    assert res.status_code == 429 and res.json()["error"] == "rate-limited"
    assert login(client).status_code == 403  # still told to confirm, but no email goes out
    assert len(client.mailer.sent) == 5
    assert verify(client, client.mailer.token()).status_code == 200  # the last link still works


def test_the_allowance_is_counted_for_any_address_so_it_tells_nothing(client):  # TC-021
    for _ in range(5):
        assert resend(client, email="nobody@example.com").status_code == 200
    assert resend(client, email="nobody@example.com").status_code == 429


def test_the_allowance_comes_back_the_next_day(client, clock):  # TC-022
    signup(client)
    for _ in range(4):
        resend(client)
    assert resend(client).status_code == 429
    clock.set(DEFAULT_NOW + 24 * HOUR)  # the next UTC day starts at 00:00
    assert resend(client).status_code == 200
    assert len(client.mailer.sent) == 6


def test_the_count_survives_a_failed_send(client, engine):  # TC-023
    client.mailer.fail = True
    assert signup(client).status_code == 502
    assert scalar(engine, "SELECT count FROM auth_attempts WHERE scope = 'verify-email-addr'") == 1
    assert scalar(engine, "SELECT count FROM auth_attempts WHERE scope = 'auth-ip'") >= 1


# ---------------------------------------------------------------- Google, logs, regressions


def test_google_proving_the_address_ends_the_pending_links_and_the_password(client, make_client, engine):  # TC-024
    signup(client, email="gita@example.com")
    token = client.mailer.token()
    device = make_client()
    use_verifier(device, GITA)
    assert google(device).status_code == 200
    assert scalar(engine, "SELECT (email_verified, password_hash IS NULL)::text FROM users") == "(t,t)"
    assert scalar(engine, "SELECT count(*) FROM email_verifications") == 0
    assert verify(make_client(), token).status_code == 400


def test_no_link_or_token_reaches_the_logs(client, make_client, caplog):  # TC-034
    caplog.set_level(logging.DEBUG)
    seen = []
    client.mailer.fail = True
    seen.append(signup(client).text)  # a failed send is logged
    client.mailer.fail = False
    seen.append(resend(client).text)
    token = client.mailer.token()
    seen.append(verify(make_client(), "w" * 43).text)
    seen.append(verify(client, token).text)
    everything = "\n".join(seen) + "\n" + caplog.text
    assert "verification email" in caplog.text.lower()  # the failure was logged, so the check really ran
    assert token not in everything and "/verify-email/" not in everything


def test_password_admins_are_promoted_only_after_their_link(client, settings_env, engine):  # TC-042
    settings_env(super_admin_emails=EMAIL)
    signup(client)
    assert scalar(engine, "SELECT role FROM users") == "user"
    verify(client, client.mailer.token())
    assert scalar(engine, "SELECT role FROM users") == "super_admin"
