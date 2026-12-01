"""Small builders for cluster tests (shared by the domain tests and the generation-script tests)."""
from app.domain.words import Cluster, RelatedWord, WordEntry

RELATIONS = ("synonym", "antonym", "word family", "same topic", "used together")


def entry(word: str, **over) -> WordEntry:
    base = dict(
        word=word,
        syllables=f"{word[:2]}·{word[2:]}",
        ipa="/test/",
        pos="verb",
        meaning="what this word stands for",
        example=f"I use {word} in a sentence.",
        synonyms=("other",),
    )
    base.update(over)
    return WordEntry(**base)


def related(word: str, relation: str = "same topic", note: str = "A note.", **over) -> RelatedWord:
    return RelatedWord(entry=entry(word, **over), relation=relation, note=note)


def cluster(cid: str, daily: str, others: tuple[str, ...] = (), theme: str = "A theme", **over) -> Cluster:
    return Cluster(id=cid, theme=theme, daily=entry(daily), related=tuple(related(w) for w in others), **over)


def dictionary_of(*clusters: Cluster) -> set[str]:
    return {w for c in clusters for w in [c.daily.word, *(r.entry.word for r in c.related)]}


def entry_json(word: str) -> dict:
    e = entry(word)
    return {
        "word": e.word, "syllables": e.syllables, "ipa": e.ipa, "pos": e.pos,
        "meaning": e.meaning, "example": e.example, "synonyms": list(e.synonyms),
    }


def cluster_json(cid: str, daily: str, others: tuple[str, ...] = ()) -> dict:
    return {
        "id": cid, "theme": "A theme", "daily": entry_json(daily),
        "related": [{**entry_json(w), "relation": "same topic", "note": "A note."} for w in others],
    }
