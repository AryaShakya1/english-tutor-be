"""Learned-only dictionary entries (TC-039, TC-040 at service level)."""
import pytest

from app.db.models import LearnedWord
from app.domain.words import WORDS
from app.services.errors import GameError
from app.services.game_service import start_game, submit_guess
from app.services.words_service import learned_entry
from tests.services.conftest import DAILY_WORD, TODAY


def test_a_learned_word_returns_its_full_entry(session, player):
    view = start_game(session, player, "daily", TODAY)
    submit_guess(session, player, view.game_id, DAILY_WORD, TODAY)
    entry = learned_entry(session, player, DAILY_WORD)
    assert entry == next(w for w in WORDS if w.word == DAILY_WORD)
    assert entry.syllables and entry.ipa and entry.example and entry.synonyms


def test_unlearned_unknown_and_differently_cased_words_are_unknown(session, player):
    other = next(w.word for w in WORDS if w.word != DAILY_WORD)
    for word in (other, "zzzzz", DAILY_WORD.upper(), ""):
        with pytest.raises(GameError) as e:
            learned_entry(session, player, word)
        assert e.value.code == "unknown-puzzle"


def test_another_players_learned_words_do_not_count(session, player):
    session.add(LearnedWord(player_id=player.id, word=DAILY_WORD))
    session.flush()
    import uuid

    from app.services.player_service import get_or_create_player

    stranger = get_or_create_player(session, uuid.uuid4())
    with pytest.raises(GameError):
        learned_entry(session, stranger, DAILY_WORD)
    assert learned_entry(session, player, DAILY_WORD).word == DAILY_WORD
