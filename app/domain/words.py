"""The word list and the guess dictionary, loaded once from app/data."""
import json
from dataclasses import dataclass
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class WordEntry:
    word: str
    syllables: str
    ipa: str
    pos: str
    meaning: str
    example: str
    synonyms: tuple[str, ...]


def _load_words() -> tuple[WordEntry, ...]:
    raw = json.loads((DATA / "words.json").read_text(encoding="utf-8"))
    return tuple(WordEntry(**{**w, "synonyms": tuple(w["synonyms"])}) for w in raw)


WORDS: tuple[WordEntry, ...] = _load_words()
TOTAL_WORDS = len(WORDS)

ALLOWED: frozenset[str] = frozenset(
    {w for w in (DATA / "dictionary.txt").read_text(encoding="utf-8").split() if w} | {w.word for w in WORDS}
)


def is_allowed_guess(guess: str) -> bool:
    return guess in ALLOWED


def entry_for(word: str) -> WordEntry | None:
    """A list word by exact spelling, for reopening learned words and for audio."""
    return next((w for w in WORDS if w.word == word), None)
