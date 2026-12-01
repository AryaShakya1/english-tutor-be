"""Rate-limit counters at service level; the HTTP behaviour on top is TC-A42 to TC-A46."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.services import rate_limit
from app.services.errors import GameError
from app.services.rate_limit import ATTEMPTS_PER_IP, LOGIN_FAILURES_PER_EMAIL, SIGNUPS_PER_IP
from tests.conftest import DEFAULT_NOW

NOW = DEFAULT_NOW  # 06:00:00 UTC, the start of a 15 minute and of a one hour window


def test_hits_are_counted_per_rule_and_key(session):
    for _ in range(3):
        rate_limit.hit(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
    rate_limit.hit(session, LOGIN_FAILURES_PER_EMAIL, "b@x.com", NOW)
    rate_limit.hit(session, ATTEMPTS_PER_IP, "a@x.com", NOW)  # the same key under another rule is separate
    assert rate_limit.count(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW) == 3
    assert rate_limit.count(session, LOGIN_FAILURES_PER_EMAIL, "b@x.com", NOW) == 1
    assert rate_limit.count(session, ATTEMPTS_PER_IP, "a@x.com", NOW) == 1
    assert rate_limit.count(session, LOGIN_FAILURES_PER_EMAIL, "nobody@x.com", NOW) == 0


def test_hit_returns_the_new_total(session):
    assert [rate_limit.hit(session, SIGNUPS_PER_IP, "1.2.3.4", NOW) for _ in range(3)] == [1, 2, 3]


def test_check_allows_up_to_the_limit_and_refuses_after(session):  # TC-A42 (service half)
    for _ in range(5):
        rate_limit.check(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
        rate_limit.hit(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
    with pytest.raises(GameError) as e:
        rate_limit.check(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
    assert e.value.code == "rate-limited" and e.value.message
    rate_limit.check(session, LOGIN_FAILURES_PER_EMAIL, "someone-else@x.com", NOW)


def test_attempts_per_ip_allow_20_and_refuse_the_21st(session):  # TC-A43 (service half)
    for _ in range(20):
        rate_limit.check_and_hit(session, ATTEMPTS_PER_IP, "9.9.9.9", NOW)
    with pytest.raises(GameError) as e:
        rate_limit.check_and_hit(session, ATTEMPTS_PER_IP, "9.9.9.9", NOW)
    assert e.value.code == "rate-limited"
    rate_limit.check_and_hit(session, ATTEMPTS_PER_IP, "8.8.8.8", NOW)  # another address is unaffected


def test_signups_per_ip_allow_10_and_refuse_the_11th(session):  # TC-A44 (service half)
    for _ in range(10):
        rate_limit.check_and_hit(session, SIGNUPS_PER_IP, "9.9.9.9", NOW)
    with pytest.raises(GameError):
        rate_limit.check_and_hit(session, SIGNUPS_PER_IP, "9.9.9.9", NOW)


def test_a_15_minute_window_ends_on_the_quarter_hour(session):  # TC-A45 (service half)
    for _ in range(5):
        rate_limit.hit(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
    assert rate_limit.count(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW + timedelta(minutes=14, seconds=59)) == 5
    later = NOW + timedelta(minutes=15)
    assert rate_limit.count(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", later) == 0
    rate_limit.check(session, LOGIN_FAILURES_PER_EMAIL, "a@x.com", later)


def test_a_limit_that_has_run_out_is_free_again_after_the_window(session):  # TC-A45 (service half)
    for _ in range(10):
        rate_limit.check_and_hit(session, SIGNUPS_PER_IP, "9.9.9.9", NOW)
    with pytest.raises(GameError):
        rate_limit.check_and_hit(session, SIGNUPS_PER_IP, "9.9.9.9", NOW + timedelta(minutes=59))
    rate_limit.check_and_hit(session, SIGNUPS_PER_IP, "9.9.9.9", NOW + timedelta(hours=1, seconds=1))


def test_counts_are_shared_by_every_session_on_the_database(engine):  # TC-A46 (service half)
    with Session(engine) as a, Session(engine) as b, Session(engine) as c:
        for _ in range(3):
            rate_limit.hit(a, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
        a.commit()
        for _ in range(3):
            rate_limit.hit(b, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)
        b.commit()
        assert rate_limit.count(c, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW) == 6
        with pytest.raises(GameError):
            rate_limit.check(c, LOGIN_FAILURES_PER_EMAIL, "a@x.com", NOW)


def test_simultaneous_hits_are_not_lost(engine):  # TC-A46 (service half)
    def one_hit(_):
        with Session(engine) as s:
            rate_limit.hit(s, ATTEMPTS_PER_IP, "7.7.7.7", NOW)
            s.commit()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one_hit, range(24)))
    with Session(engine) as s:
        assert rate_limit.count(s, ATTEMPTS_PER_IP, "7.7.7.7", NOW) == 24
