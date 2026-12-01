"""The word list and the guess dictionary, loaded once from app/data."""
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.domain.clock import day_number_of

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


@dataclass(frozen=True)
class RelatedWord:
    """A practice word of a cluster: its entry plus how it relates to the cluster's daily word."""

    entry: WordEntry
    relation: str
    note: str  # one line; may name the daily word, so it is only shown once that word is learned


@dataclass(frozen=True)
class Cluster:
    """One day's set: the daily word and up to four related practice words that share a theme."""

    id: str
    theme: str
    daily: WordEntry
    related: tuple[RelatedWord, ...]


@dataclass(frozen=True)
class ClusterFile:
    start_date: date  # the Nepal date of the first cluster; cluster i is served on start_date + i days
    relation_types: tuple[str, ...]
    clusters: tuple[Cluster, ...]


class ClusterFileError(ValueError):
    """The cluster data is malformed in a way that stops it being read (not a content rule: see cluster_checks)."""


def _entry_from_dict(raw: object, where: str) -> WordEntry:
    if not isinstance(raw, dict):
        raise ClusterFileError(f"{where}: expected an object")
    try:
        return WordEntry(
            word=raw["word"],
            syllables=raw["syllables"],
            ipa=raw["ipa"],
            pos=raw["pos"],
            meaning=raw["meaning"],
            example=raw["example"],
            synonyms=tuple(raw["synonyms"]),
        )
    except (KeyError, TypeError) as e:
        raise ClusterFileError(f"{where}: missing or invalid field {e}") from None


def cluster_from_dict(raw: object) -> Cluster:
    """Builds a Cluster from its JSON shape. Raises ClusterFileError when a part cannot be read at all."""
    if not isinstance(raw, dict):
        raise ClusterFileError("a cluster must be an object")
    cid = raw.get("id")
    where = f"cluster {cid!r}"
    if "daily" not in raw:
        raise ClusterFileError(f"{where}: missing daily word")
    related_raw = raw.get("related", [])
    if not isinstance(related_raw, list):
        raise ClusterFileError(f"{where}: related must be a list")
    related = []
    for i, r in enumerate(related_raw):
        entry = _entry_from_dict(r, f"{where} related[{i}]")
        related.append(RelatedWord(entry=entry, relation=r.get("relation", ""), note=r.get("note", "")))
    return Cluster(
        id=str(cid) if cid is not None else "",
        theme=str(raw.get("theme", "")),
        daily=_entry_from_dict(raw["daily"], f"{where} daily"),
        related=tuple(related),
    )


def entry_to_dict(e: WordEntry) -> dict:
    return {
        "word": e.word, "syllables": e.syllables, "ipa": e.ipa, "pos": e.pos,
        "meaning": e.meaning, "example": e.example, "synonyms": list(e.synonyms),
    }


def cluster_to_dict(c: Cluster) -> dict:
    """The JSON shape of a cluster: the inverse of cluster_from_dict."""
    return {
        "id": c.id,
        "theme": c.theme,
        "daily": entry_to_dict(c.daily),
        "related": [{**entry_to_dict(r.entry), "relation": r.relation, "note": r.note} for r in c.related],
    }


def load_clusters(path: Path) -> ClusterFile:
    """Reads a cluster file: startDate (YYYY-MM-DD), relationTypes and clusters. Pure parsing; content rules are checked elsewhere."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ClusterFileError(f"cannot read {path}: {e}") from None
    if not isinstance(raw, dict):
        raise ClusterFileError("the cluster file must be an object")
    start = raw.get("startDate")
    try:
        start_date = date.fromisoformat(start)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ClusterFileError(f"startDate must be a date like 2026-12-01, got {start!r}") from None
    types = raw.get("relationTypes")
    if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
        raise ClusterFileError("relationTypes must be a list of names")
    clusters = raw.get("clusters")
    if not isinstance(clusters, list):
        raise ClusterFileError("clusters must be a list")
    return ClusterFile(
        start_date=start_date,
        relation_types=tuple(types),
        clusters=tuple(cluster_from_dict(c) for c in clusters),
    )


def cluster_on(clusters: Sequence[Cluster], start_day: int, day: int) -> Cluster | None:
    """The cluster served on a Nepal day number: index 0 on start_day, then one per day, in file order. None outside the file."""
    index = day - start_day
    return clusters[index] if 0 <= index < len(clusters) else None


_FILE = load_clusters(DATA / "clusters.json")
START_DATE: date = _FILE.start_date  # the Nepal date of the first cluster
START_DAY: int = day_number_of(START_DATE)
RELATION_TYPES: tuple[str, ...] = _FILE.relation_types
CLUSTERS: tuple[Cluster, ...] = _FILE.clusters

# Every word, each cluster's daily word first and then its related words, in file order.
WORDS: tuple[WordEntry, ...] = tuple(e for c in CLUSTERS for e in (c.daily, *(r.entry for r in c.related)))
TOTAL_WORDS = len(WORDS)

_ENTRY_OF: dict[str, WordEntry] = {w.word: w for w in WORDS}
_CLUSTER_OF: dict[str, Cluster] = {w: c for c in CLUSTERS for w in (c.daily.word, *(r.entry.word for r in c.related))}

ALLOWED: frozenset[str] = frozenset(
    {w for w in (DATA / "dictionary.txt").read_text(encoding="utf-8").split() if w} | set(_ENTRY_OF)
)


def is_allowed_guess(guess: str) -> bool:
    return guess in ALLOWED


def entry_for(word: str) -> WordEntry | None:
    """A list word by exact spelling, for reopening learned words and for audio."""
    return _ENTRY_OF.get(word)


def cluster_for_day(day: int) -> Cluster | None:
    """The cluster served on a Nepal day number, or None before the start date and after the last cluster."""
    return cluster_on(CLUSTERS, START_DAY, day)


_DAY_OF: dict[str, int] = {c.id: START_DAY + i for i, c in enumerate(CLUSTERS)}


def cluster_day(cluster: Cluster) -> int:
    """The Nepal day number a cluster is served on."""
    return _DAY_OF[cluster.id]


def cluster_of(word: str) -> Cluster | None:
    """The cluster a word belongs to (as its daily or one of its related words)."""
    return _CLUSTER_OF.get(word)
