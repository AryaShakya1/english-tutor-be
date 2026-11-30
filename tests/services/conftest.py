import uuid

import pytest
from sqlalchemy.orm import Session

from app.domain.clock import npt_day_number
from app.domain.rules import daily_index
from app.domain.words import WORDS
from app.services.player_service import get_or_create_player
from tests.conftest import DEFAULT_NOW

TODAY = npt_day_number(DEFAULT_NOW)
DAILY_WORD = WORDS[daily_index(TODAY, len(WORDS))].word


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


@pytest.fixture
def player(session):
    p = get_or_create_player(session, uuid.uuid4())
    session.commit()
    return p


def wrong_words(answer: str, n: int, *, skip: tuple[str, ...] = ()) -> list[str]:
    """n valid list words that are not the answer (so each costs a try without ending the game)."""
    out = [w.word for w in WORDS if w.word != answer and w.word not in skip]
    return out[:n]
