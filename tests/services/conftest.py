import uuid

import pytest
from sqlalchemy.orm import Session

from app.db.models import Player, User

from app.domain.clock import npt_day_number
from app.domain.rules import daily_index
from app.domain.words import WORDS
from app.services.player_service import create_player_for_user
from tests.conftest import DEFAULT_NOW

TODAY = npt_day_number(DEFAULT_NOW)
DAILY_WORD = WORDS[daily_index(TODAY, len(WORDS))].word


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


def make_player(session: Session) -> Player:
    """A new user with their player, flushed (not committed)."""
    user = User(email=f"{uuid.uuid4().hex}@example.com")
    session.add(user)
    session.flush()
    return create_player_for_user(session, user)


@pytest.fixture
def player(session):
    p = make_player(session)
    session.commit()
    return p


def wrong_words(answer: str, n: int, *, skip: tuple[str, ...] = ()) -> list[str]:
    """n valid list words that are not the answer (so each costs a try without ending the game)."""
    out = [w.word for w in WORDS if w.word != answer and w.word not in skip]
    return out[:n]
