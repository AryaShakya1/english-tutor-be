"""Rate limits over HTTP (TC-A42 to A46), and which address they are counted against.

Most tests turn on one trusted proxy (`behind_proxy`), so each request's X-Forwarded-For stands for a client
address. Without it every request comes from the test client's own address.
"""
from datetime import timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import PASSWORD, login, post, register, signup
from tests.conftest import DEFAULT_NOW

NOW = DEFAULT_NOW


@pytest.fixture
def behind_proxy(settings_env):
    settings_env(trusted_proxy_hops=1)


def statuses(responses) -> list[int]:
    return [r.status_code for r in responses]


def user_count(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM users")).scalar()


# ---------------------------------------------------------------- per email


def test_six_failed_logins_lock_the_email_even_for_the_right_password(client, behind_proxy):  # TC-A42
    assert register(client, ip="10.9.9.9").status_code == 200
    failures = [login(client, password="wrong password", ip=f"10.0.0.{i}") for i in range(1, 7)]
    assert statuses(failures) == [401, 401, 401, 401, 401, 429]
    assert failures[-1].json()["error"] == "rate-limited" and failures[-1].json()["message"]
    assert login(client, ip="10.0.0.7").status_code == 429  # the right password does not get in while locked
    register(client, email="bina@example.com", name="Bina", ip="10.9.9.8")
    assert login(client, email="bina@example.com", ip="10.0.0.8").status_code == 200  # another email is unaffected


# ---------------------------------------------------------------- per address


def test_the_21st_attempt_from_one_address_is_refused(client, behind_proxy):  # TC-A43
    results = [login(client, email=f"nobody{i}@example.com", ip="10.1.1.1") for i in range(21)]
    assert statuses(results) == [401] * 20 + [429]
    assert login(client, email="nobody99@example.com", ip="10.1.1.2").status_code == 401  # another address is fine


def test_the_11th_signup_from_one_address_in_an_hour_is_refused(client, engine, behind_proxy):  # TC-A44
    results = [signup(client, email=f"user{i}@example.com", ip="10.2.2.2") for i in range(11)]
    assert statuses(results) == [200] * 10 + [429]
    assert user_count(engine) == 10  # the 11th made no account


# ---------------------------------------------------------------- windows and instances


def test_limits_reset_when_their_window_ends(client, clock, behind_proxy):  # TC-A45
    register(client, ip="10.9.9.9")
    for i in range(5):
        login(client, password="wrong password", ip=f"10.0.0.{i}")
    assert login(client, ip="10.0.0.50").status_code == 429
    clock.set(NOW + timedelta(minutes=15, seconds=1))
    assert login(client, ip="10.0.0.51").status_code == 200


def test_the_signup_limit_resets_after_an_hour(client, clock, behind_proxy):  # TC-A45
    for i in range(10):
        assert signup(client, email=f"user{i}@example.com", ip="10.2.2.2").status_code == 200
    assert signup(client, email="late@example.com", ip="10.2.2.2").status_code == 429
    clock.set(NOW + timedelta(hours=1, seconds=1))
    assert signup(client, email="late@example.com", ip="10.2.2.2").status_code == 200


def test_the_limit_is_shared_by_every_app_instance(client, make_client, behind_proxy):  # TC-A46
    register(client, ip="10.9.9.9")
    second_instance = make_client()
    through_first = [login(client, password="wrong password", ip=f"10.0.0.{i}") for i in range(3)]
    through_second = [login(second_instance, password="wrong password", ip=f"10.0.1.{i}") for i in range(3)]
    assert statuses(through_first) == [401, 401, 401]
    assert statuses(through_second) == [401, 401, 429]  # the 6th failure overall, whichever instance gets it


def test_successful_logins_do_not_use_up_the_failure_budget(client, make_client, behind_proxy):  # TC-A46
    register(client, ip="10.9.9.9")
    for i in range(6):
        assert login(make_client(), ip=f"10.0.0.{i}").status_code == 200
    assert login(client, password="wrong password", ip="10.0.0.99").status_code == 401  # not 429: nothing was spent


# ---------------------------------------------------------------- which address counts


def test_without_a_trusted_proxy_the_forwarded_header_is_ignored(client):
    results = [login(client, email=f"nobody{i}@example.com", ip=f"10.3.3.{i}") for i in range(21)]
    assert statuses(results) == [401] * 20 + [429]  # a made-up header cannot dodge the limit


def test_made_up_entries_to_the_left_are_never_believed(client, behind_proxy):
    results = [login(client, email=f"nobody{i}@example.com", ip=f"made-up-{i}, 10.4.4.4") for i in range(21)]
    assert statuses(results) == [401] * 20 + [429]  # the proxy's entry, on the right, is what counts


def test_different_clients_behind_the_proxy_have_separate_limits(client, behind_proxy):
    results = [login(client, email=f"nobody{i}@example.com", ip=f"10.5.5.{i}") for i in range(25)]
    assert statuses(results) == [401] * 25


def test_two_proxies_use_the_second_entry_from_the_right(client, settings_env):
    settings_env(trusted_proxy_hops=2)
    results = [login(client, email=f"nobody{i}@example.com", ip=f"10.6.6.{i}, 192.168.0.1") for i in range(25)]
    assert statuses(results) == [401] * 25  # the client is the entry before the last proxy's
    same_client = [login(client, email=f"other{i}@example.com", ip="10.7.7.7, 192.168.0.1") for i in range(21)]
    assert statuses(same_client) == [401] * 20 + [429]


def test_a_header_shorter_than_the_trusted_chain_falls_back_to_the_socket_address(client, settings_env):
    settings_env(trusted_proxy_hops=2)
    results = [login(client, email=f"nobody{i}@example.com", ip=f"10.8.8.{i}") for i in range(21)]  # one entry, two hops
    assert statuses(results) == [401] * 20 + [429]  # all counted against the one socket address
