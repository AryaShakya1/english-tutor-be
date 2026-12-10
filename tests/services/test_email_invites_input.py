"""Email invites at service level: what is accepted as an address, and what a token looks like (TC-004, TC-008)."""
import re

import pytest

from app.db.models import TeamInvite, User
from app.services import team_service
from app.services.errors import GameError
from sqlalchemy import select
from tests.conftest import DEFAULT_NOW
from tests.services.conftest import make_player

NOW = DEFAULT_NOW


def test_an_address_is_trimmed_and_lower_cased():  # TC-004
    assert team_service._clean_email("  Sam@Example.COM ") == "sam@example.com"


@pytest.mark.parametrize("raw", ["", "   ", "sam@", "sam", "@example.com", "a b@c.com", "sam@example", "x" * 320 + "@example.com", 123, None, ["a@b.co"]])
def test_a_bad_address_is_refused_with_the_player_message(raw):  # TC-005 (unit half)
    with pytest.raises(GameError) as e:
        team_service._clean_email(raw)
    assert (e.value.code, e.value.message) == ("bad-request", "Enter a valid email address.")


def test_tokens_are_long_url_safe_and_never_repeat_and_only_their_hash_is_stored(session):  # TC-008
    user = session.get(User, make_player(session).user_id)
    session.commit()
    tokens: list[str] = []
    for t in range(3):  # the live cap is 10 per team and a user can be in 3 teams: 30 invites
        team = team_service.create_team(session, user, f"Token Team {t}", NOW)
        for i in range(10):
            invite, token, _ = team_service.create_email_invite(session, user, str(team.id), f"p{t}{i}@example.com", NOW)
            assert invite.token_hash == team_service.hash_code(token) and invite.token_hash != token
            tokens.append(token)
        session.commit()
    assert len(set(tokens)) == 30
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43}", token) for token in tokens)
    hashes = {h for h in session.scalars(select(TeamInvite.token_hash))}
    assert len(hashes) == 30 and not hashes & set(tokens)
