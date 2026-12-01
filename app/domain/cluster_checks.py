"""Content rules for word clusters. Pure: the generation script checks a draft with it and a test checks the shipped file.

It returns problems as plain sentences (never raises), each naming the cluster and word so a reviewer or the model
can act on it.
"""
import re
from collections.abc import Collection, Iterable, Sequence

from app.domain.words import Cluster, WordEntry

MAX_RELATED = 4
_FIVE_LETTERS = re.compile(r"[a-z]{5}", re.ASCII)
_TOKEN = re.compile(r"[a-z]+")


def word_forms(word: str) -> frozenset[str]:
    """The word and its common inflections (adapt, adapts, adapted, adapting, ...), for spotting it inside a text."""
    stem = word[:-1] if word.endswith("e") else word
    forms = {word, word + "s", word + "es", word + "ed", word + "d", word + "ing", word + "ly", word + "er", word + "ers", stem + "ing", stem + "ed", stem + "es", stem + "er", stem + "ers", stem + "ion"}
    if word.endswith("y"):
        base = word[:-1]
        forms |= {base + "ies", base + "ied", base + "ier", base + "ily", base + "iness"}
    return frozenset(forms)


def mentions(text: str, word: str) -> bool:
    """Does the text use the word or one of its common inflections as a whole word?"""
    forms = word_forms(word)
    return any(token in forms for token in _TOKEN.findall(text.lower()))


def _entry_problems(where: str, e: WordEntry, dictionary: Collection[str]) -> list[str]:
    out: list[str] = []
    if not _FIVE_LETTERS.fullmatch(e.word):
        out.append(f"{where}: {e.word!r} is not exactly 5 lowercase letters a to z")
    for field in ("syllables", "ipa", "pos", "meaning", "example"):
        if not str(getattr(e, field)).strip():
            out.append(f"{where}: {e.word!r} has an empty {field}")
    if not e.synonyms or not all(str(s).strip() for s in e.synonyms):
        out.append(f"{where}: {e.word!r} needs at least one synonym, none empty")
    # Examples may use an inflected form (adapt, adapted), so the first four letters must appear.
    if e.word and e.word[:4] not in e.example.lower():
        out.append(f"{where}: the example for {e.word!r} does not use the word")
    if e.word not in dictionary:
        out.append(f"{where}: {e.word!r} is not in the guess dictionary")
    # The meaning is the clue while the word is being played: it must not contain the answer.
    if mentions(e.meaning, e.word):
        out.append(f"{where}: the meaning of {e.word!r} contains the word itself, which would give the answer away")
    return out


def check_clusters(
    clusters: Sequence[Cluster],
    dictionary: Collection[str],
    relation_types: Collection[str],
    legacy_words: Iterable[str] | None = None,
) -> list[str]:
    """Every problem found in the clusters; an empty list means they are fit to ship."""
    problems: list[str] = []
    seen_ids: set[str] = set()
    owner: dict[str, str] = {}  # word -> the cluster that first used it
    for c in clusters:
        where = f"cluster {c.id!r}"
        if not c.id.strip():
            problems.append("a cluster has no id")
        elif c.id in seen_ids:
            problems.append(f"{where}: the id is used by another cluster")
        seen_ids.add(c.id)
        if not c.theme.strip():
            problems.append(f"{where}: the theme is empty")
        if len(c.related) > MAX_RELATED:
            problems.append(f"{where}: has {len(c.related)} related words, at most {MAX_RELATED} are allowed")
        problems += _entry_problems(where, c.daily, dictionary)
        # A practice word can be played before the daily word, and its theme, clue, entry and synonyms are shown then.
        # None of them may contain the daily word. (The note may: it is withheld until the daily word is learned.)
        if mentions(c.theme, c.daily.word):
            problems.append(f"{where}: the theme names the daily word {c.daily.word!r}, which would give it away")
        for r in c.related:
            problems += _entry_problems(where, r.entry, dictionary)
            for field in ("meaning", "example"):
                if mentions(getattr(r.entry, field), c.daily.word):
                    problems.append(f"{where}: the {field} of {r.entry.word!r} names the daily word {c.daily.word!r}, which would give it away")
            if any(mentions(syn, c.daily.word) for syn in r.entry.synonyms):
                problems.append(f"{where}: a synonym of {r.entry.word!r} names the daily word {c.daily.word!r}, which would give it away")
            if r.relation not in relation_types:
                problems.append(f"{where}: {r.entry.word!r} has the unknown relation {r.relation!r}")
            if not r.note.strip():
                problems.append(f"{where}: {r.entry.word!r} has an empty note")
        for word in [c.daily.word, *(r.entry.word for r in c.related)]:
            if word in owner:
                problems.append(f"{where}: {word!r} is already used in cluster {owner[word]!r}")
            else:
                owner[word] = c.id
    if legacy_words is not None:
        for word in legacy_words:
            if word not in owner:
                problems.append(f"the existing word {word!r} is not in any cluster")
    return problems
