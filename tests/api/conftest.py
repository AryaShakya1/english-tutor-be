import uuid

import pytest

from tests.services.conftest import DAILY_WORD, TODAY, wrong_words  # noqa: F401  (shared constants and helper)


def start(client, headers, mode="daily", **extra):
    return client.post("/api/games", json={"mode": mode, **extra}, headers=headers)


def guess(client, headers, game_id, word):
    return client.post(f"/api/games/{game_id}/guesses", json={"guess": word}, headers=headers)


def hint(client, headers, game_id):
    return client.post(f"/api/games/{game_id}/hints", headers=headers)


def me(client, headers):
    return client.get("/api/me", headers=headers)


def other_headers() -> dict[str, str]:
    return {"X-Player-Id": str(uuid.uuid4())}


@pytest.fixture
def daily(client, headers):
    """Today's daily game, started."""
    res = start(client, headers)
    assert res.status_code == 200
    return res.json()
