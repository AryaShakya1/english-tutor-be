"""Real API responses have the shape of the shared fixtures (TC-071).

The same JSON files are copied to english-tutor/test/fixtures/, where the frontend's client and its fake
backend are checked against them. If the API changes shape, this test fails first; update the fixtures
here, then copy them to the frontend.
"""
import json
from pathlib import Path

from tests.api.conftest import DAILY_WORD, guess, me, start, wrong_words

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


def test_me(client, headers):
    start(client, headers)
    assert_same_shape(me(client, headers).json(), fixture("me.json"))


def test_error_bodies(client, headers):
    gid = start(client, headers).json()["gameId"]
    assert_same_shape(guess(client, headers, gid, "zzzzz").json(), fixture("error-not-a-word.json"))
    unknown = client.post("/api/games/00000000-0000-0000-0000-000000000000/guesses", json={"guess": "merit"}, headers=headers)
    assert unknown.status_code == 404
    assert_same_shape(unknown.json(), fixture("error-unknown-puzzle.json"))
