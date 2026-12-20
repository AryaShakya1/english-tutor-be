"""Cookies, refresh and logout over HTTP (TC-A18, A20 to A32)."""
import hashlib
import logging
import secrets
from datetime import timedelta

import jwt
from sqlalchemy import text

from tests.api.conftest import (
    cleared,
    login,
    logout,
    logout_all,
    me,
    only_cookie,
    refresh,
    register,
    set_cookies,
)
from tests.conftest import DEFAULT_NOW

NOW = DEFAULT_NOW
DAY = timedelta(days=1)


def rows(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params).all())


def tokens_in_db(engine):
    return rows(engine, "SELECT family_id, token_hash, expires_at, used_at, revoked_at FROM refresh_tokens ORDER BY created_at, id")


def refresh_with(make_client, token: str):
    """Presents one specific refresh token from a device that holds nothing else."""
    return refresh(make_client(), headers=only_cookie("refresh_token", token))


# ---------------------------------------------------------------- cookie attributes


def test_the_access_cookie_is_http_only_lax_scoped_to_the_api_and_secure(client, settings_env):  # TC-A18
    settings_env(cookie_secure=True)
    access = set_cookies(register(client))["access_token"]
    assert access["httponly"] and access["samesite"].lower() == "lax" and access["secure"]
    assert access["path"] == "/api" and access["max-age"] == "900"


def test_the_refresh_cookie_is_http_only_lax_scoped_to_the_auth_routes_and_secure(client, settings_env):  # TC-A22
    settings_env(cookie_secure=True)
    refresh_cookie = set_cookies(register(client))["refresh_token"]
    assert refresh_cookie["httponly"] and refresh_cookie["samesite"].lower() == "lax" and refresh_cookie["secure"]
    assert refresh_cookie["path"] == "/api/auth" and refresh_cookie["max-age"] == str(30 * 86400)


def test_secure_can_be_switched_off_for_local_http(client):  # TC-A20
    cookies = set_cookies(register(client))  # the test environment has COOKIE_SECURE=false
    for name in ("access_token", "refresh_token"):
        assert not cookies[name]["secure"]
        assert cookies[name]["httponly"] and cookies[name]["samesite"].lower() == "lax"


def test_lifetimes_come_from_settings(client, engine, settings_env):  # TC-A21
    settings_env(access_token_ttl_seconds=60, refresh_token_ttl_days=1)
    res = register(client)
    cookies = set_cookies(res)
    assert cookies["access_token"]["max-age"] == "60" and cookies["refresh_token"]["max-age"] == "86400"
    claims = jwt.decode(res.cookies.get("access_token"), options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == 60
    assert tokens_in_db(engine)[0].expires_at == NOW + DAY


def test_only_a_hash_of_the_refresh_token_is_stored(client, engine):  # TC-A22
    value = register(client).cookies.get("refresh_token")
    (row,) = tokens_in_db(engine)
    assert row.token_hash == hashlib.sha256(value.encode()).hexdigest() != value
    assert value not in str(rows(engine, "SELECT t::text FROM refresh_tokens t"))


# ---------------------------------------------------------------- refresh


def test_refresh_swaps_the_token_inside_the_same_family(client, clock, engine):  # TC-A23
    first = register(client)
    t1 = first.cookies.get("refresh_token")
    clock.set(NOW + timedelta(minutes=20))  # the access token has run out; the session has not
    assert me(client, {}).status_code == 401
    res = refresh(client)
    assert res.status_code == 200 and res.json()["user"]["email"] == "asha@example.com"
    cookies = set_cookies(res)
    assert set(cookies) == {"access_token", "refresh_token"}
    assert cookies["refresh_token"].value != t1
    old, new = tokens_in_db(engine)
    assert old.used_at == NOW + timedelta(minutes=20) and new.used_at is None and old.family_id == new.family_id
    assert me(client, {}).status_code == 200  # the new access cookie works


def test_a_replayed_token_after_the_grace_window_ends_the_whole_session(client, make_client, clock, engine, caplog):  # TC-A24
    caplog.set_level(logging.WARNING, logger="english_tutor")
    t1 = register(client).cookies.get("refresh_token")
    second = refresh(client)  # T1 -> T2
    t2 = second.cookies.get("refresh_token")
    clock.set(NOW + timedelta(seconds=11))
    replay = refresh_with(make_client, t1)
    assert replay.status_code == 401 and replay.json()["error"] == "unauthorized"
    assert cleared(replay) == {"access_token", "refresh_token"}
    assert all(r.revoked_at is not None for r in tokens_in_db(engine))
    assert refresh_with(make_client, t2).status_code == 401  # the newest token went with it
    assert "reuse" in caplog.text and t1 not in caplog.text and t2 not in caplog.text


def test_a_replay_inside_the_grace_window_is_tolerated(client, make_client, clock, engine):  # TC-A25
    t1 = register(client).cookies.get("refresh_token")
    refresh(client)  # T1 -> T2: the first tab's request, answered
    clock.set(NOW + timedelta(seconds=5))
    replay = refresh_with(make_client, t1)  # the second tab, which had sent T1 just before that answer arrived
    assert replay.status_code == 200
    assert set(set_cookies(replay)) == {"access_token"}  # it must not overwrite the cookie the first answer set
    assert all(r.revoked_at is None for r in tokens_in_db(engine)) and len(tokens_in_db(engine)) == 2
    assert refresh(client).status_code == 200  # the browser's own token, T2, still works


def test_an_expired_refresh_token_is_refused_and_the_cookies_cleared(client, clock):  # TC-A26
    register(client)
    clock.set(NOW + 30 * DAY + timedelta(seconds=1))
    res = refresh(client)
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
    assert cleared(res) == {"access_token", "refresh_token"}


def test_a_missing_or_made_up_refresh_cookie_changes_nothing(client, make_client, engine):  # TC-A27
    register(client)
    before = tokens_in_db(engine)
    for headers in ({}, only_cookie("refresh_token", "abc"), only_cookie("refresh_token", secrets.token_urlsafe(32))):
        res = refresh(make_client(), headers=headers)
        assert res.status_code == 401 and res.json()["error"] == "unauthorized"
    assert tokens_in_db(engine) == before


def test_each_refresh_starts_a_new_30_day_window(client, clock, engine):  # TC-A28
    register(client)
    clock.set(NOW + 20 * DAY)
    res = refresh(client)
    assert set_cookies(res)["refresh_token"]["max-age"] == str(30 * 86400)
    assert tokens_in_db(engine)[1].expires_at == NOW + 50 * DAY  # 30 days from the refresh, not from the login


def test_a_revoked_token_cannot_refresh(client, engine):  # TC-A29
    register(client)
    with engine.begin() as conn:
        conn.execute(text("UPDATE refresh_tokens SET revoked_at = now()"))
    res = refresh(client)
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"


# ---------------------------------------------------------------- logout


def test_logout_ends_this_session_and_only_this_one(client, make_client, engine):  # TC-A30
    register(client)
    other_device = make_client()
    login(other_device)
    t1 = client.cookies.get("refresh_token")
    res = logout(client)
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert cleared(res) == {"access_token", "refresh_token"}
    assert me(client, {}).status_code == 401
    assert refresh_with(make_client, t1).status_code == 401  # the token itself is dead, not just the cookie
    assert refresh(other_device).status_code == 200  # the other device is untouched


def test_logout_everywhere_ends_every_session_of_the_user(client, make_client):  # TC-A31
    register(client)
    second, third = make_client(), make_client()
    login(second)
    t_first, t_second = client.cookies.get("refresh_token"), second.cookies.get("refresh_token")
    stranger = make_client()
    register(stranger, email="bina@example.com", name="Bina")
    res = logout_all(client)
    assert res.status_code == 200 and res.json() == {"ok": True} and cleared(res) == {"access_token", "refresh_token"}
    assert refresh_with(make_client, t_first).status_code == 401
    assert refresh_with(make_client, t_second).status_code == 401
    assert third.get("/api/me").status_code == 401
    assert refresh(stranger).status_code == 200  # someone else's session is untouched


def test_logout_needs_no_session_but_logout_everywhere_does(client):  # TC-A32
    res = logout(client)
    assert res.status_code == 200 and cleared(res) == {"access_token", "refresh_token"}
    res = logout_all(client)
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
