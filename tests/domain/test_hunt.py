"""The making of a hunt: a whole trail every day, whose riddles never say their own answer."""
import pytest

from app.domain import hunt as h

DAYS = range(20800, 20900)


@pytest.mark.parametrize("day", DAYS)
def test_a_hunt_is_whole(day):
    m = h.mystery_of(day)
    assert m == h.mystery_of(day)
    assert [c["id"] for c in m["clues"]] == list(range(h.CLUES))
    places = [h.PLACES[c["place"]] for c in m["clues"]]
    halls = [p["hall"] for p in places]
    assert len({p["id"] for p in places}) == h.CLUES
    assert all(p.get("not_when") != m["treasure"] for p in places)  # what is missing cannot be searched
    assert len(set(halls)) == 4  # one clue in each
    assert all(any(c["riddle"].startswith(r) for r in p["riddles"]) and c["text"] == p["fact"] for c, p in zip(m["clues"], places))
    assert h.HALLS[m["scene"]][0] != halls[-1]  # the treasure is never found where it belongs
    assert m["story"] in next(c for c in h.CASES if c["treasure"] == m["treasure"])["why"][m["who"]]


def test_every_case_has_a_story_for_every_figure():
    assert len({c["treasure"] for c in h.CASES}) == len(h.CASES) == 14
    assert all(set(c["why"]) == set(h.FIGURES) and all(c["why"].values()) for c in h.CASES)


def test_every_place_has_riddles_that_do_not_say_its_name():
    assert len({p["id"] for p in h.PLACES}) == len({p["name"] for p in h.PLACES}) == len(h.PLACES) == 22
    assert {p["hall"] for p in h.PLACES} == set(h.HALL_LINES) == {key for key, _ in h.HALLS}
    riddles = [r for p in h.PLACES for r in p["riddles"]]
    assert len(set(riddles)) == len(riddles) == 3 * len(h.PLACES)
    dull = {"the", "of", "on", "a", "for", "with", "by", "big", "tall", "great", "wooden", "red", "small"}
    for p in h.PLACES:
        said = {w.strip(".,") for r in p["riddles"] for w in r.lower().split()}
        assert not said & (set(p["name"].split()) - dull), p["name"]
    names = {name.lower() for _, name in h.HALLS}
    assert not any(name in line.lower() for lines in h.HALL_LINES.values() for line in lines for name in names)
    assert {p["not_when"] for p in h.PLACES if "not_when" in p} <= {c["treasure"] for c in h.CASES}


def test_every_place_gets_its_turn():
    used = {c["place"] for day in DAYS for c in h.mystery_of(day)["clues"]}
    assert used == set(range(len(h.PLACES)))


def test_every_place_has_a_fact_of_its_own():
    facts = [p["fact"] for p in h.PLACES]
    assert len(set(facts)) == len(facts) and all(20 < len(f) < 110 and f.endswith(".") for f in facts)


def test_the_score_falls_and_stops_at_the_floor():
    assert h.score_of(0, 0) == 500
    assert h.score_of(2, 1) == 500 - 20 - 25
    assert h.score_of(50, 8) == h.FLOOR
