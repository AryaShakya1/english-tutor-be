"""Drafts word clusters with an LLM, checks them, and, once a person has reviewed them, adds them to the game.

Run from the english-tutor-be directory. The model needs ANTHROPIC_API_KEY exported in your shell for that run (it is
read only by scripts/cluster_drafter.py, never from .env, never logged, and it is not part of any deployed
environment). Use a scratch environment so your project .venv is left alone:

    UV_PROJECT_ENVIRONMENT=<scratch dir> uv run --group content python -m scripts.generate_clusters --regroup --start-date 2026-12-01
    UV_PROJECT_ENVIRONMENT=<scratch dir> uv run --group content python -m scripts.generate_clusters --count 49
    uv run python -m scripts.generate_clusters --accept          # validate the reviewed draft, then append it

--regroup  one-time: groups the existing words (app/data/words.json) into clusters. Their entries are kept as they are;
           only the theme, relation and note are drafted. A leftover word seeds a cluster completed with new words.
--count N  drafts N new clusters to follow the ones in app/data/clusters.json.
--accept   re-checks the draft together with clusters.json, appends it in order, and adds new words to dictionary.txt.
           A draft that fails the checks is refused and nothing is written.

Drafting never touches clusters.json or dictionary.txt: it writes clusters.draft.json and a review sheet
(clusters.review.md: 1 cluster in 10, plus every cluster that needed a retry). Read the sheet before you accept.
A cluster that still fails after 3 attempts is dropped, never padded, and the run ends with a non-zero exit code.
"""
import argparse
import json
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from app.domain.cluster_checks import check_clusters
from app.domain.words import (
    DATA,
    Cluster,
    ClusterFileError,
    RelatedWord,
    WordEntry,
    cluster_from_dict,
    cluster_to_dict,
    entry_to_dict,
    load_clusters,
)
from scripts.cluster_drafter import (
    DEFAULT_MODEL,
    AnthropicDrafter,
    ClusterDrafter,
    DraftError,
    DraftRequest,
    MissingApiKey,
)

MAX_ATTEMPTS = 3
SAMPLE_EVERY = 10  # the review sheet lists cluster 0, 10, 20, ... plus every retried cluster
DEFAULT_RELATION_TYPES = ("synonym", "antonym", "word family", "same topic", "used together")


@dataclass
class Drafted:
    clusters: list[Cluster] = field(default_factory=list)
    retried: set[str] = field(default_factory=set)  # ids of clusters that needed more than one attempt
    dropped: int = 0
    attempts: int = 0
    problems: list[str] = field(default_factory=list)  # the last failure of every dropped cluster


def read_dictionary(path: Path) -> set[str]:
    return {w for w in Path(path).read_text(encoding="utf-8").split() if w}


def _words(c: Cluster) -> list[str]:
    return [c.daily.word, *(r.entry.word for r in c.related)]


def _own_problems(candidate: Cluster, others: Sequence[Cluster], dictionary: Collection[str], types: Collection[str]) -> list[str]:
    """Problems that belong to the candidate. Its words may be new to the guess dictionary: accepting adds them."""
    found = check_clusters([*others, candidate], set(dictionary) | set(_words(candidate)), types)
    own = f"cluster {candidate.id!r}"
    return [p for p in found if p.startswith(own)]


def _next_id(taken: int) -> str:
    return f"c{taken + 1:03d}"


def draft_clusters(
    drafter: ClusterDrafter,
    *,
    count: int,
    existing: Sequence[Cluster],
    dictionary: Collection[str],
    relation_types: Sequence[str],
    seeds: Sequence[WordEntry] = (),
) -> Drafted:
    """Drafts one cluster per seed, then `count` free ones. Each gets up to MAX_ATTEMPTS, with the failures fed back."""
    out = Drafted()
    plan: list[WordEntry | None] = [*seeds, *([None] * count)]
    for seed in plan:
        taken = [*existing, *out.clusters]
        used = {w for c in taken for w in _words(c)}
        cid = _next_id(len(taken))
        failures: list[str] = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            out.attempts += 1
            try:
                raw = drafter.draft(DraftRequest(used, relation_types, tuple(failures), seed))
                if seed is not None:
                    given = raw.get("daily")
                    if isinstance(given, dict) and given.get("word", seed.word) != seed.word:
                        raise ClusterFileError(f"the daily word must be {seed.word!r}, not {given.get('word')!r}")
                    raw = {**raw, "daily": entry_to_dict(seed)}  # the existing entry is kept exactly as it is
                candidate = cluster_from_dict({**raw, "id": cid})
            except (DraftError, ClusterFileError) as e:
                failures = [str(e)]
                continue
            problems = _own_problems(candidate, taken, dictionary, relation_types)
            if not problems:
                out.clusters.append(candidate)
                if attempt > 1:
                    out.retried.add(cid)
                break
            failures = problems
        else:
            out.dropped += 1
            out.problems.extend(f"{cid}: {p}" for p in failures)
    return out


class GroupingFailed(Exception):
    def __init__(self, problems: Sequence[str]):
        super().__init__("could not group the existing words")
        self.problems = list(problems)


def regroup(
    drafter: ClusterDrafter,
    legacy: Sequence[WordEntry],
    *,
    dictionary: Collection[str],
    relation_types: Sequence[str],
) -> Drafted:
    """Groups the existing words into clusters, keeping every entry as it is. Leftover words each seed a new cluster."""
    by_word = {e.word: e for e in legacy}
    failures: list[str] = []
    grouped: list[Cluster] = []
    leftover: list[WordEntry] = []
    attempts = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts += 1
        try:
            raw = drafter.group(legacy, relation_types, tuple(failures))
            grouped, leftover, problems = _assemble(raw, by_word, dictionary, relation_types)
        except DraftError as e:
            problems = [str(e)]
        if not problems:
            break
        failures = problems
    else:
        raise GroupingFailed(failures)
    result = Drafted(clusters=grouped, attempts=attempts, retried={c.id for c in grouped} if attempts > 1 else set())
    seeded = draft_clusters(drafter, count=0, existing=grouped, dictionary=dictionary, relation_types=relation_types, seeds=leftover)
    result.clusters += seeded.clusters
    result.retried |= seeded.retried
    result.dropped, result.problems, result.attempts = seeded.dropped, seeded.problems, result.attempts + seeded.attempts
    return result


def _assemble(raw: dict, by_word: dict[str, WordEntry], dictionary: Collection[str], types: Sequence[str]):
    problems: list[str] = []
    clusters: list[Cluster] = []
    placed: dict[str, int] = {}

    def take(word: object) -> WordEntry | None:
        if not isinstance(word, str) or word not in by_word:
            problems.append(f"{word!r} is not one of the existing words")
            return None
        placed[word] = placed.get(word, 0) + 1
        return by_word[word]

    for i, c in enumerate(raw.get("clusters", [])):
        cid = _next_id(len(clusters))
        daily = take(c.get("daily"))
        related = []
        for r in c.get("related", []):
            entry = take(r.get("word"))
            if entry is not None:
                related.append(RelatedWord(entry, str(r.get("relation", "")), str(r.get("note", ""))))
        if daily is None:
            continue
        candidate = Cluster(cid, str(c.get("theme", "")), daily, tuple(related))
        problems += _own_problems(candidate, clusters, dictionary, types)
        clusters.append(candidate)
    leftover_words = [w for w in raw.get("leftover", []) if isinstance(w, str)]
    for w in leftover_words:
        take(w)
    problems += [f"{w!r} was placed {n} times" for w, n in placed.items() if n > 1]
    problems += [f"the existing word {w!r} was not placed" for w in by_word if w not in placed]
    leftover = [by_word[w] for w in leftover_words if w in by_word]
    return clusters, leftover, problems


# ---------------------------------------------------------------- files


def write_draft(path: Path, start_date: date, relation_types: Sequence[str], clusters: Sequence[Cluster]) -> None:
    data = {"startDate": start_date.isoformat(), "relationTypes": list(relation_types), "clusters": [cluster_to_dict(c) for c in clusters]}
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def review_sheet(drafted: Drafted, dictionary: Collection[str]) -> str:
    sample = [c for i, c in enumerate(drafted.clusters) if i % SAMPLE_EVERY == 0 or c.id in drafted.retried]
    new_words = sorted({w for c in drafted.clusters for w in _words(c)} - set(dictionary))
    lines = [
        "# Cluster review sheet",
        "",
        f"{len(drafted.clusters)} clusters drafted, {len(drafted.retried)} needed a retry, {drafted.dropped} dropped.",
        f"This sheet lists {len(sample)}: 1 in {SAMPLE_EVERY} plus every retried one. Check meaning, IPA, syllables, example, relation and note.",
        f"Words new to the guess dictionary ({len(new_words)}), added on --accept: {', '.join(new_words) or 'none'}.",
        "",
    ]
    for c in sample:
        retried = " (retried)" if c.id in drafted.retried else ""
        lines += [f"## {c.id}: {c.theme}{retried}", ""]
        for label, e, extra in [("daily", c.daily, ""), *((r.relation, r.entry, r.note) for r in c.related)]:
            flag = "  [NEW to the dictionary]" if e.word not in dictionary else ""
            lines.append(f"- **{e.word}** ({label}) {e.syllables} {e.ipa} {e.pos}{flag}")
            lines.append(f"  - meaning: {e.meaning}")
            lines.append(f"  - example: {e.example}")
            lines.append(f"  - synonyms: {', '.join(e.synonyms)}")
            if extra:
                lines.append(f"  - note: {extra}")
        lines.append("")
    return "\n".join(lines)


def accept(clusters_path: Path, draft_path: Path, dictionary_path: Path) -> int:
    """Validates the draft together with the existing clusters, then appends it. Writes nothing when anything fails."""
    try:
        draft = load_clusters(draft_path)
        existing = load_clusters(clusters_path) if Path(clusters_path).exists() else None
    except ClusterFileError as e:
        print(f"Cannot accept: {e}", file=sys.stderr)
        return 1
    base_types = existing.relation_types if existing else draft.relation_types
    combined = [*(existing.clusters if existing else ()), *draft.clusters]
    dictionary = read_dictionary(dictionary_path)
    new_words = sorted({w for c in draft.clusters for w in _words(c)} - dictionary)
    problems = check_clusters(combined, dictionary | set(new_words), base_types)
    if problems:
        print("Refused. Nothing was written:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    data = {
        "startDate": (existing.start_date if existing else draft.start_date).isoformat(),
        "relationTypes": list(base_types),
        "clusters": [cluster_to_dict(c) for c in combined],
    }
    Path(clusters_path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if new_words:
        Path(dictionary_path).write_text("\n".join(sorted(dictionary | set(new_words))) + "\n", encoding="utf-8")
    print(f"Added {len(draft.clusters)} clusters and {len(new_words)} words to the dictionary.")
    return 0


# ---------------------------------------------------------------- command line


def _legacy_entries(path: Path) -> list[WordEntry]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return [WordEntry(**{**w, "synonyms": tuple(w["synonyms"])}) for w in raw]


def _report(out: Drafted, wanted: int, draft_path: Path, review_path: Path) -> int:
    print(f"Drafted {len(out.clusters)} of {wanted} clusters in {out.attempts} model calls; {len(out.retried)} needed a retry; {out.dropped} dropped.")
    for p in out.problems:
        print(f"  dropped: {p}", file=sys.stderr)
    print(f"Draft: {draft_path}\nReview sheet: {review_path}\nRead the sheet, then run with --accept.")
    return 0 if len(out.clusters) >= wanted and out.dropped == 0 else 1


def main(argv: Sequence[str] | None = None, drafter: ClusterDrafter | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft word clusters with an LLM, then accept the reviewed draft.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--regroup", action="store_true", help="group the existing words into clusters (one time)")
    mode.add_argument("--accept", action="store_true", help="validate the reviewed draft and append it to clusters.json")
    parser.add_argument("--count", type=int, default=0, help="how many new clusters to draft")
    parser.add_argument("--start-date", type=date.fromisoformat, help="with --regroup: the Nepal date of the first cluster")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--clusters", type=Path, default=DATA / "clusters.json")
    parser.add_argument("--draft", type=Path, default=DATA / "clusters.draft.json")
    parser.add_argument("--review", type=Path, default=DATA / "clusters.review.md")
    parser.add_argument("--dictionary", type=Path, default=DATA / "dictionary.txt")
    parser.add_argument("--legacy", type=Path, default=DATA / "words.json")
    args = parser.parse_args(argv)

    if args.accept:
        return accept(args.clusters, args.draft, args.dictionary)

    if args.regroup:
        if args.start_date is None:
            print("--regroup needs --start-date, for example 2026-12-01.", file=sys.stderr)
            return 1
        if args.clusters.exists():
            print(f"{args.clusters} already exists; --regroup is a one-time step.", file=sys.stderr)
            return 1
    elif args.count < 1:
        print("Give --count N (new clusters to draft), --regroup, or --accept.", file=sys.stderr)
        return 1

    if drafter is None:
        try:
            drafter = AnthropicDrafter(model=args.model)
        except MissingApiKey as e:
            print(e, file=sys.stderr)
            return 1

    dictionary = read_dictionary(args.dictionary)
    if args.regroup:
        types: Sequence[str] = DEFAULT_RELATION_TYPES
        start = args.start_date
        legacy = _legacy_entries(args.legacy)
        try:
            out = regroup(drafter, legacy, dictionary=dictionary, relation_types=types)
        except GroupingFailed as e:
            print("Could not group the existing words:\n  " + "\n  ".join(e.problems), file=sys.stderr)
            return 1
        wanted = len(out.clusters) + out.dropped
    else:
        try:
            current = load_clusters(args.clusters)
        except ClusterFileError as e:
            print(f"Cannot read {args.clusters}: {e}. Run --regroup first.", file=sys.stderr)
            return 1
        types, start = current.relation_types, current.start_date
        out = draft_clusters(drafter, count=args.count, existing=current.clusters, dictionary=dictionary, relation_types=types)
        wanted = args.count

    write_draft(args.draft, start, types, out.clusters)
    args.review.write_text(review_sheet(out, dictionary), encoding="utf-8")
    return _report(out, wanted, args.draft, args.review)


if __name__ == "__main__":
    sys.exit(main())
