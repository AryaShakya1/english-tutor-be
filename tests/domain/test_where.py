import re

from app.domain import where as w
from app.domain.world import BY_CODE, COUNTRIES


def test_every_country_but_the_two_with_a_disputed_capital_has_clues_that_do_not_name_it():
    assert {c.code for c in COUNTRIES} - set(w._CLUES) == {"IL", "PS"} and set(w._CLUES) <= set(BY_CODE)
    for code, (level, *clues) in w._CLUES.items():
        country = BY_CODE[code]
        assert level in w.LEVELS and len(clues) == 3
        for clue in clues:
            assert 10 < len(clue) <= 80 and clue.endswith("."), clue  # two lines on a small phone
            assert not re.search(rf"\b({re.escape(country.name)}|{re.escape(country.capital)})\b", clue), clue


def test_the_last_clue_is_the_capital():
    assert w.clues_of("EG")[3] == "My capital is Cairo." and len(w.clues_of("EG")) == 4
    assert w.clues_of("SG")[3] == w.clues_of("KW")[3] == "My capital has the same name as me."


def test_a_day_has_five_different_countries_from_easy_to_hard():
    for day in range(20_000, 20_400):
        codes = w.countries_of(day)
        assert len(set(codes)) == 5 and [w._CLUES[c][0] for c in codes] == [1, 1, 2, 2, 3]
        assert codes == w.countries_of(day)


def test_a_country_stays_away_for_weeks_and_every_one_has_its_turn():
    last: dict[str, int] = {}
    for day in range(20_000, 20_120):
        for code in w.countries_of(day):
            assert day - last.get(code, 0) >= 28, code
            last[code] = day
    assert set(last) == set(w._CLUES)


def test_the_way_from_a_wrong_guess():
    assert w.way(BY_CODE["FR"], BY_CODE["EG"]) == (3200, "south-east")
    assert w.way(BY_CODE["FJ"], BY_CODE["WS"])[1] == "north-east"  # over the date line, not around the world
    assert w.way(BY_CODE["CD"], BY_CODE["CG"])[0] == 100  # two capitals across a river
