"""CSRF defence for state-changing routes, on top of SameSite=Lax (TC-A47, A48, A49).

A browser reaches the API through the frontend's /api rewrite, so "this site" is X-Forwarded-Host when it is
present, else Host. The test client's Host is `testserver`.
"""
import pytest
from sqlalchemy import text

from tests.api.conftest import PASSWORD, login, logout, me, refresh, register, signup, start

EVIL = {"Origin": "https://evil.example"}


def games(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM games")).scalar()


def test_a_cross_site_post_is_refused_and_changes_nothing(client, engine):  # TC-A47
    register(client)
    assert start(client, EVIL).status_code == 403
    res = client.post("/api/games", json={"mode": "daily"}, headers=EVIL)
    assert res.status_code == 403 and res.json()["error"] == "forbidden" and res.json()["message"]
    assert games(engine) == 0  # no game was started
    assert logout(client, headers=EVIL).status_code == 403
    assert me(client, {}).status_code == 200  # still signed in: the forged logout did nothing
    assert refresh(client).status_code == 200  # and the session was not revoked


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://testserver.evil.example", "http://testserver:8080"])
def test_only_this_site_is_an_acceptable_origin(client, origin):  # TC-A47
    res = login(client, headers={"Origin": origin})
    assert res.status_code == 403 and res.json()["error"] == "forbidden"


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"])
def test_a_body_that_is_not_json_is_refused(client, engine, content_type):  # TC-A48
    register(client)
    for path in ("/api/auth/login", "/api/games"):
        res = client.post(path, content='{"mode": "daily"}', headers={"Content-Type": content_type})
        assert res.status_code == 400 and res.json()["error"] == "bad-request", path
    assert games(engine) == 0


def test_a_form_post_is_not_a_login(client):  # TC-A48
    res = client.post("/api/auth/login", data={"email": "asha@example.com", "password": PASSWORD})
    assert res.status_code == 400


def test_posts_without_a_body_are_not_refused_for_lacking_one(client):  # TC-A48
    register(client)
    game = start(client, {}).json()["gameId"]
    assert client.post(f"/api/games/{game}/hints").status_code == 200  # no body, no Content-Type
    assert client.post("/api/auth/refresh").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200


def test_the_same_site_the_proxy_and_non_browsers_are_accepted(client):  # TC-A49
    register(client)
    for headers in (
        {"Origin": "http://testserver"},  # straight to the backend
        {},  # curl, tests, server-to-server: no Origin at all
        {"Origin": "http://localhost:3000", "X-Forwarded-Host": "localhost:3000"},  # through the frontend's rewrite
        {"Origin": "HTTP://LOCALHOST:3000", "X-Forwarded-Host": "localhost:3000"},  # host names compare case-blind
        {"Origin": "http://app.example.com", "X-Forwarded-Host": "app.example.com, proxy.internal"},  # first of a list
    ):
        assert login(client, headers=headers).status_code == 200, headers


def test_the_forwarded_host_wins_over_the_host(client):  # TC-A49
    # Origin names the backend's own host, but the browser-facing host (forwarded) is different: not same-origin.
    res = login(client, headers={"Origin": "http://testserver", "X-Forwarded-Host": "app.example.com"})
    assert res.status_code == 403


def test_reading_is_never_blocked_by_the_origin_check(client):
    register(client)
    assert client.get("/api/me", headers=EVIL).status_code == 200
