"""Who may call what: every protected route needs a valid session, and users cannot reach each other's data
(TC-A33, A34, A35, A37, A38, A39)."""
import uuid
from datetime import timedelta

import jwt
import pytest
from sqlalchemy import text

from app.api.cookies import ACCESS_COOKIE
from app.config import get_settings
from app.services import tokens
from tests.api.conftest import DAILY_WORD, guess, hint, me, start
from tests.conftest import DEFAULT_NOW, sign_in_new_user

SOME_GAME = str(uuid.uuid4())

PROTECTED = [
    ("GET", "/api/me", None),
    ("POST", "/api/games", {"mode": "daily"}),
    ("POST", f"/api/games/{SOME_GAME}/guesses", {"guess": "merit"}),
    ("POST", f"/api/games/{SOME_GAME}/hints", None),
    ("GET", "/api/words/merit", None),
    ("GET", "/api/speech?word=vivid&clip=word", None),
    ("GET", "/api/expressions/today", None),
]


def count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()


def call(client, method, path, body=None, headers=None):
    return client.request(method, path, json=body, headers=headers)


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED)
def test_every_protected_route_needs_a_session(client, engine, method, path, body):  # TC-A33
    res = call(client, method, path, body)
    assert res.status_code == 401
    assert res.json()["error"] == "unauthorized" and res.json()["message"]
    assert (count(engine, "players"), count(engine, "users")) == (0, 0)  # nothing is created on the way


# ---------------------------------------------------------------- bad access tokens


def forged_cookie(name: str) -> dict[str, str]:
    """A bad access cookie for a user who exists; `name` says what is wrong with it."""
    user = sign_in_new_user()
    secret = get_settings().jwt_secret
    claims = {
        "sub": str(user.user_id),
        "iat": int(DEFAULT_NOW.timestamp()),
        "exp": int((DEFAULT_NOW + timedelta(minutes=15)).timestamp()),
        "jti": "x",
    }
    good = tokens.issue_access_token(user.user_id, DEFAULT_NOW)
    bad = {
        "garbage": "not-a-token",
        "flipped-signature": good[:-3] + ("AAA" if not good.endswith("AAA") else "BBB"),
        "alg-none": jwt.encode(claims, None, algorithm="none"),
        "other-secret": jwt.encode(claims, "another-secret-" + "x" * 40, algorithm="HS256"),
        "unknown-user": jwt.encode({**claims, "sub": str(uuid.uuid4())}, secret, algorithm="HS256"),
        "expired": good,  # judged against a clock that has moved on, below
    }[name]
    return {"Cookie": f"{ACCESS_COOKIE}={bad}"}


@pytest.mark.parametrize("kind", ["garbage", "flipped-signature", "alg-none", "other-secret", "unknown-user", "expired"])
def test_a_bad_access_token_is_refused(client, clock, engine, kind):  # TC-A34
    cookie = forged_cookie(kind)
    users_before = count(engine, "users")
    if kind == "expired":
        clock.set(DEFAULT_NOW + timedelta(minutes=16))  # past the 15 minutes and the 30 s leeway
    for method, path, body in PROTECTED:
        res = call(client, method, path, body, cookie)
        assert res.status_code == 401 and res.json()["error"] == "unauthorized", (kind, path)
    assert count(engine, "users") == users_before and count(engine, "players") == users_before


def test_an_expired_token_works_again_within_the_leeway(client, clock):  # TC-A34
    user = sign_in_new_user()
    cookie = {"Cookie": f"{ACCESS_COOKIE}={tokens.issue_access_token(user.user_id, DEFAULT_NOW)}"}
    clock.set(DEFAULT_NOW + timedelta(minutes=15, seconds=20))
    assert me(client, cookie).status_code == 200


# ---------------------------------------------------------------- the old header


def test_the_player_id_header_alone_gets_nothing(client, engine):  # TC-A35
    res = client.get("/api/me", headers={"X-Player-Id": str(uuid.uuid4())})
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
    assert count(engine, "players") == 0


def test_the_player_id_header_cannot_override_the_session(client):  # TC-A35
    a, b = sign_in_new_user(), sign_in_new_user()
    start(client, a.headers, "practice")
    impersonating = {**a.headers, "X-Player-Id": str(b.player_id)}
    assert me(client, impersonating).json()["hasSavedPractice"] is True  # still a's data, not b's
    assert me(client, b.headers).json()["hasSavedPractice"] is False


# ---------------------------------------------------------------- isolation


def test_another_users_game_cannot_be_played_or_read(client, engine):  # TC-A37
    a, b = sign_in_new_user(), sign_in_new_user()
    game = start(client, a.headers).json()["gameId"]
    for res in (guess(client, b.headers, game, DAILY_WORD), hint(client, b.headers, game)):
        assert res.status_code == 404 and res.json()["error"] == "unknown-puzzle"
        assert DAILY_WORD not in res.text
    with engine.connect() as conn:
        row = conn.execute(text("SELECT guesses, bought, status FROM games WHERE id = :id"), {"id": game}).one()
    assert (row.guesses, row.bought, row.status) == ([], [], "in_progress")  # b changed nothing of a's


def test_a_deleted_user_is_signed_out_even_with_a_valid_token(client, engine):  # TC-A38
    user = sign_in_new_user()
    assert me(client, user.headers).status_code == 200
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user.user_id})
    res = me(client, user.headers)
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"


def test_one_users_progress_is_not_anothers(client):  # TC-A39
    a, b = sign_in_new_user(), sign_in_new_user()
    game = start(client, a.headers).json()["gameId"]
    assert guess(client, a.headers, game, DAILY_WORD).json()["won"] is True
    mine, theirs = me(client, a.headers).json()["stats"], me(client, b.headers).json()["stats"]
    assert mine["wins"] == 1 and mine["learned"] == [DAILY_WORD] and mine["badges"]
    assert (theirs["wins"], theirs["learned"], theirs["badges"], theirs["played"]) == (0, [], [], 0)
