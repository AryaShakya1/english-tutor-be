"""Learned-only dictionary entries (TC-039, TC-040)."""
from app.domain.rules import daily_index
from app.domain.words import WORDS
from tests.api.conftest import DAILY_WORD, TODAY, guess, start


def get_entry(client, headers, word):
    return client.get(f"/api/words/{word}", headers=headers)


def test_a_learned_word_returns_its_entry(client, headers, daily):  # TC-039
    guess(client, headers, daily["gameId"], DAILY_WORD)
    res = get_entry(client, headers, DAILY_WORD)
    assert res.status_code == 200
    entry = next(w for w in WORDS if w.word == DAILY_WORD)
    assert res.json() == {
        "word": entry.word, "syllables": entry.syllables, "ipa": entry.ipa, "pos": entry.pos,
        "meaning": entry.meaning, "example": entry.example, "synonyms": list(entry.synonyms),
    }


def test_unlearned_unknown_and_wrongly_cased_words_are_404(client, headers, daily):  # TC-040
    guess(client, headers, daily["gameId"], DAILY_WORD)
    tomorrow = WORDS[daily_index(TODAY + 1, len(WORDS))].word
    for word in (tomorrow, "zzzzz", DAILY_WORD.upper()):
        res = get_entry(client, headers, word)
        assert res.status_code == 404 and res.json()["error"] == "unknown-puzzle", word


def test_a_word_learned_by_someone_else_is_still_hidden(client, headers, daily):
    guess(client, headers, daily["gameId"], DAILY_WORD)
    from tests.api.conftest import other_headers

    assert get_entry(client, other_headers(), DAILY_WORD).status_code == 404


def test_the_player_id_header_is_required(client):
    assert client.get("/api/words/adapt").status_code == 400
