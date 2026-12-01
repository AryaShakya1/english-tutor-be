"""The relation block and its leak rule (TC-C31)."""
import dataclasses
import json

import pytest

from app.domain.relations import relation_for
from tests.domain.factories import cluster, related

C = cluster("c1", "adapt", ())
C = dataclasses.replace(
    C,
    theme="Change and flexibility",
    related=(
        related("pivot", "synonym", "To pivot is to adapt your plan."),
        related("rigid", "antonym", "A rigid person does not adapt."),
        related("erode", "same topic", "Conditions erode, so you adapt."),
        related("novel", "same topic", "A novel situation makes you adapt."),
    ),
)


def test_a_related_word_before_the_daily_word_gets_only_theme_and_type():  # TC-C31
    r = relation_for(C, "pivot", {"pivot"})
    assert (r.theme, r.type, r.note, r.daily_word) == ("Change and flexibility", "synonym", None, None)
    assert r.learned_in_cluster == ("pivot",) and r.remaining == 3


def test_a_related_word_after_the_daily_word_gets_everything():  # TC-C31
    r = relation_for(C, "rigid", {"adapt", "pivot", "rigid"})
    assert (r.type, r.note, r.daily_word) == ("antonym", "A rigid person does not adapt.", "adapt")
    assert r.learned_in_cluster == ("pivot", "rigid") and r.remaining == 2


@pytest.mark.parametrize(
    ("learned", "expected_learned", "remaining"),
    [({"adapt"}, (), 4), ({"adapt", "rigid", "novel"}, ("rigid", "novel"), 2), ({"adapt", "pivot", "rigid", "erode", "novel"}, ("pivot", "rigid", "erode", "novel"), 0)],
)
def test_the_daily_word_lists_what_was_learned_and_counts_the_rest(learned, expected_learned, remaining):  # TC-C31
    r = relation_for(C, "adapt", learned)
    assert (r.type, r.note, r.daily_word) == (None, None, "adapt")
    assert r.learned_in_cluster == expected_learned and r.remaining == remaining


def test_no_unlearned_related_word_or_early_daily_word_appears_in_the_output():  # TC-C31
    r = relation_for(C, "pivot", {"pivot"})
    text = json.dumps(dataclasses.asdict(r))
    for hidden in ("adapt", "rigid", "erode", "novel", "does not adapt"):
        assert hidden not in text, hidden
    d = relation_for(C, "adapt", {"adapt", "pivot"})
    assert "rigid" not in json.dumps(dataclasses.asdict(d))  # only a count, never the unplayed words


def test_a_word_outside_the_cluster_is_an_error():  # TC-C31
    with pytest.raises(ValueError):
        relation_for(C, "ghost", set())


def test_a_short_cluster_counts_only_its_own_related_words():  # TC-C31
    short = dataclasses.replace(C, related=C.related[:2])
    assert relation_for(short, "adapt", {"adapt"}).remaining == 2


def test_a_past_day_shows_the_whole_link_because_its_daily_word_can_no_longer_be_played():  # TC-C31
    r = relation_for(C, "rigid", {"rigid"}, past=True)  # the daily word was never learned
    assert (r.type, r.note, r.daily_word) == ("antonym", "A rigid person does not adapt.", "adapt")
    today = relation_for(C, "rigid", {"rigid"}, past=False)
    assert (today.note, today.daily_word) == (None, None)
