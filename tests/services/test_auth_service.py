"""Accounts and sessions at service level (TC-A09; backs TC-A06, A14, A15, A24, A25 and the rate-limit cases)."""
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuthIdentity, Player, RefreshToken, User
from app.services import auth_service, rate_limit, tokens
from app.services.errors import GameError
from app.services.google_identity import GoogleClaims, IdTokenError, NotConfigured
from app.services.passwords import verify_password
from tests.conftest import DEFAULT_NOW, RecordingMailer

NOW = DEFAULT_NOW
IP = "203.0.113.7"
PASSWORD = "correct horse"


MAILER = RecordingMailer()


def request_signup(session, email="asha@example.com", *, password=PASSWORD, name="Asha", now=NOW, ip=IP, mailer=None):
    """Only the sign-up request: the account exists, nobody is signed in yet."""
    return auth_service.signup(session, now, mailer=mailer or MAILER, email=email, password=password, name=name, ip=ip)


def signup(session, email="asha@example.com", *, password=PASSWORD, name="Asha", now=NOW, ip=IP):
    """Sign up and open the emailed link, like a person would: the result is the signed-in one."""
    mailer = RecordingMailer()
    request_signup(session, email, password=password, name=name, now=now, ip=ip, mailer=mailer)
    token = mailer.token(email.strip().lower())
    return auth_service.verify_email(session, now, raw_token=token, ip=ip, user_agent="pytest")


def old_account(session, email="asha@example.com", *, name="Asha", now=NOW, ip=IP):
    """An account from before email verification: a password, an open session, and an address nobody has confirmed."""
    request_signup(session, email, name=name, now=now, ip=ip)
    user = session.scalar(select(User).where(User.email == email))
    return auth_service._start_session(session, now, user, "pytest")


def login(session, email="asha@example.com", *, password=PASSWORD, now=NOW, ip=IP):
    return auth_service.login(session, now, mailer=MAILER, email=email, password=password, ip=ip, user_agent="pytest")


class FakeVerifier:
    def __init__(self, claims: GoogleClaims | None = None, error: Exception | None = None):
        self.claims, self.error = claims, error

    def verify(self, credential: str) -> GoogleClaims:
        if self.error:
            raise self.error
        assert self.claims is not None
        return self.claims


def google(session, claims: GoogleClaims, *, now=NOW, ip=IP):
    return auth_service.google_sign_in(
        session, now, verifier=FakeVerifier(claims), credential="fake", ip=ip, user_agent="pytest"
    )


GITA = GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai")


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def tokens_of(session, user) -> list[RefreshToken]:
    session.expire_all()
    return list(session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id).order_by(RefreshToken.created_at, RefreshToken.id)))


# ---------------------------------------------------------------- sign up


def test_signup_creates_the_user_identity_player_and_a_session(session):  # TC-A01 (service half)
    r = signup(session, " Asha@Example.COM ")
    session.commit()
    assert r.user.email == "asha@example.com" and r.user.name == "Asha"
    assert r.user.email_verified is True and r.user.role == "user"  # the emailed link was opened
    assert r.user.password_hash and r.user.password_hash.startswith("$argon2") and PASSWORD not in r.user.password_hash
    assert r.player.user_id == r.user.id and (r.player.xp, r.player.streak, r.player.played) == (0, 0, 0)
    identity = session.scalar(select(AuthIdentity))
    assert (identity.user_id, identity.provider) == (r.user.id, "password")
    row = session.scalar(select(RefreshToken))
    assert row.token_hash == tokens.hash_refresh_token(r.refresh_token) and row.token_hash != r.refresh_token
    assert row.user_agent == "pytest" and row.used_at is None and row.revoked_at is None
    assert tokens.verify_access_token(r.access_token, NOW).user_id == r.user.id


def test_signup_alone_starts_no_session_and_leaves_the_address_unconfirmed(session):  # TC-001 (service half)
    mailer = RecordingMailer()
    r = request_signup(session, " Asha@Example.COM ", mailer=mailer)
    session.commit()
    assert r.email == "asha@example.com"
    user = session.scalar(select(User))
    assert user.email_verified is False and count(session, RefreshToken) == 0
    assert [to for to, _ in mailer.sent] == ["asha@example.com"]


def test_a_blank_name_is_stored_as_none(session):
    assert signup(session, name="   ").user.name is None


@pytest.mark.parametrize("again", ["asha@example.com", "ASHA@example.com", "  asha@example.com  "])
def test_a_second_signup_with_the_same_email_is_refused(session, again):  # TC-A02 (service half)
    signup(session)
    session.commit()
    with pytest.raises(GameError) as e:
        signup(session, again, ip="198.51.100.1")
    assert e.value.code == "email-taken" and e.value.message
    session.rollback()
    assert count(session, User) == 1 and count(session, Player) == 1
    signup(session, "someone-else@example.com", ip="198.51.100.2")  # the session is still usable after a refusal
    session.commit()
    assert count(session, User) == 2


def test_two_signups_arriving_together_make_one_account(engine):  # TC-A06 (service half)
    barrier = threading.Barrier(2)

    def attempt(i: int) -> str:
        with Session(engine) as s:
            barrier.wait()
            try:
                signup(s, "race@example.com", ip=f"10.0.0.{i}")
                s.commit()
                return "ok"
            except GameError as e:
                s.rollback()
                return e.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, [1, 2])) == ["email-taken", "ok"]
    with Session(engine) as s:
        assert (count(s, User), count(s, Player)) == (1, 1)


def test_the_eleventh_signup_from_one_address_is_refused(session):  # TC-A44 (service half)
    for i in range(10):
        signup(session, f"user{i}@example.com")
        session.commit()
    with pytest.raises(GameError) as e:
        signup(session, "user10@example.com")
    assert e.value.code == "rate-limited"
    session.rollback()
    assert count(session, User) == 10


# ---------------------------------------------------------------- password sign in


def test_login_with_the_right_password_starts_a_new_session(session):  # TC-A07 (service half)
    created = signup(session)
    session.commit()
    r = login(session)
    assert r.user.id == created.user.id and r.player.id == created.player.id
    assert r.refresh_token != created.refresh_token
    assert len(tokens_of(session, r.user)) == 2  # one session per login, each its own family
    assert len({t.family_id for t in tokens_of(session, r.user)}) == 2


def test_an_unknown_email_and_a_wrong_password_are_indistinguishable(session):  # TC-A08 (service half)
    signup(session)
    session.commit()
    errors = []
    for email, password in (("asha@example.com", "wrong password"), ("nobody@example.com", PASSWORD)):
        with pytest.raises(GameError) as e:
            login(session, email, password=password)
        errors.append((e.value.code, e.value.message))
        session.rollback()
    assert errors[0] == errors[1] == ("unauthorized", auth_service.BAD_LOGIN)


def test_every_failure_costs_exactly_one_password_verification(session, monkeypatch):  # TC-A09
    signup(session)
    google(session, GITA)  # a Google-only account: it has no password hash
    session.commit()
    calls = []

    def spy(password, password_hash):
        calls.append(password_hash)
        return verify_password(password, password_hash)

    monkeypatch.setattr(auth_service, "verify_password", spy)
    for email in ("nobody@example.com", "asha@example.com", "gita@example.com"):  # unknown, wrong password, Google-only
        calls.clear()
        with pytest.raises(GameError) as e:
            login(session, email, password="wrong password")
        session.rollback()
        assert e.value.code == "unauthorized"
        assert len(calls) == 1, email
    assert calls[0] is None  # the Google-only account went through the dummy hash, like an unknown email


def test_five_failures_lock_the_email_even_against_the_right_password(session):  # TC-A42 (service half)
    signup(session)
    session.commit()
    for i in range(5):
        with pytest.raises(GameError) as e:
            login(session, password="wrong password", ip=f"198.51.100.{i}")
        assert e.value.code == "unauthorized"
        session.rollback()  # what the request's error path does
    with pytest.raises(GameError) as e:
        login(session, ip="198.51.100.99")
    assert e.value.code == "rate-limited"
    session.rollback()
    assert rate_limit.count(session, rate_limit.LOGIN_FAILURES_PER_EMAIL, "asha@example.com", NOW) == 5  # survived rollbacks
    signup(session, "other@example.com", ip="198.51.100.50")
    login(session, "other@example.com", ip="198.51.100.51")  # another email is not affected
    # and the lock ends with its window
    assert login(session, now=NOW + timedelta(minutes=15, seconds=1), ip="198.51.100.98").user.email == "asha@example.com"


def test_successful_logins_do_not_use_up_the_failure_budget(session):  # TC-A46 (service half)
    signup(session)
    session.commit()
    for i in range(6):
        login(session, ip=f"198.51.100.{i}")
    assert rate_limit.count(session, rate_limit.LOGIN_FAILURES_PER_EMAIL, "asha@example.com", NOW) == 0


def test_the_21st_attempt_from_one_address_is_refused(session):  # TC-A43 (service half)
    signup(session)
    session.commit()
    for i in range(18):  # the signup and the link were attempts 1 and 2 of 20; a different email each time, so no email lock gets in the way
        with pytest.raises(GameError) as e:
            login(session, email=f"nobody{i}@example.com", password="x" * 8)
        assert e.value.code == "unauthorized"
        session.rollback()
    with pytest.raises(GameError) as e:
        login(session)  # attempt 21, with the right password
    assert e.value.code == "rate-limited"


# ---------------------------------------------------------------- Google


def test_first_google_sign_in_creates_a_verified_account_without_a_password(session):  # TC-A10 (service half)
    r = google(session, GITA)
    session.commit()
    assert (r.user.email, r.user.name, r.user.email_verified, r.user.password_hash) == (
        "gita@example.com", "Gita Rai", True, None,
    )
    identity = session.scalar(select(AuthIdentity))
    assert (identity.provider, identity.provider_user_id, identity.user_id) == ("google", "g-1", r.user.id)
    assert r.player.user_id == r.user.id and r.refresh_token


def test_the_same_google_account_is_always_the_same_user(session):  # TC-A11 (service half)
    first = google(session, GITA)
    session.commit()
    again = google(session, GoogleClaims(sub="g-1", email="renamed@example.com", name="Someone Else"))
    assert again.user.id == first.user.id and again.player.id == first.player.id
    assert (again.user.email, again.user.name) == ("gita@example.com", "Gita Rai")  # not overwritten
    assert count(session, User) == 1


def test_google_links_to_an_unverified_password_account_and_deletes_its_password(session):  # TC-A14 (service half)
    created = old_account(session, "gita@example.com", name=None)
    created.player.xp = 120
    session.commit()
    r = google(session, GITA)
    session.commit()
    assert count(session, User) == 1 and r.user.id == created.user.id
    assert {i.provider for i in session.scalars(select(AuthIdentity))} == {"password", "google"}
    assert r.user.email_verified is True and r.user.password_hash is None
    assert r.user.name == "Gita Rai"  # taken from Google because the account had none
    assert r.player.id == created.player.id and r.player.xp == 120


def test_after_linking_the_old_password_and_old_sessions_are_dead(session):  # TC-A15 (service half)
    created = old_account(session, "gita@example.com")
    session.commit()
    google(session, GITA)
    session.commit()
    with pytest.raises(GameError) as e:
        login(session, "gita@example.com", ip="198.51.100.1")  # the password whoever registered first chose
    assert e.value.code == "unauthorized"
    session.rollback()
    with pytest.raises(GameError):
        auth_service.refresh(session, NOW, raw_token=created.refresh_token, user_agent=None)
    session.rollback()
    assert google(session, GITA, ip="198.51.100.2").user.id == created.user.id  # Google still works


def test_a_verified_name_is_kept_when_linking(session):
    signup(session, "gita@example.com", name="Gita From Signup")
    session.commit()
    assert google(session, GITA).user.name == "Gita From Signup"


def test_a_google_verifier_failure_is_unauthorized(session):
    with pytest.raises(GameError) as e:
        auth_service.google_sign_in(
            session, NOW, verifier=FakeVerifier(error=IdTokenError("bad")), credential="x", ip=IP, user_agent=None
        )
    assert e.value.code == "unauthorized"
    session.rollback()
    assert count(session, User) == 0


def test_google_not_being_configured_is_not_swallowed(session):  # TC-A52 (service half)
    with pytest.raises(NotConfigured):
        auth_service.google_sign_in(
            session, NOW, verifier=FakeVerifier(error=NotConfigured("off")), credential="x", ip=IP, user_agent=None
        )


def test_the_same_google_account_signing_in_twice_at_once_makes_one_user(engine):
    barrier = threading.Barrier(2)

    def attempt(i: int):
        with Session(engine) as s:
            barrier.wait()
            r = google(s, GITA, ip=f"10.0.1.{i}")
            s.commit()
            return r.user.id

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(attempt, [1, 2]))
    assert ids[0] == ids[1]
    with Session(engine) as s:
        assert (count(s, User), count(s, AuthIdentity), count(s, Player)) == (1, 1, 1)


# ---------------------------------------------------------------- refresh


def fresh_session(session):
    r = signup(session)
    session.commit()
    return r


def refresh(session, raw, now=NOW):
    return auth_service.refresh(session, now, raw_token=raw, user_agent="pytest")


def test_refresh_swaps_the_token_inside_the_same_family(session):  # TC-A23 (service half)
    first = fresh_session(session)
    second = refresh(session, first.refresh_token, NOW + timedelta(minutes=20))
    session.commit()
    assert second.refresh_token != first.refresh_token and second.access_token != first.access_token
    old, new = tokens_of(session, first.user)
    assert old.used_at == NOW + timedelta(minutes=20) and new.used_at is None
    assert old.family_id == new.family_id
    assert tokens.verify_access_token(second.access_token, NOW + timedelta(minutes=20)).user_id == first.user.id


def test_each_refresh_moves_the_expiry_forward(session):  # TC-A28 (service half)
    first = fresh_session(session)
    day20 = NOW + timedelta(days=20)
    refresh(session, first.refresh_token, day20)
    session.commit()
    _, new = tokens_of(session, first.user)
    assert new.expires_at == day20 + timedelta(days=30)


def test_a_replayed_token_after_the_grace_window_ends_the_whole_session(session):  # TC-A24 (service half)
    first = fresh_session(session)
    second = refresh(session, first.refresh_token, NOW + timedelta(seconds=1))
    session.commit()
    with pytest.raises(GameError) as e:
        refresh(session, first.refresh_token, NOW + timedelta(seconds=12))
    assert e.value.code == "unauthorized"
    session.rollback()  # the request fails; the revocation must have been committed before that
    assert all(t.revoked_at is not None for t in tokens_of(session, first.user))
    with pytest.raises(GameError):
        refresh(session, second.refresh_token, NOW + timedelta(seconds=13))  # the newest token is dead too


def test_a_replay_inside_the_grace_window_only_renews_the_access_token(session):  # TC-A25 (service half)
    first = fresh_session(session)
    second = refresh(session, first.refresh_token, NOW + timedelta(seconds=1))
    session.commit()
    replay = refresh(session, first.refresh_token, NOW + timedelta(seconds=5))
    session.commit()
    assert replay.refresh_token is None  # the cookie the first answer set is left alone
    assert tokens.verify_access_token(replay.access_token, NOW + timedelta(seconds=5)).user_id == first.user.id
    assert all(t.revoked_at is None for t in tokens_of(session, first.user))
    assert len(tokens_of(session, first.user)) == 2  # no second live token was minted
    assert refresh(session, second.refresh_token, NOW + timedelta(seconds=6)).refresh_token  # the family still works


def test_the_grace_window_is_exactly_ten_seconds(session):
    first = fresh_session(session)
    refresh(session, first.refresh_token, NOW)
    session.commit()
    refresh(session, first.refresh_token, NOW + timedelta(seconds=10))  # still a race
    with pytest.raises(GameError):
        refresh(session, first.refresh_token, NOW + timedelta(seconds=10, microseconds=1))


def test_expired_revoked_unknown_and_empty_tokens_are_refused(session):  # TC-A26, A27, A29 (service half)
    first = fresh_session(session)
    with pytest.raises(GameError):
        refresh(session, first.refresh_token, NOW + timedelta(days=30, seconds=1))
    session.rollback()
    for raw in ("", "abc", tokens.new_refresh_token()):
        with pytest.raises(GameError) as e:
            refresh(session, raw)
        assert e.value.code == "unauthorized"
        session.rollback()
    auth_service.logout(session, NOW, raw_token=first.refresh_token)
    session.commit()
    with pytest.raises(GameError):
        refresh(session, first.refresh_token)
    session.rollback()
    assert count(session, RefreshToken) == 1  # nothing was created by any refusal


# ---------------------------------------------------------------- sign out


def test_logout_ends_that_session_and_leaves_the_users_other_sessions(session):  # TC-A30 (service half)
    a = fresh_session(session)
    b = login(session)
    session.commit()
    auth_service.logout(session, NOW, raw_token=a.refresh_token)
    session.commit()
    with pytest.raises(GameError):
        refresh(session, a.refresh_token)
    session.rollback()
    assert refresh(session, b.refresh_token).refresh_token  # the other device keeps working


def test_logout_with_an_unknown_token_is_harmless(session):  # TC-A32 (service half)
    auth_service.logout(session, NOW, raw_token="never-issued")
    auth_service.logout(session, NOW, raw_token="")


def test_logout_everywhere_ends_every_session_of_that_user_only(session):  # TC-A31 (service half)
    a1 = fresh_session(session)
    a2 = login(session)
    b = signup(session, "bina@example.com", ip="198.51.100.9")
    session.commit()
    auth_service.logout_all(session, NOW, user_id=a1.user.id)
    session.commit()
    for token in (a1.refresh_token, a2.refresh_token):
        with pytest.raises(GameError):
            refresh(session, token)
        session.rollback()
    assert refresh(session, b.refresh_token).refresh_token


# ---------------------------------------------------------------- the Google picture (TC-S06 to S09)

PICTURE = "https://lh3.googleusercontent.com/a/ACg8ocK=s96-c"
NEW_PICTURE = "https://lh3.googleusercontent.com/a/another-photo=s96-c"


def test_a_new_google_user_stores_the_picture(session):  # TC-S06
    r = google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=PICTURE))
    session.commit()
    assert r.user.picture == PICTURE


def test_a_returning_google_user_gets_the_current_picture(session):  # TC-S07
    first = google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=PICTURE))
    session.commit()
    again = google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=NEW_PICTURE))
    session.commit()
    assert again.user.id == first.user.id and count(session, User) == 1
    assert again.user.picture == NEW_PICTURE  # a new photo replaces the old


def test_google_sending_no_picture_clears_it(session):  # TC-S08
    google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=PICTURE))
    session.commit()
    r = google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=None))
    session.commit()
    assert r.user.picture is None


def test_linking_google_to_a_password_account_sets_the_picture(session):  # TC-S09
    created = old_account(session, "gita@example.com", name=None)
    session.commit()
    assert created.user.picture is None  # a password sign-up has none
    r = google(session, GoogleClaims(sub="g-1", email="gita@example.com", name="Gita Rai", picture=PICTURE))
    session.commit()
    assert count(session, User) == 1 and r.user.id == created.user.id
    assert r.user.picture == PICTURE
    assert r.user.password_hash is None and r.user.email_verified is True  # the existing linking rules are unchanged
