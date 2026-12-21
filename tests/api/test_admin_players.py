"""The activity log behind the admin timeline: events are written for accepted guesses and hints (TC-001 to TC-005)."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.api.conftest import DAILY_WORD, guess, hint, start, wrong_words


def events(engine, game_id):
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT kind, value FROM game_events WHERE game_id = :g ORDER BY created_at, id"), {"g": uuid.UUID(game_id)}
        ).all()
    return [tuple(r) for r in rows]


def count(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM game_events")).scalar()


def test_a_guess_writes_one_event_and_the_response_is_unchanged(client, headers, engine):  # TC-003
    gid = start(client, headers).json()["gameId"]
    word = wrong_words(DAILY_WORD, 1)[0]
    body = guess(client, headers, gid, word).json()
    assert events(engine, gid) == [("guess", word)]
    assert set(body) >= {"rows", "done", "won"}  # the shape the contract fixtures pin
    assert "events" not in str(body).lower()


def test_a_hint_writes_an_event_after_the_guess_that_came_first(client, headers, engine):  # TC-004
    gid = start(client, headers).json()["gameId"]
    word = wrong_words(DAILY_WORD, 1)[0]
    guess(client, headers, gid, word)
    assert hint(client, headers, gid).status_code == 200
    got = events(engine, gid)
    assert [k for k, _ in got] == ["guess", "hint"] and got[1][1].isdigit()


def test_requests_that_change_nothing_write_no_events(client, headers, engine):  # TC-005
    gid = start(client, headers).json()["gameId"]
    assert guess(client, headers, gid, "zzzzz").status_code == 422  # not a word
    assert guess(client, headers, gid, "ab").status_code == 400  # wrong length
    assert count(engine) == 0
    for word in wrong_words(DAILY_WORD, 6):
        guess(client, headers, gid, word)
    assert count(engine) == 6  # the sixth guess ends the game
    before = count(engine)
    guess(client, headers, gid, wrong_words(DAILY_WORD, 7)[6])  # the game is over
    hint(client, headers, gid)  # nothing left to reveal on a finished game
    assert count(engine) == before


def test_events_go_with_their_game_and_kinds_are_checked(client, headers, engine):  # TC-002
    gid = start(client, headers).json()["gameId"]
    guess(client, headers, gid, wrong_words(DAILY_WORD, 1)[0])
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(text("INSERT INTO game_events (game_id, kind, value) VALUES (:g, 'wave', 'x')"), {"g": uuid.UUID(gid)})
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM games WHERE id = :g"), {"g": uuid.UUID(gid)})
    assert count(engine) == 0


# ---------------------------------------------------------------- the admin routes (TC-006 to TC-013, TC-023 to TC-025)
from datetime import timedelta  # noqa: E402

from tests.api.test_admin import ADMIN_EMAIL, google_client  # noqa: E402
from tests.api.test_boards import play, team_of  # noqa: E402
from tests.conftest import sign_in_new_user  # noqa: E402


@pytest.fixture
def admin(make_client, settings_env):
    settings_env(super_admin_emails=ADMIN_EMAIL)
    return google_client(make_client)


def listed(admin, query=""):
    res = admin.get(f"/api/admin/players{query}")
    assert res.status_code == 200, res.text
    return res.json()


def test_the_list_has_every_user_solo_ones_included(client, admin):  # TC-006
    owner = sign_in_new_user(name="Owner", email="owner@example.com")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    solo = sign_in_new_user(name="Pema", email="pema@example.com")
    play(client, solo, wrong=1)
    rows = {r["email"]: r for r in listed(admin)["players"]}
    assert {"owner@example.com", "pema@example.com", ADMIN_EMAIL} <= set(rows)
    assert rows["pema@example.com"]["teams"] == [] and rows["pema@example.com"]["gamesPlayed"] == 1
    assert rows["owner@example.com"]["teams"] == ["Study Group"]
    assert rows["pema@example.com"]["lastPlayedAt"] and rows["owner@example.com"]["lastPlayedAt"] is None
    assert set(rows["pema@example.com"]) == {"userId", "email", "name", "teams", "gamesPlayed", "lastPlayedAt", "lastLoginAt", "invitedBy", "streak", "points", "todayWord", "todayCrossword"}


def test_solo_filter_and_search(client, admin):  # TC-007
    owner = sign_in_new_user(name="Owner", email="owner@example.com")
    team_of(client, owner, "Asha")
    sign_in_new_user(name="Pema Sherpa", email="pema@example.com")
    sign_in_new_user(name="Bo", email="bo_100%@example.com")
    solos = {r["email"] for r in listed(admin, "?solo=true")["players"]}
    assert "pema@example.com" in solos and "owner@example.com" not in solos
    assert [r["email"] for r in listed(admin, "?q=SHERPA")["players"]] == ["pema@example.com"]  # name, any case
    assert [r["email"] for r in listed(admin, "?q=pema@")["players"]] == ["pema@example.com"]  # email
    assert [r["email"] for r in listed(admin, "?q=%25")["players"]] == ["bo_100%@example.com"]  # a percent sign is text
    assert listed(admin, "?q=nobody-here")["players"] == []
    assert [r["email"] for r in listed(admin, "?q=pema&solo=true")["players"]] == ["pema@example.com"]


def test_paging_has_no_gaps_or_duplicates_and_puts_the_unplayed_last(client, admin):  # TC-008
    played = [sign_in_new_user(email=f"p{i:02d}@example.com") for i in range(3)]
    for person in played:
        play(client, person)
    for i in range(52):
        sign_in_new_user(email=f"idle{i:02d}@example.com")
    first = listed(admin)
    assert len(first["players"]) == 50 and first["nextCursor"]
    seen = [r["userId"] for r in first["players"]]
    cursor, pages = first["nextCursor"], 1
    while cursor:
        page = listed(admin, f"?cursor={cursor}")
        seen += [r["userId"] for r in page["players"]]
        cursor, pages = page["nextCursor"], pages + 1
    assert pages == 2 and len(seen) == len(set(seen)) == 52 + 3 + 1  # idle, played, and the admin
    emails = [r["email"] for r in first["players"]]
    assert {f"p{i:02d}@example.com" for i in range(3)} == set(emails[:3])  # played first
    assert admin.get("/api/admin/players?cursor=garbage").status_code == 400


def test_paging_inside_the_played_group_and_across_equal_times(client, admin, engine):  # TC-008
    people = [sign_in_new_user(email=f"q{i:02d}@example.com") for i in range(55)]
    for person in people:
        play(client, person)
    stamps = {}
    with engine.begin() as conn:  # five groups of eleven who all share one last-played time, so the cursor falls inside a tie
        for i, person in enumerate(people):
            stamp = f"2026-12-0{1 + i // 11}T06:00:00+00:00"
            conn.execute(text("UPDATE games SET created_at = :t WHERE player_id = :p"), {"t": stamp, "p": person.player_id})
            stamps[str(person.user_id)] = stamp
    from urllib.parse import quote

    seen, cursor, pages = [], None, 0
    while True:
        page = listed(admin, f"?cursor={quote(cursor)}" if cursor else "")
        seen += [r["userId"] for r in page["players"]]
        pages += 1
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert pages == 2 and len(seen) == len(set(seen)) == 56  # 55 played people and the admin
    played = [u for u in seen if u in stamps]
    assert len(played) == 55 and seen[:55] == played  # everyone who played comes before the one who did not
    times = [stamps[u] for u in played]
    assert times == sorted(times, reverse=True)  # newest first across the page boundary
    ties = [u for u in played if stamps[u] == times[0]]
    assert ties == sorted(ties)  # equal times fall back to the user id


def test_a_timeline_with_the_seconds_between_steps(client, admin, clock, engine):  # TC-010
    solo = sign_in_new_user(email="pema@example.com")
    gid = start(client, solo.headers).json()["gameId"]
    with engine.begin() as conn:  # a game's start time is the database clock; pin it to the frozen request clock
        conn.execute(text("UPDATE games SET created_at = :t WHERE id = :g"), {"t": clock.at, "g": uuid.UUID(gid)})
    first, second = wrong_words(DAILY_WORD, 2)
    clock.set(clock.at + timedelta(seconds=30))
    guess(client, solo.headers, gid, first)
    clock.set(clock.at + timedelta(seconds=20))
    guess(client, solo.headers, gid, second)
    clock.set(clock.at + timedelta(seconds=10))
    assert hint(client, solo.headers, gid).status_code == 200
    clock.set(clock.at + timedelta(seconds=30))
    guess(client, solo.headers, gid, DAILY_WORD)
    body = admin.get(f"/api/admin/players/{solo.user_id}/games").json()
    assert body["email"] == "pema@example.com"
    game = body["games"][0]
    assert game["timed"] is True and game["totalSeconds"] == 90 and game["status"] == "won" and game["word"] == DAILY_WORD
    assert [(s["kind"], s["secondsSincePrevious"]) for s in game["steps"]] == [("guess", 30), ("guess", 20), ("hint", 10), ("guess", 30)]
    assert game["steps"][0]["value"] == first and set(game["steps"][0]["marks"]) <= {"hit", "near", "miss"}
    assert game["steps"][2]["marks"] is None and game["steps"][3]["marks"] == ["hit"] * 5


def test_practice_games_and_every_status_are_listed_newest_first(client, admin, clock):  # TC-011
    solo = sign_in_new_user()
    play(client, solo, wrong=6, win=False)  # a lost daily game
    clock.set(clock.at + timedelta(minutes=5))
    practice = start(client, solo.headers, "practice").json()["gameId"]
    guess(client, solo.headers, practice, wrong_words("merit", 1)[0])
    games = admin.get(f"/api/admin/players/{solo.user_id}/games").json()["games"]
    assert [(g["mode"], g["status"]) for g in games] == [("practice", "in_progress"), ("daily", "lost")]
    assert games[0]["totalSeconds"] is None and games[0]["finishedAt"] is None
    assert len(games[1]["steps"]) == 6


def test_an_unknown_person_is_a_404_without_an_email(client, admin):  # TC-012
    for ident in (str(uuid.uuid4()), "not-a-uuid"):
        res = admin.get(f"/api/admin/players/{ident}/games")
        assert res.status_code == 404 and "@" not in res.text


def test_a_game_from_before_the_log_has_guesses_and_no_times(client, admin, engine):  # TC-013
    solo = sign_in_new_user()
    gid = play(client, solo, wrong=2)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM game_events WHERE game_id = :g"), {"g": uuid.UUID(gid)})
    game = admin.get(f"/api/admin/players/{solo.user_id}/games").json()["games"][0]
    assert game["timed"] is False and game["totalSeconds"] is None and game["steps"] == []
    assert len(game["guesses"]) == 3 and game["status"] == "won"


@pytest.mark.parametrize("path", ("/api/admin/players", f"/api/admin/players/{uuid.uuid4()}/games"))
def test_only_a_super_admin_may_read_players(client, headers, path):  # TC-023
    assert client.get(path, headers=headers).status_code == 403
    assert client.get(path).status_code == 401


def test_a_foreign_origin_is_refused_and_the_real_one_is_not(client, admin):  # TC-024
    assert admin.get("/api/admin/players", headers={"Origin": "https://evil.example"}).status_code == 403
    assert admin.get("/api/admin/players", headers={"Origin": "http://testserver"}).status_code == 200
    assert admin.get("/api/admin/players").status_code == 200


def test_a_game_with_only_some_of_its_events_is_shown_untimed(client, admin, engine):  # TC-013
    solo = sign_in_new_user()
    gid = play(client, solo, wrong=2)
    with engine.begin() as conn:  # as if the game began before the log existed
        conn.execute(text("DELETE FROM game_events WHERE id = (SELECT min(id) FROM game_events WHERE game_id = :g)"), {"g": uuid.UUID(gid)})
    game = admin.get(f"/api/admin/players/{solo.user_id}/games").json()["games"][0]
    assert game["timed"] is False and game["steps"] == [] and game["totalSeconds"] is None


def test_a_person_without_a_player_row_opens_to_no_games(client, admin, engine):  # TC-021
    with engine.begin() as conn:
        uid = uuid.uuid4()
        conn.execute(text("INSERT INTO users (id, email) VALUES (:i, 'bare@example.com')"), {"i": uid})
    res = admin.get(f"/api/admin/players/{uid}/games")
    assert res.status_code == 200 and res.json()["games"] == []


def test_nothing_of_this_reaches_teammates(client, admin):  # TC-025
    owner = sign_in_new_user(name="Owner", email="owner@example.com")
    team_id, (ann,) = team_of(client, owner, "Ann")
    gid = play(client, ann, wrong=1)
    play(client, owner)
    board = client.get(f"/api/teams/{team_id}/leaderboard?range=daily", headers=owner.headers)
    assert board.status_code == 200
    text_out = board.text
    assert "@" not in text_out and "events" not in text_out.lower() and "secondsSincePrevious" not in text_out
    view = client.get(f"/api/games/{gid}", headers=ann.headers)
    assert "secondsSincePrevious" not in view.text
