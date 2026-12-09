"""Players and /api/me (TC-001, 003, 004, 005; TC-A40)."""
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models import AuthIdentity
from app.domain.words import TOTAL_WORDS
from tests.api.conftest import TODAY, me, other_headers, start
from tests.conftest import sign_in_new_user


def players_in_db(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM players")).scalar()


def test_a_new_account_has_zeroed_stats(client, headers, player_id, engine):  # TC-001
    res = me(client, headers)
    assert res.status_code == 200
    assert players_in_db(engine) == 1
    body = res.json()
    assert body["stats"] == {
        "streak": 0, "best": 0, "lastPlayedDay": None, "played": 0, "wins": 0, "learned": [], "xp": 0, "badges": [],
    }


def test_the_same_user_is_the_same_player_and_users_are_isolated(client, headers):  # TC-003
    start(client, headers)
    start(client, headers, "practice")
    mine = me(client, headers).json()
    assert mine["hasSavedPractice"] is True and mine["lastMode"] == "practice"
    stranger = me(client, other_headers()).json()
    assert stranger["hasSavedPractice"] is False and stranger["lastMode"] is None


def test_me_shape_on_a_frozen_clock(client, headers):  # TC-004
    body = me(client, headers).json()
    assert body["today"] == TODAY
    assert datetime.fromisoformat(body["nextDailyAt"]) == datetime(2026, 12, 2, 18, 15, tzinfo=timezone.utc)
    assert body["total"] == TOTAL_WORDS
    assert body["level"] == {"level": 1, "name": "New learner", "min": 0, "next": 200, "progress": 0}
    assert [b["id"] for b in body["badgeCatalog"]][:2] == ["first-word", "no-hints"] and len(body["badgeCatalog"]) == 8
    assert all({"id", "name", "desc"} == set(b) for b in body["badgeCatalog"])
    assert (body["lastMode"], body["introSeen"], body["hasSavedPractice"], body["resumeMode"]) == (None, False, False, "daily")


def test_stale_streak_is_zero_in_the_api(client, headers, player_id, engine):  # TC-005
    me(client, headers)
    with engine.begin() as conn:
        conn.execute(text("UPDATE players SET streak=5, best=5, last_played_day=:d WHERE id=:id"), {"d": TODAY - 2, "id": player_id})
    stats = me(client, headers).json()["stats"]
    assert (stats["streak"], stats["best"]) == (0, 5)


def test_responses_are_not_cacheable(client, headers):
    assert me(client, headers).headers["cache-control"] == "no-store"


def test_me_names_the_user_and_how_they_sign_in(client, engine):  # TC-A40
    by_password = sign_in_new_user("asha@example.com", name="Asha")
    by_google = sign_in_new_user("gita@example.com", name="Gita Rai", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")
    with Session(engine) as s:
        s.add_all(
            [
                AuthIdentity(user_id=by_password.user_id, provider="password", provider_user_id=str(by_password.user_id)),
                AuthIdentity(user_id=by_google.user_id, provider="google", provider_user_id="g-1"),
            ]
        )
        s.commit()
    body = me(client, by_password.headers).json()
    assert body["user"] == {"id": str(by_password.user_id), "email": "asha@example.com", "name": "Asha", "provider": "password", "picture": None, "role": "user"}
    assert me(client, by_google.headers).json()["user"]["provider"] == "google"
    # everything /api/me returned before is still there
    assert {
        "today", "nextDailyAt", "total", "stats", "level", "badgeCatalog", "lastMode", "introSeen", "hasSavedPractice", "resumeMode",
    } <= set(body)


def test_me_returns_the_picture_for_a_google_user_and_null_for_a_password_user(client, engine):  # TC-S11
    by_password = sign_in_new_user("asha@example.com", name="Asha")
    by_google = sign_in_new_user("gita@example.com", name="Gita Rai", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")
    assert me(client, by_google.headers).json()["user"]["picture"] == "https://lh3.googleusercontent.com/a/ACg8ocK=s96-c"
    assert me(client, by_password.headers).json()["user"]["picture"] is None
    assert set(me(client, by_google.headers).json()["user"]) == {"id", "email", "name", "provider", "picture", "role"}
