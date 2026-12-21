"""Roles, the SUPER_ADMIN_EMAILS bootstrap, and the super-admin dashboard (TC-A01 to TC-A03)."""
from datetime import timedelta

import pytest

from app.services.google_identity import GoogleClaims, get_id_token_verifier
from tests.api.conftest import DAILY_WORD, TODAY, guess, login, me, post, register, signup, start, verify
from tests.api.test_boards import board, play, team_of
from tests.api.test_teams import make_team
from tests.conftest import sign_in_new_user

ADMIN_EMAIL = "boss@example.com"


@pytest.fixture
def admin_env(settings_env):
    settings_env(super_admin_emails=f"  {ADMIN_EMAIL.upper()} , other@example.com ")


def google_client(make_client, email=ADMIN_EMAIL, sub="g-boss"):
    """A device signed in with Google, which proves the address: the only kind of sign-in that can be promoted."""

    class Verifier:
        def verify(self, credential):
            return GoogleClaims(sub=sub, email=email, name="Boss", picture=None)

    device = make_client()
    device.app.dependency_overrides[get_id_token_verifier] = lambda: Verifier()
    res = post(device, "/api/auth/google", {"credential": "x"})
    assert res.status_code == 200
    return device


def test_a_listed_email_that_google_has_verified_becomes_super_admin(make_client, admin_env):  # TC-A01
    device = google_client(make_client)
    assert device.get("/api/me").json()["user"]["role"] == "super_admin"


def test_a_password_sign_up_with_a_listed_email_is_no_admin_until_its_link_is_opened(client, admin_env):  # TC-A01, TC-042
    # Anyone could register the listed address before its owner does: until the emailed link proves it, nothing starts.
    assert signup(client, email=ADMIN_EMAIL, name="Squatter").status_code == 200
    assert client.get("/api/admin/overview").status_code == 401  # no session at all
    assert login(client, email=ADMIN_EMAIL).status_code == 403
    assert client.get("/api/admin/overview").status_code == 401
    # The inbox owner opens the link: now the address is proven, and only now does the listing apply.
    assert verify(client, client.mailer.token(ADMIN_EMAIL)).status_code == 200
    assert me(client, {}).json()["user"]["role"] == "super_admin"


def test_google_proving_the_address_promotes_the_account_and_ends_the_squatter(client, make_client, admin_env):  # TC-A01
    signup(client, email=ADMIN_EMAIL, name="Squatter")  # never opens the link
    owner = google_client(make_client)
    assert owner.get("/api/admin/overview").status_code == 200
    assert login(make_client(), email=ADMIN_EMAIL).status_code == 401  # the squatter's password is gone


def test_a_super_admin_is_demoted_when_unlisted_and_a_user_is_promoted_when_listed(make_client, settings_env):  # TC-A01
    settings_env(super_admin_emails="")
    assert google_client(make_client).get("/api/me").json()["user"]["role"] == "user"
    settings_env(super_admin_emails=ADMIN_EMAIL)
    assert google_client(make_client).get("/api/me").json()["user"]["role"] == "super_admin"
    settings_env(super_admin_emails="")
    again = google_client(make_client)
    assert again.get("/api/me").json()["user"]["role"] == "user"
    assert again.get("/api/admin/overview").status_code == 403  # read from the database on every request


def test_nobody_can_make_themselves_super_admin(client, headers, admin_env):  # TC-A01
    for method, path in (("PUT", "/api/me"), ("POST", "/api/admin/promote"), ("PUT", "/api/users/role")):
        assert client.request(method, path, json={"role": "super_admin"}, headers=headers).status_code in (404, 405)
    assert me(client, headers).json()["user"]["role"] == "user"


ADMIN_ROUTES = ("/api/admin/overview", "/api/admin/activity", "/api/admin/invites", "/api/admin/teams", "/api/admin/teams/x", "/api/admin/teams/x/members/y/history")


@pytest.mark.parametrize("path", ADMIN_ROUTES)
def test_admin_routes_refuse_everyone_else(client, headers, path):  # TC-A02
    assert client.get(path, headers=headers).status_code == 403
    assert client.get(path).status_code == 401


def test_overview_counts_users_logins_teams_and_play(client, make_client, clock, admin_env, engine):  # TC-A02
    people = [sign_in_new_user(name=n) for n in ("A", "B", "C")]
    team_of(client, people[0], "Joiner")
    play(client, people[1])
    admin = google_client(make_client)
    old = make_client()
    register(old, email="old@example.com")
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET last_login_at = :t WHERE email = 'old@example.com'"), {"t": clock.now() - timedelta(days=3)})
    body = admin.get("/api/admin/overview").json()
    assert body == {
        "totalUsers": 6, "loggedInToday": 1, "loggedIn7Days": 2, "totalTeams": 1, "playedToday": 1,
        "newThisWeek": 6, "avgTeamSize": 2.0, "playedWordToday": 1, "playedCrosswordToday": 0,
    }


def test_team_list_search_and_detail_with_stats_and_history(client, make_client, admin_env):  # TC-A02
    owner = sign_in_new_user(name="Owner", email="owner@example.com")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    other_id = make_team(client, sign_in_new_user().headers, "Another one")
    play(client, ann, wrong=1)
    play(client, bob, wrong=6, win=False)  # six misses: a finished, lost game
    admin = google_client(make_client)
    listed = admin.get("/api/admin/teams").json()["teams"]
    assert {t["name"] for t in listed} == {"Study Group", "Another one"}
    row = next(t for t in listed if t["id"] == team_id)
    assert (row["memberCount"], row["playedToday"]) == (3, 2) and row["lastActivity"]
    assert [t["name"] for t in admin.get("/api/admin/teams?q=anoth").json()["teams"]] == ["Another one"]
    assert admin.get("/api/admin/teams?q=%25").json()["teams"] == []  # a percent sign is text, not a wildcard
    detail = admin.get(f"/api/admin/teams/{team_id}").json()
    assert detail["memberCount"] == 3 and detail["playedToday"] == 2
    assert detail["solveRate"] == 0.5 and detail["averageGuesses"] == 2.0
    assert {m["email"] for m in detail["members"]} >= {"owner@example.com"}
    history = admin.get(f"/api/admin/teams/{team_id}/members/{bob.user_id}/history").json()
    game = history["games"][0]
    assert (game["word"], game["status"], game["won"], len(game["guesses"])) == (DAILY_WORD, "lost", False, 6)
    assert admin.get(f"/api/admin/teams/{team_id}/members/{sign_in_new_user().user_id}/history").status_code == 404
    assert admin.get("/api/admin/teams/not-a-uuid").status_code == 404


def test_no_secret_ever_appears_in_admin_or_team_responses(client, make_client, admin_env):  # TC-A03
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner, "Ann")
    admin = google_client(make_client)
    bodies = [
        admin.get("/api/admin/overview").text, admin.get("/api/admin/teams").text, admin.get(f"/api/admin/teams/{team_id}").text,
        me(client, owner.headers).text, client.get(f"/api/teams/{team_id}/leaderboard", headers=owner.headers).text,
    ]
    for text_ in bodies:
        for secret in ("passwordHash", "password_hash", "tokenHash", "token_hash", "argon2", "refresh", "access_token"):
            assert secret not in text_, secret
