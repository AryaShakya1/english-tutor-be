"""The admin console: richer overview, team captain and streak, player columns, today's activity and the invite log."""
import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import TODAY
from tests.api.test_admin import ADMIN_EMAIL, google_client
from tests.api.test_boards import play, team_of
from tests.conftest import sign_in_new_user


@pytest.fixture
def admin(make_client, settings_env):
    settings_env(super_admin_emails=ADMIN_EMAIL)
    return google_client(make_client)


def solve_crossword(engine, user_id, hints=1):
    with engine.begin() as conn:
        pid = conn.execute(text("SELECT id FROM players WHERE user_id = :u"), {"u": user_id}).scalar()
        conn.execute(
            text(
                "INSERT INTO crossword_runs (id, player_id, day, letters, hints_used, status, solved_at, created_at) "
                "VALUES (:i, :p, :d, :l, :h, 'solved', now(), now() - interval '4 minutes')"
            ),
            {"i": uuid.uuid4(), "p": pid, "d": TODAY, "l": "#" * 25, "h": hints},
        )


def row(admin, person):
    return next(p for p in admin.get("/api/admin/players").json()["players"] if p["userId"] == str(person.user_id))


def test_overview_counts_each_game_and_anyone_who_played_either(client, admin, engine):
    owner = sign_in_new_user(name="Owner")
    _, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    solve_crossword(engine, ann.user_id)  # Ann did both: she counts once
    solve_crossword(engine, bob.user_id)
    body = admin.get("/api/admin/overview").json()
    assert (body["playedToday"], body["playedWordToday"], body["playedCrosswordToday"]) == (2, 1, 2)
    assert body["avgTeamSize"] == 3.0 and body["newThisWeek"] >= 3


def test_a_team_row_names_its_captain_and_its_longest_live_streak(client, admin):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    got = admin.get("/api/admin/teams").json()["teams"][0]
    assert (got["id"], got["captain"], got["streak"]) == (team_id, "Owner", 1)


def test_a_player_row_shows_who_invited_them_their_streak_points_and_todays_games(client, admin, engine):
    owner = sign_in_new_user(name="Owner")
    _, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    solve_crossword(engine, ann.user_id)
    a, b = row(admin, ann), row(admin, bob)
    assert (a["invitedBy"], a["streak"], a["todayWord"], a["todayCrossword"]) == ("Owner", 1, "solved", "solved")
    assert a["points"] > 0
    assert (b["invitedBy"], b["streak"], b["points"], b["todayWord"], b["todayCrossword"]) == ("Owner", 0, 0, "not_started", "not_started")
    assert row(admin, owner)["invitedBy"] is None  # the captain founded it


def test_activity_summarises_today_and_lists_the_latest_sessions(client, admin, engine):
    owner = sign_in_new_user(name="Owner")
    _, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    play(client, bob, wrong=6, win=False)
    solve_crossword(engine, ann.user_id, hints=2)
    body = admin.get("/api/admin/activity").json()
    word, cw = body["word"], body["crossword"]
    assert (word["finished"], word["active"], word["winRate"], word["average"]) == (2, 2, 0.5, 2.0)
    assert (cw["finished"], cw["active"], cw["hints"]) == (1, 1, 2) and 238 <= cw["average"] <= 242
    assert {(i["player"], i["mode"], i["status"]) for i in body["recent"]} == {
        ("Ann", "word", "solved"), ("Bob", "word", "not_solved"), ("Ann", "crossword", "solved"),
    }
    assert [i["at"] for i in body["recent"]] == sorted((i["at"] for i in body["recent"]), reverse=True)


def test_the_invite_log_says_who_invited_whom_and_never_the_code(client, admin):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    client.post(f"/api/teams/{team_id}/invites", headers=owner.headers)  # a code nobody used yet
    res = admin.get("/api/admin/invites")
    log = res.json()["invites"]
    assert {(i["inviter"], i["invited"], i["status"], i["kind"]) for i in log} == {
        ("Owner", "Ann", "accepted", "code"), ("Owner", None, "pending", "code"),
    }
    assert "code" not in {k for i in log for k in i} and "token" not in res.text and "hash" not in res.text.lower()
