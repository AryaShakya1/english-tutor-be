from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.db.models import LearnedWord, Player
from app.domain.words import WordEntry, entry_for
from app.services.errors import GameError


def learned_entry(session: Session, player: Player, word: str) -> WordEntry:
    """A word's dictionary entry, only for words this player has learned (so unplayed answers stay hidden)."""
    entry = entry_for(word)
    learned = entry is not None and session.scalar(
        select(exists().where(LearnedWord.player_id == player.id, LearnedWord.word == word))
    )
    if entry is None or not learned:
        raise GameError("unknown-puzzle", "Not a word in the list.")
    return entry
