"""Real API responses have the shape of the shared fixtures (TC-071).

The same JSON files are copied to english-tutor/test/fixtures/, where the frontend's client and its fake
backend are checked against them. If the API changes shape, this test fails first; update the fixtures
here, then copy them to the frontend.
"""
import json
from datetime import UTC, datetime
from pathlib import Path

from app.services.google_identity import GoogleClaims, get_id_token_verifier
from app.services.mailer import NullMailer, get_mailer
from app.domain.words import WORDS, cluster_for_day
from app.domain import hunt, where
from tests.api.conftest import DAILY_WORD, PASSWORD, TODAY, guess, login, me, post, register, signup, start, verify, wrong_words
from tests.conftest import sign_in_new_user

FIXTURES = Path(__file__).parent


def fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


def assert_same_shape(actual, expected, path="$"):
    """Same keys and value types, recursively. Lists match if every item has the shape of some expected item."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{path}: expected an object, got {actual!r}"
        assert set(actual) == set(expected), f"{path}: keys {sorted(actual)} != {sorted(expected)}"
        for key in expected:
            assert_same_shape(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list), f"{path}: expected a list, got {actual!r}"
        for i, item in enumerate(actual):
            errors = []
            for candidate in expected:
                try:
                    assert_same_shape(item, candidate, f"{path}[{i}]")
                    break
                except AssertionError as e:
                    errors.append(str(e))
            else:
                raise AssertionError("; ".join(errors))
    else:
        assert type(actual) is type(expected), f"{path}: {actual!r} is not a {type(expected).__name__}"


def test_the_shape_check_catches_drift():
    assert_same_shape({"a": 1, "b": [None, "x"]}, {"a": 2, "b": ["y", None]})
    for bad in ({"a": 1}, {"a": "1", "b": []}, {"a": 1, "b": [3]}):
        try:
            assert_same_shape(bad, {"a": 2, "b": ["y", None]})
        except AssertionError:
            continue
        raise AssertionError(f"{bad} should not match")


def test_game_view_in_progress(client, headers):
    gid = start(client, headers).json()["gameId"]
    # A miss, so the response has a row; three misses also shows the free first letter in `hint`.
    for word in wrong_words(DAILY_WORD, 3):
        body = guess(client, headers, gid, word).json()
    assert_same_shape(body | {"result": None}, fixture("game-view-in-progress.json") | {"result": None})
    assert "result" in body and body["result"] is None


def test_finished_game_and_result(client, headers):
    gid = start(client, headers).json()["gameId"]
    body = guess(client, headers, gid, DAILY_WORD).json()
    assert_same_shape(body, fixture("game-view-finished.json"))
    assert_same_shape(body["result"], fixture("finish-result.json"))


def test_me(client):  # TC-A41
    who = sign_in_new_user("asha@example.com", name="Asha", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")
    # me.json is a player who has won a game (a win day, a learned word, a badge), so play one first.
    gid = start(client, who.headers).json()["gameId"]
    assert guess(client, who.headers, gid, DAILY_WORD).json()["won"] is True
    client.post("/api/teams", json={"name": "Study Group"}, headers=who.headers)  # so the team fields have values
    assert_same_shape(me(client, who.headers).json(), fixture("me.json"))


def test_learned_list(client, headers):  # TC-C38
    # a related word learned after the daily word, so the list holds both forms of the relation block
    gid = start(client, headers).json()["gameId"]
    assert guess(client, headers, gid, DAILY_WORD).json()["won"] is True
    practice = start(client, headers, "practice").json()
    related = cluster_for_day(TODAY).related[0].entry.word
    assert guess(client, headers, practice["gameId"], related).json()["won"] is True
    body = client.get("/api/learned?range=week", headers=headers).json()
    assert body["count"] == 2
    assert_same_shape(body, fixture("learned.json"))


def test_the_new_error_bodies_are_409(client, headers, clock):  # TC-C38
    for mode in ["daily", "practice", "practice", "practice", "practice"]:
        game = start(client, headers, mode).json()
        answer = next(w.word for w in WORDS if w.meaning == game["clue"]["meaning"])
        guess(client, headers, game["gameId"], answer)
    limit = start(client, headers, "practice")
    assert limit.status_code == 409
    assert_same_shape(limit.json(), fixture("error-daily-limit.json"))
    assert limit.json()["error"] == fixture("error-daily-limit.json")["error"]
    clock.set(datetime(2026, 11, 1, 6, 0, tzinfo=UTC))  # before the first cluster
    nothing = start(client, headers, "daily")
    assert nothing.status_code == 409
    assert_same_shape(nothing.json(), fixture("error-not-scheduled.json"))
    assert nothing.json()["error"] == fixture("error-not-scheduled.json")["error"]


def test_no_new_words_body(client, signed_in, engine):  # TC-C38
    # a player who already learned every related word (progress from before this change): practice has nothing left
    from sqlalchemy import text

    with engine.begin() as conn:
        for r in cluster_for_day(TODAY).related:
            conn.execute(text("INSERT INTO learned_words (player_id, word) VALUES (:p, :w)"), {"p": signed_in.player_id, "w": r.entry.word})
    res = start(client, signed_in.headers, "practice")
    assert res.status_code == 409
    assert_same_shape(res.json(), fixture("error-no-new-words.json"))
    assert res.json()["error"] == "no-new-words"


def test_error_bodies(client, headers):
    gid = start(client, headers).json()["gameId"]
    assert_same_shape(guess(client, headers, gid, "zzzzz").json(), fixture("error-not-a-word.json"))
    unknown = client.post("/api/games/00000000-0000-0000-0000-000000000000/guesses", json={"guess": "merit"}, headers=headers)
    assert unknown.status_code == 404
    assert_same_shape(unknown.json(), fixture("error-unknown-puzzle.json"))


# ---------------------------------------------------------------- accounts (TC-A76)


def test_every_sign_in_answers_with_the_user(client, make_client):
    class Verifier:
        def verify(self, credential):
            return GoogleClaims(sub="g-1", email="gita@example.com", name="Gita", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")

    google_device = make_client()
    google_device.app.dependency_overrides[get_id_token_verifier] = lambda: Verifier()
    bodies = [
        register(client, name="Asha").json(),
        login(make_client()).json(),
        post(google_device, "/api/auth/google", {"credential": "x"}).json(),
    ]
    expected = fixture("auth-user.json")
    for body in bodies[:2]:  # signup and login: password users have no picture, so it is null (the fixture shows Google's)
        assert body["user"]["picture"] is None
        assert_same_shape({"user": {**body["user"], "picture": expected["user"]["picture"]}}, expected)
    assert_same_shape(bodies[2], expected)  # Google: the picture is a string, exactly like the fixture
    assert bodies[2]["user"]["provider"] == "google" and isinstance(bodies[2]["user"]["picture"], str)


def test_account_error_bodies(client, make_client, settings_env):
    assert_same_shape(client.get("/api/me").json(), fixture("error-unauthorized.json"))
    assert_same_shape(
        login(client, headers={"Origin": "https://evil.example"}).json(), fixture("error-forbidden.json")
    )
    register(client)
    assert_same_shape(signup(make_client()).json(), fixture("error-email-taken.json"))
    settings_env(trusted_proxy_hops=1)
    for i in range(6):
        limited = login(client, password="wrong password", ip=f"10.0.0.{i}")
    assert limited.status_code == 429
    assert_same_shape(limited.json(), fixture("error-rate-limited.json"))


def test_email_verification_bodies(client, make_client):  # TC-037
    pending = signup(client, name="Asha")
    assert pending.status_code == 200
    assert_same_shape(pending.json(), fixture("verification-pending.json"))
    device = make_client()
    not_verified = login(device)  # sends a newer link, which replaces the one from sign-up
    assert not_verified.status_code == 403
    assert_same_shape(not_verified.json(), fixture("error-email-not-verified.json"))
    invalid = verify(client, "x" * 43)
    assert invalid.status_code == 400
    assert_same_shape(invalid.json(), fixture("error-verification-invalid.json"))
    ok = verify(client, device.mailer.token())  # the link answers with the signed-in user, like login
    assert_same_shape({"user": {**ok.json()["user"], "picture": fixture("auth-user.json")["user"]["picture"]}}, fixture("auth-user.json"))


# ---------------------------------------------------------------- teams and the admin dashboard


def test_team_invite_and_board_shapes(client):
    from tests.api.test_boards import board, play, team_of

    owner = sign_in_new_user(name="Owner", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, owner)  # the viewer has finished, so the grids of others are sent
    play(client, ann, wrong=1)
    start(client, bob.headers)  # started, not finished: "playing"
    from tests.api.test_boards import crossword_run

    crossword_run(owner, status="solved", hints=1)
    crossword_run(ann, status="solved", hints=1)
    crossword_run(bob, status="in_progress")
    made = client.post(f"/api/teams/{team_id}/invites", headers=owner.headers)
    assert_same_shape(made.json(), fixture("invite.json"))
    joined = client.post("/api/teams/join", json={"code": made.json()["code"]}, headers=sign_in_new_user().headers)
    assert_same_shape(joined.json(), fixture("team.json"))
    streaks = client.get(f"/api/teams/{team_id}/streaks", headers=owner.headers)
    assert_same_shape(streaks.json(), fixture("streaks.json"))
    checkin = client.get(f"/api/me/checkin?teamId={team_id}", headers=owner.headers)
    assert_same_shape(checkin.json(), fixture("checkin.json"))
    solo = client.get("/api/me/checkin", headers=owner.headers).json()
    assert solo["teamStreak"] is None  # the fixture shows the team shape; solo differs only by this null
    assert_same_shape(board(client, owner, team_id), fixture("leaderboard-daily.json"))
    assert_same_shape(board(client, owner, team_id, "weekly"), fixture("leaderboard-weekly.json"))


def test_standings_shapes(client):
    from tests.api.test_boards import board, play, team_of
    from tests.api.test_team_activity import activity
    from tests.api.test_rankings import players_board, teams_board

    owner = sign_in_new_user(name="Owner", picture="https://lh3.googleusercontent.com/a/ACg8ocK=s96-c")
    team_id, (ann,) = team_of(client, owner, "Ann")
    play(client, owner)
    play(client, ann, wrong=1)
    from tests.api.test_crossword import BLANK, open_cells, put, with_letter

    assert put(client, ann.headers, with_letter(BLANK, open_cells()[0], "A")).status_code == 200  # a "started" line
    feed = activity(client, owner, team_id)
    assert any(e["kind"] == "started" for e in feed["events"])
    assert_same_shape(feed, fixture("activity.json"))
    assert_same_shape(teams_board(client, owner, "week"), fixture("leaderboard-teams.json"))
    assert_same_shape(players_board(client, owner, "week"), fixture("leaderboard-players.json"))
    assert_same_shape(board(client, owner, team_id, "month"), fixture("leaderboard-month.json"))


def test_team_error_bodies(client, headers):
    from tests.api.test_teams import make_team

    for n in range(3):
        make_team(client, headers, f"Team number {n}")
    limit = client.post("/api/teams", json={"name": "One too many"}, headers=headers)
    assert (limit.status_code, limit.json()["error"]) == (409, "team-limit")
    assert_same_shape(limit.json(), fixture("error-team-limit.json"))
    owner = sign_in_new_user().headers
    team_id = make_team(client, owner, "Elsewhere")
    code = client.post(f"/api/teams/{team_id}/invites", headers=owner).json()["code"]
    from datetime import timedelta
    client.app.state.now = lambda: datetime(2026, 12, 2, 6, 0, tzinfo=UTC) + timedelta(minutes=11)  # past the 10 minute code lifetime
    expired = client.post("/api/teams/join", json={"code": code}, headers=sign_in_new_user().headers)
    assert expired.json()["error"] == "invite-expired"
    assert_same_shape(expired.json(), fixture("error-invite-expired.json"))


def test_admin_shapes(client, make_client, settings_env):
    from tests.api.test_boards import play, team_of

    settings_env(super_admin_emails="boss@example.com")
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    play(client, ann, wrong=1)
    from tests.api.test_admin import google_client

    admin = google_client(make_client, email="boss@example.com")
    assert_same_shape(admin.get("/api/admin/overview").json(), fixture("admin-overview.json"))
    assert_same_shape(admin.get("/api/admin/teams").json(), fixture("admin-teams.json"))
    from sqlalchemy import text as sql
    from app.db.session import get_engine

    with get_engine().begin() as conn:
        conn.execute(sql(
            "INSERT INTO crossword_runs (id, player_id, day, letters, hints_used, status, solved_at, created_at) "
            "SELECT gen_random_uuid(), id, :d, :l, 1, 'solved', now(), now() - interval '4 minutes' FROM players WHERE user_id = :u"
        ), {"d": TODAY, "l": "#" * 25, "u": ann.user_id})
    assert_same_shape(admin.get("/api/admin/activity").json(), fixture("admin-activity.json"))
    assert_same_shape(admin.get("/api/admin/invites").json(), fixture("admin-invites.json"))
    assert_same_shape(admin.get(f"/api/admin/teams/{team_id}").json(), fixture("admin-team.json"))
    assert_same_shape(admin.get(f"/api/admin/teams/{team_id}/members/{ann.user_id}/history").json(), fixture("admin-history.json"))


def test_admin_player_shapes(client, make_client, settings_env):
    from tests.api.test_admin import google_client
    from tests.api.test_boards import play, team_of

    settings_env(super_admin_emails="boss@example.com")
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    gid = play(client, ann, wrong=1)
    solo = sign_in_new_user(name="Pema")
    admin = google_client(make_client, email="boss@example.com")
    got = admin.get("/api/admin/players").json()
    expected = fixture("admin-players.json")
    assert_same_shape(got["players"], expected["players"])
    assert got["nextCursor"] is None  # one page here; the fixture's cursor shows the string shape
    assert isinstance(expected["nextCursor"], str)
    games = fixture("admin-player-games.json")
    assert_same_shape(admin.get(f"/api/admin/players/{ann.user_id}/games").json(), {**games, "games": games["games"][:1]})
    start(client, solo.headers, "practice")  # an unfinished game with no events: the other shape
    from sqlalchemy import text as sql
    from app.db.session import get_engine

    with get_engine().begin() as conn:
        conn.execute(sql("DELETE FROM game_events WHERE game_id = :g"), {"g": gid})
    old = admin.get(f"/api/admin/players/{ann.user_id}/games").json()["games"][0]
    assert_same_shape(old, {**games["games"][1], "finishedAt": "2026-12-02T06:00:00Z", "day": 20597, "mode": "daily", "status": "won", "won": True})


# ---------------------------------------------------------------- emailed invites


def test_email_invite_shapes(client, engine):
    from tests.api.test_email_invites import RecordingMailer, accept, pending, preview, send
    from tests.api.test_teams import make_team

    mailer = RecordingMailer()
    client.app.dependency_overrides[get_mailer] = lambda: mailer
    owner = sign_in_new_user(name="Asha").headers
    team_id = make_team(client, owner, "Word Wizards")
    created = send(client, owner, team_id)
    assert_same_shape(created.json(), fixture("email-invite-created.json"))
    assert_same_shape(pending(client, owner, team_id).json(), fixture("email-invites-list.json"))
    sam = sign_in_new_user(email="sam@example.com").headers
    assert_same_shape(preview(client, sam, mailer.token()).json(), fixture("invite-preview.json"))
    assert accept(client, sam, mailer.token()).status_code == 200


def test_email_invite_error_bodies(client, headers):
    from tests.api.test_email_invites import RecordingMailer, preview, send
    from tests.api.test_teams import make_team

    mailer = RecordingMailer()
    client.app.dependency_overrides[get_mailer] = lambda: mailer
    team_id = make_team(client, headers, "Word Wizards")
    send(client, headers, team_id)
    wrong = preview(client, sign_in_new_user(email="eve@example.com").headers, mailer.token())
    assert (wrong.status_code, wrong.json()["error"]) == (403, "invite-wrong-account")
    assert_same_shape(wrong.json(), fixture("error-invite-wrong-account.json"))
    client.app.dependency_overrides[get_mailer] = lambda: NullMailer()
    off = send(client, headers, team_id)
    assert (off.status_code, off.json()["error"]) == (503, "email-unavailable")
    assert_same_shape(off.json(), fixture("error-email-unavailable.json"))


def test_expressions_response_has_the_fixture_shape(client, headers):
    assert_same_shape(client.get("/api/expressions/today", headers=headers).json(), fixture("expressions.json"))


def test_crossword_responses_have_the_fixture_shapes(client, headers):  # TC-003
    from app.domain import crossword as cw

    puzzle = cw.puzzle_for(TODAY)
    url = "/api/crossword/today"
    first = client.put(url, json={"puzzleId": puzzle.id, "letters": cw.blank(puzzle)}, headers=headers).json()
    assert_same_shape(first, fixture("crossword.json"))
    assert_same_shape(client.post(f"{url}/check", json={"puzzleId": puzzle.id}, headers=headers).json(), fixture("crossword-check.json"))
    assert_same_shape(client.post(f"{url}/hint", json={"puzzleId": puzzle.id, "mode": "letter", "cell": 0}, headers=headers).json(), fixture("crossword-hint.json"))
    client.put(url, json={"puzzleId": puzzle.id, "letters": puzzle.solution}, headers=headers)
    client.post(f"{url}/check", json={"puzzleId": puzzle.id}, headers=headers)
    solved = client.get(url, headers=headers).json()
    assert_same_shape(solved, fixture("crossword-solved.json"))
    assert solved["status"] == "solved" and solved["solution"] == puzzle.solution
    stale = client.put(url, json={"puzzleId": "not-today", "letters": cw.blank(puzzle)}, headers=headers)
    assert stale.status_code == 409
    assert_same_shape(stale.json(), fixture("error-puzzle-changed.json"))
    assert stale.json()["error"] == fixture("error-puzzle-changed.json")["error"]


def test_profile_saved_and_username_taken_bodies(client, headers):
    res = client.patch("/api/me/profile", json={"name": "Asha", "username": "asha_k"}, headers=headers)
    assert res.status_code == 200
    expected = fixture("profile-saved.json")
    assert_same_shape({"user": {**res.json()["user"], "picture": expected["user"]["picture"], "provider": expected["user"]["provider"]}}, expected)
    other = client.patch("/api/me/profile", json={"name": "B", "username": "asha_k"}, headers=sign_in_new_user().headers)
    assert other.status_code == 409 and set(other.json()) == {"error", "message"} and other.json()["error"] == "username-taken"


def test_world(client):
    who = sign_in_new_user()
    rnd = client.post("/api/world/round", json={"mode": "flags", "region": "World"}, headers=who.headers).json()
    body = {"id": rnd["id"], "step": 0, "answer": rnd["question"]["code"]}
    assert_same_shape(client.post("/api/world/round/answer", json=body, headers=who.headers).json(), fixture("world-answer.json"))
    assert_same_shape(client.get("/api/world", headers=who.headers).json(), fixture("world.json"))


def test_where(client):
    who = sign_in_new_user()
    view = client.get("/api/where/today", headers=who.headers).json()
    for guess in (where.countries_of(view["day"])[0], "FR" if where.countries_of(view["day"])[1] != "FR" else "JP"):
        body = {"day": view["day"], "at": view["at"], "shown": view["shown"], "guess": guess}
        view = client.post("/api/where/today/guess", json=body, headers=who.headers).json()
    assert_same_shape(view, fixture("where.json"))


def solve_hunt(client, who, *, stop="solved"):
    """Today's Clue Hunt, played as far as `stop`: a hint after one wrong place, or the treasure."""
    url, day = "/api/hunt/today", client.get("/api/hunt/today", headers=who.headers).json()["day"]
    clues = hunt.mystery_of(day)["clues"]

    def send(path, **body):
        return client.post(f"{url}/{path}", json={"day": day} | body, headers=who.headers).json()

    send("begin")
    for i, c in enumerate(clues):
        view = send("search", place=c["place"], had=0)
        if stop == "explore" and i == 1:
            send("search", place=clues[-1]["place"], had=0)
            return send("hint", had=0)
    return view


def test_hunt_trail(client):
    assert_same_shape(solve_hunt(client, sign_in_new_user(), stop="explore"), fixture("hunt-trail.json"))


def test_hunt_solved(client):
    assert_same_shape(solve_hunt(client, sign_in_new_user()), fixture("hunt.json"))
