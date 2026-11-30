"""The error envelope and the generic 500 (TC-047, TC-048)."""
import logging
import uuid

from app.db.session import get_session
from tests.api.conftest import DAILY_WORD, guess, hint, other_headers, start


def test_error_envelope_and_codes(client, headers, daily):  # TC-047
    cases = [
        (guess(client, headers, daily["gameId"], "abc"), 400, "bad-request"),
        (guess(client, headers, daily["gameId"], "zzzzz"), 422, "not-a-word"),
        (guess(client, headers, str(uuid.uuid4()), DAILY_WORD), 404, "unknown-puzzle"),
        (guess(client, headers, "not-a-uuid", DAILY_WORD), 404, "unknown-puzzle"),
        (start(client, headers, "weekly"), 400, "bad-request"),
    ]
    for res, status, code in cases:
        assert res.status_code == status, res.text
        body = res.json()
        assert set(body) == {"error", "message"} and body["error"] == code and body["message"]


def test_another_players_game_is_404_and_leaks_nothing(client, headers, daily):  # TC-047
    for res in (
        guess(client, other_headers(), daily["gameId"], DAILY_WORD),
        hint(client, other_headers(), daily["gameId"]),
    ):
        assert res.status_code == 404 and res.json()["error"] == "unknown-puzzle"
        assert DAILY_WORD not in res.text


def test_unexpected_errors_are_a_generic_500_that_is_logged(client, headers, caplog):  # TC-048
    def broken():
        raise RuntimeError("boom: password=hunter2 SELECT * FROM games")
        yield  # pragma: no cover

    client.app.dependency_overrides[get_session] = broken
    with caplog.at_level(logging.ERROR, logger="english_tutor"):
        res = client.get("/api/me", headers=headers)
    client.app.dependency_overrides.clear()
    assert res.status_code == 500
    assert res.json() == {"error": "server-error", "message": "Something went wrong."}
    assert "hunter2" not in res.text and "SELECT" not in res.text
    assert any("boom" in (r.exc_text or "") for r in caplog.records)
