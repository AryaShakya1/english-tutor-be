from random import Random

import pytest

from app.domain import world as w


def test_the_list_is_whole():
    assert len(w.COUNTRIES) == 195 == len(w.BY_CODE) == len({c.name for c in w.COUNTRIES})
    assert {c.continent for c in w.COUNTRIES} == set(w.CONTINENTS)
    assert all(-90 <= c.lat <= 90 and -180 <= c.lng <= 180 and c.level in (1, 2, 3) and c.capital for c in w.COUNTRIES)
    assert (w.BY_CODE["NP"].capital, w.BY_CODE["AU"].capital, w.BY_CODE["BR"].capital) == ("Kathmandu", "Canberra", "Brasília")


def test_every_country_has_its_facts():
    assert len({c.fact for c in w.COUNTRIES}) == 195 and all(20 < len(c.fact) <= 100 and c.fact.endswith(".") for c in w.COUNTRIES)
    assert all(c.population > 0 and c.area > 0 and c.money and c.languages for c in w.COUNTRIES)
    assert max(w.COUNTRIES, key=lambda c: c.area).code == "RU" and min(w.COUNTRIES, key=lambda c: c.area).code == "VA"
    assert {c.code for c in sorted(w.COUNTRIES, key=lambda c: -c.population)[:2]} == {"IN", "CN"}


@pytest.mark.parametrize("mode", w.MODES)
@pytest.mark.parametrize("region", [w.WORLD, *w.CONTINENTS])
def test_every_round_has_ten_countries_and_fair_choices(mode, region):
    for seed in range(20):
        items = w.new_round(mode, region, set(), Random(seed))
        assert len({i["code"] for i in items}) == w.ROUND
        assert {i["kind"] for i in items} == set(w.MODES[mode])
        for i in items:
            country = w.BY_CODE[i["code"]]
            assert region in (w.WORLD, country.continent) and i["kind"] in country.asks
            if i["kind"] == "place":
                assert i["options"] == []
                continue
            assert len(set(i["options"])) == 4 and i["code"] in i["options"]
            assert not any(pair <= set(i["options"]) for pair in w.LOOKALIKES)
            assert {w.BY_CODE[c].continent for c in i["options"]} == {country.continent}


def test_new_players_start_with_well_known_countries():
    items = w.new_round("flags", w.WORLD, set(), Random(1))
    assert all(w.BY_CODE[i["code"]].level == 1 for i in items)


def test_a_round_is_mostly_new_with_two_known_ones():
    known = {(c.code, "flag") for c in w.COUNTRIES if c.level == 1}
    items = w.new_round("flags", w.WORLD, known, Random(2))
    assert sum((i["code"], "flag") in known for i in items) == w.REVIEWS


def test_someone_who_knows_everything_can_still_play():
    known = {(c.code, k) for c in w.COUNTRIES for k in c.asks}
    assert len(w.new_round("tour", "Oceania", known, Random(3))) == w.ROUND


def test_a_disputed_capital_is_never_asked_or_offered():
    for seed in range(60):
        for i in w.new_round("capitals", "Asia", set(), Random(seed)):
            assert not w.NO_CAPITAL_QUESTION & {i["code"], *i["options"]}


def test_capitals_are_asked_among_cities_of_the_same_country():
    asked = {c.code for c in w.COUNTRIES if "capital" in c.asks}
    assert set(w.CITIES) == asked
    for code in asked:
        country = w.BY_CODE[code]
        assert len({*w.CITIES[code], country.capital}) == 7
        for seed in range(5):
            cities = w.city_choices(country, Random(seed))
            assert len(set(cities)) == 4 and {country.capital, w.CITIES[code][0]} <= set(cities) <= {country.capital, *w.CITIES[code]}
    items = w.new_round("tour", w.WORLD, set(), Random(1))
    assert all(len(i["cities"]) == (4 if i["kind"] == "capital" else 0) for i in items)
