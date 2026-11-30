"""Players and /api/me (TC-001, 002, 003, 004)."""
from datetime import datetime, timezone

from sqlalchemy import text

from tests.api.conftest import TODAY, me, other_headers, start


def players_in_db(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM players")).scalar()


def test_a_new_player_is_created_with_zeroed_stats(client, headers, player_id, engine):  # TC-001
    res = me(client, headers)
    assert res.status_code == 200
    assert players_in_db(engine) == 1
    body = res.json()
    assert body["stats"] == {
        "streak": 0, "best": 0, "lastWinDay": None, "played": 0, "wins": 0, "learned": [], "xp": 0, "badges": [],
    }


def test_missing_or_malformed_player_id_is_a_bad_request(client, engine):  # TC-002
    for h in ({}, {"X-Player-Id": "abc"}, {"X-Player-Id": ""}):
        res = client.get("/api/me", headers=h)
        assert res.status_code == 400
        assert res.json()["error"] == "bad-request" and res.json()["message"]
    assert players_in_db(engine) == 0


def test_the_same_id_is_the_same_player_and_ids_are_isolated(client, headers):  # TC-003
    start(client, headers)
    start(client, headers, "practice")
    mine = me(client, headers).json()
    assert mine["hasSavedPractice"] is True and mine["lastMode"] == "practice"
    stranger = me(client, other_headers()).json()
    assert stranger["hasSavedPractice"] is False and stranger["lastMode"] is None


def test_me_shape_on_a_frozen_clock(client, headers):  # TC-004
    body = me(client, headers).json()
    assert body["today"] == TODAY
    assert datetime.fromisoformat(body["nextDailyAt"]) == datetime(2026, 11, 24, 18, 15, tzinfo=timezone.utc)
    assert body["total"] == 51
    assert body["level"] == {"level": 1, "name": "New learner", "min": 0, "next": 200, "progress": 0}
    assert [b["id"] for b in body["badgeCatalog"]][:2] == ["first-word", "no-hints"] and len(body["badgeCatalog"]) == 8
    assert all({"id", "name", "desc"} == set(b) for b in body["badgeCatalog"])
    assert (body["lastMode"], body["introSeen"], body["hasSavedPractice"], body["resumeMode"]) == (None, False, False, "daily")


def test_stale_streak_is_zero_in_the_api(client, headers, player_id, engine):  # TC-005
    me(client, headers)
    with engine.begin() as conn:
        conn.execute(text("UPDATE players SET streak=5, best=5, last_win_day=:d WHERE id=:id"), {"d": TODAY - 2, "id": player_id})
    stats = me(client, headers).json()["stats"]
    assert (stats["streak"], stats["best"]) == (0, 5)


def test_responses_are_not_cacheable(client, headers):
    assert me(client, headers).headers["cache-control"] == "no-store"
