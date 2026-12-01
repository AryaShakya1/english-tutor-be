"""Real API responses have the shape of the shared fixtures (TC-071).

The same JSON files are copied to english-tutor/test/fixtures/, where the frontend's client and its fake
backend are checked against them. If the API changes shape, this test fails first; update the fixtures
here, then copy them to the frontend.
"""
import json
from pathlib import Path

from app.services.google_identity import GoogleClaims, get_id_token_verifier
from tests.api.conftest import DAILY_WORD, PASSWORD, guess, login, me, post, signup, start, wrong_words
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
    assert_same_shape(me(client, who.headers).json(), fixture("me.json"))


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
        signup(client, name="Asha").json(),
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
    signup(client)
    assert_same_shape(signup(make_client()).json(), fixture("error-email-taken.json"))
    settings_env(trusted_proxy_hops=1)
    for i in range(6):
        limited = login(client, password="wrong password", ip=f"10.0.0.{i}")
    assert limited.status_code == 429
    assert_same_shape(limited.json(), fixture("error-rate-limited.json"))
