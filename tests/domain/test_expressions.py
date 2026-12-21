"""The daily expression: TC-1 to TC-3."""
from app.domain import expressions as ex


def test_day_one_is_the_first_idiom():  # TC-1
    e = ex.for_day(ex.START_DAY)
    assert (e.kind, e.number, e.phrase, e.date) == ("idiom", 1, "Break a leg", "2026-12-21")


def test_idiom_and_metaphor_alternate_each_moving_to_its_next_entry():  # TC-1
    days = [ex.for_day(ex.START_DAY + i) for i in range(4)]
    assert [e.kind for e in days] == ["idiom", "metaphor", "idiom", "metaphor"]
    assert [e.number for e in days] == [1, 2, 3, 4]
    assert [e.phrase for e in days] == [ex.bank()["idiom"][0].phrase, ex.bank()["metaphor"][0].phrase, ex.bank()["idiom"][1].phrase, ex.bank()["metaphor"][1].phrase]


def test_each_list_wraps_on_its_own():  # TC-2
    n = len(ex.bank()["idiom"])
    assert ex.for_day(ex.START_DAY + 2 * n).phrase == ex.for_day(ex.START_DAY).phrase
    m = len(ex.bank()["metaphor"])
    assert ex.for_day(ex.START_DAY + 1 + 2 * m).phrase == ex.for_day(ex.START_DAY + 1).phrase


def test_a_day_before_day_one_shows_day_one():  # TC-1
    assert ex.for_day(ex.START_DAY - 9) == ex.for_day(ex.START_DAY)


def test_recent_is_the_earlier_days_newest_first_and_never_before_day_one():  # TC-2
    assert ex.recent(ex.START_DAY) == []
    assert [e.number for e in ex.recent(ex.START_DAY + 2)] == [2, 1]
    assert [e.number for e in ex.recent(ex.START_DAY + 30)] == [30, 29, 28]


def test_every_entry_is_complete():  # TC-3
    for kind, entries in ex.bank().items():
        assert entries, kind
        for i, e in enumerate(entries, 1):
            assert all(getattr(e, f).strip() for f in ex.FIELDS), (kind, i)
