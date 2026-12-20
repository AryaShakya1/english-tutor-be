"""The team activity route: the newest lines, privacy, and who may ask (TC-015 to TC-017)."""
from datetime import timedelta

from sqlalchemy.orm import Session

from app.db.models import TeamEvent
from app.db.session import get_engine
from tests.api.test_boards import team_of
from tests.conftest import DEFAULT_NOW, sign_in_new_user


def put_event(team_id, user_id, minutes_ago, kind="word", ref="", detail=None):
    with Session(get_engine()) as s:
        s.add(TeamEvent(
            team_id=team_id, user_id=user_id, kind=kind, ref=ref or f"r{minutes_ago}", detail=detail or {"won": True, "guesses": 3},
            created_at=DEFAULT_NOW - timedelta(minutes=minutes_ago),
        ))
        s.commit()


def activity(client, who, team_id, expect=200):
    res = client.get(f"/api/teams/{team_id}/activity", headers=who.headers)
    assert res.status_code == expect, res.text
    return res.json()


def test_the_newest_ten_come_first_with_their_age(client):  # TC-015
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    for minutes in range(1, 13):
        put_event(team_id, ann.user_id if minutes % 2 else owner.user_id, minutes)
    body = activity(client, owner, team_id)
    assert body["teamId"] == team_id and len(body["events"]) == 10
    items = [i for i in body["events"] if i["kind"] == "word"]  # (the two join lines are the newest, at age 0)
    assert [i["ageSeconds"] for i in items] == [m * 60 for m in range(1, 9)]
    assert set(items[0]) == {"id", "kind", "name", "picture", "isYou", "detail", "ageSeconds"}
    assert items[0]["name"] == "Ann" and items[0]["isYou"] is False and items[1]["name"] == "Owner" and items[1]["isYou"] is True
    assert items[0]["detail"] == {"won": True, "guesses": 3}


def test_a_new_team_has_an_empty_feed_after_its_own_join_line(client):  # TC-015
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    assert [i["kind"] for i in activity(client, owner, team_id)["events"]] == ["joined"]


def test_a_member_without_a_name_is_a_neutral_player_and_no_email_leaks(client):  # TC-016
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    nameless = sign_in_new_user(email="kiran.rai@example.com")
    from tests.api.test_teams import invite, join
    assert join(client, nameless.headers, invite(client, owner.headers, team_id).json()["code"]).status_code == 200
    res = client.get(f"/api/teams/{team_id}/activity", headers=owner.headers)
    assert "kiran" not in res.text and "example.com" not in res.text
    assert f"Player {str(nameless.user_id)[:4]}" in [e["name"] for e in res.json()["events"]]


def test_only_members_may_read_the_feed(client):  # TC-017
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    outsider = sign_in_new_user(name="Outsider")
    for bad in (team_id, "not-a-uuid", "3f1d6c0e-8a52-4d7b-9c1e-5a2b7d9e4f10"):
        res = client.get(f"/api/teams/{bad}/activity", headers=outsider.headers)
        assert res.status_code == 404 and res.json()["error"] == "unknown-team"
    assert client.get(f"/api/teams/{team_id}/activity").status_code == 401


def test_a_started_line_from_before_nepal_midnight_is_not_shown(client):  # activity-started: stale starts
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    # DEFAULT_NOW is 11:45 in Nepal, so today began 705 minutes ago.
    put_event(team_id, ann.user_id, 700, kind="started", ref="today", detail={"game": "word"})
    put_event(team_id, ann.user_id, 710, kind="started", ref="yesterday", detail={"game": "crossword"})
    put_event(team_id, ann.user_id, 710, kind="word", ref="old-finish")
    kinds = [(i["kind"], i["detail"]) for i in activity(client, owner, team_id)["events"] if i["kind"] != "joined"]
    assert kinds == [("started", {"game": "word"}), ("word", {"won": True, "guesses": 3})]
