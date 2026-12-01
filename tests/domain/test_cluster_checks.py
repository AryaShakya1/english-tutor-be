"""Content rules for clusters (TC-C03, TC-C04)."""
import dataclasses

import pytest

from app.domain.cluster_checks import check_clusters
from app.domain.words import Cluster, RelatedWord
from tests.domain.factories import RELATIONS, cluster, dictionary_of, entry, related


def good() -> list[Cluster]:
    return [
        cluster("c1", "adapt", ("adept", "merit", "vivid", "brave")),
        cluster("c2", "grasp", ("solve",)),
    ]


def problems(clusters, dictionary=None, legacy=None):
    return check_clusters(clusters, dictionary if dictionary is not None else dictionary_of(*clusters), RELATIONS, legacy)


def test_a_valid_set_of_clusters_has_no_problems():  # TC-C03
    assert problems(good()) == []


def test_the_existing_words_must_all_be_placed():
    assert problems(good(), legacy=["adapt", "solve"]) == []
    assert any("'ghost' is not in any cluster" in p for p in problems(good(), legacy=["adapt", "ghost"]))


def replace_related(c: Cluster, index: int, **over) -> Cluster:
    items = list(c.related)
    r = items[index]
    entry_fields = {k: v for k, v in over.items() if k in {f.name for f in dataclasses.fields(r.entry)}}
    rel_fields = {k: v for k, v in over.items() if k in ("relation", "note")}
    items[index] = RelatedWord(entry=dataclasses.replace(r.entry, **entry_fields), **{"relation": r.relation, "note": r.note, **rel_fields})
    return dataclasses.replace(c, related=tuple(items))


def with_daily(c: Cluster, **over) -> Cluster:
    return dataclasses.replace(c, daily=dataclasses.replace(c.daily, **over))


DEFECTS = [
    ("duplicate across clusters", lambda cs: [cs[0], cluster("c2", "grasp", ("adept",))], "'adept' is already used in cluster 'c1'"),
    ("duplicate inside a cluster", lambda cs: [cluster("c1", "adapt", ("adept", "adept")), cs[1]], "'adept' is already used in cluster 'c1'"),
    ("five related words", lambda cs: [cluster("c1", "adapt", ("adept", "merit", "vivid", "brave", "solve")), cs[1]], "has 5 related words"),
    ("four letters", lambda cs: [with_daily(cs[0], word="cats"), cs[1]], "'cats' is not exactly 5 lowercase letters"),
    ("uppercase", lambda cs: [with_daily(cs[0], word="Adapt"), cs[1]], "'Adapt' is not exactly 5 lowercase letters"),
    ("non-ascii letters", lambda cs: [with_daily(cs[0], word="café1"), cs[1]], "'café1' is not exactly 5 lowercase letters"),
    ("unknown relation", lambda cs: [replace_related(cs[0], 0, relation="rhymes"), cs[1]], "unknown relation 'rhymes'"),
    ("empty meaning", lambda cs: [with_daily(cs[0], meaning=" "), cs[1]], "'adapt' has an empty meaning"),
    ("empty note", lambda cs: [replace_related(cs[0], 0, note=""), cs[1]], "'adept' has an empty note"),
    ("example without the word", lambda cs: [with_daily(cs[0], example="Nothing relevant here."), cs[1]], "the example for 'adapt' does not use the word"),
    ("no synonyms", lambda cs: [with_daily(cs[0], synonyms=()), cs[1]], "'adapt' needs at least one synonym"),
    # The daily word must not show up where a player can read it before learning it (TC-C04, QA).
    ("theme names the daily word", lambda cs: [dataclasses.replace(cs[0], theme="Adapt and thrive"), cs[1]], "the theme names the daily word 'adapt'"),
    ("theme names an inflected daily word", lambda cs: [dataclasses.replace(cs[0], theme="Adapting to change"), cs[1]], "the theme names the daily word 'adapt'"),
    ("related meaning names the daily word", lambda cs: [replace_related(cs[0], 0, meaning="a way to adapt to change"), cs[1]], "the meaning of 'adept' names the daily word 'adapt'"),
    ("related example names the daily word", lambda cs: [replace_related(cs[0], 0, example="I adapted when I used adept words."), cs[1]], "the example of 'adept' names the daily word 'adapt'"),
    ("related synonym names the daily word", lambda cs: [replace_related(cs[0], 0, synonyms=("adapt", "skilled")), cs[1]], "a synonym of 'adept' names the daily word 'adapt'"),
    ("a meaning contains its own word", lambda cs: [with_daily(cs[0], meaning="to adapt is to change"), cs[1]], "the meaning of 'adapt' contains the word itself"),
]


@pytest.mark.parametrize(("label", "make", "expected"), DEFECTS, ids=[d[0] for d in DEFECTS])
def test_each_rule_breaks_the_check_and_names_the_problem(label, make, expected):  # TC-C04
    clusters = make(good())
    found = problems(clusters)
    assert any(expected in p for p in found), found
    assert found and all(isinstance(p, str) for p in found)


def test_a_word_missing_from_the_guess_dictionary_is_a_problem():  # TC-C04
    clusters = good()
    found = problems(clusters, dictionary=dictionary_of(*clusters) - {"merit"})
    assert any("'merit' is not in the guess dictionary" in p for p in found)


def test_a_cluster_without_a_theme_or_with_a_repeated_id_is_a_problem():  # TC-C04
    base = good()
    assert any("theme is empty" in p for p in problems([dataclasses.replace(base[0], theme=""), base[1]]))
    assert any("id is used by another cluster" in p for p in problems([base[0], dataclasses.replace(base[1], id="c1")]))


def test_a_cluster_with_no_daily_word_cannot_even_be_read():  # TC-C04 (the missing-daily case is a parse error)
    from app.domain.words import ClusterFileError, cluster_from_dict

    with pytest.raises(ClusterFileError, match="missing daily word"):
        cluster_from_dict({"id": "c1", "theme": "t", "related": []})


def test_a_related_note_may_name_the_daily_word_because_it_is_withheld_until_the_word_is_learned():  # TC-C04
    base = good()
    assert problems([replace_related(base[0], 0, note="To be adept is to adapt well."), base[1]]) == []


def test_the_daily_word_is_found_whole_with_its_inflections_but_not_inside_other_words():  # TC-C04
    from app.domain.cluster_checks import mentions

    assert all(mentions(f"We {form} quickly.", "adapt") for form in ("adapt", "adapts", "adapted", "adapting"))
    assert mentions("She will visit and visited and is visiting.", "visit") and mentions("Guided tours guide you.", "guide")
    assert mentions("Happier and happily.", "happy")
    assert not mentions("an adaptable person", "adapt")  # a different word
    assert not mentions("The cat sat.", "adapt")
