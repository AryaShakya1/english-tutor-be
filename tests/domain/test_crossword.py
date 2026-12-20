"""The crossword puzzle bank (TC-048) and rules (TC-004, TC-011, TC-018). Pure: no database or HTTP."""
import json
from pathlib import Path

import pytest

from app.domain import crossword as cw

DATA = Path(__file__).resolve().parent.parent.parent / "app" / "data"
PUZZLES = json.loads((DATA / "crosswords.json").read_text())["puzzles"]
DICTIONARY = {w.strip().upper() for w in (DATA / "dictionary.txt").read_text().split() if w.strip()}


def runs(rows: list[str]) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]]]:
    """Every across and down run of two or more letters, as (row, col, word), in reading order."""
    across, down = [], []
    for r in range(5):
        for c in range(5):
            if rows[r][c] == "#":
                continue
            if (c == 0 or rows[r][c - 1] == "#") and c < 4 and rows[r][c + 1] != "#":
                word = ""
                for k in range(c, 5):
                    if rows[r][k] == "#":
                        break
                    word += rows[r][k]
                across.append((r, c, word))
            if (r == 0 or rows[r - 1][c] == "#") and r < 4 and rows[r + 1][c] != "#":
                word = ""
                for k in range(r, 5):
                    if rows[k][c] == "#":
                        break
                    word += rows[k][c]
                down.append((r, c, word))
    return across, down


def test_the_bank_has_at_least_thirty_puzzles_with_unique_ids():
    assert len(PUZZLES) >= 30
    assert len({p["id"] for p in PUZZLES}) == len(PUZZLES)


def test_every_grid_is_five_by_five_of_letters_and_blocks():
    for p in PUZZLES:
        assert len(p["rows"]) == 5, p["id"]
        for row in p["rows"]:
            assert len(row) == 5 and all(ch == "#" or ("A" <= ch <= "Z") for ch in row), (p["id"], row)


def test_every_run_has_exactly_one_clue_and_every_clue_has_a_run():
    for p in PUZZLES:
        across, down = runs(p["rows"])
        assert len(across) >= 3 and len(down) >= 3, p["id"]
        for kind, found in (("across", across), ("down", down)):
            clues = p[kind]
            assert sorted((c["row"], c["col"]) for c in clues) == sorted((r, c) for r, c, _ in found), (p["id"], kind)
            for clue in clues:
                assert isinstance(clue["text"], str) and clue["text"].strip(), (p["id"], kind, clue["number"])


def test_clue_numbers_follow_reading_order_and_agree_across_and_down():
    for p in PUZZLES:
        starts = sorted({(c["row"], c["col"]) for kind in ("across", "down") for c in p[kind]})
        number_of = {cell: i + 1 for i, cell in enumerate(starts)}
        for kind in ("across", "down"):
            for clue in p[kind]:
                assert clue["number"] == number_of[(clue["row"], clue["col"])], (p["id"], kind, clue)


def test_answers_are_real_words_and_never_repeat_within_a_puzzle():
    for p in PUZZLES:
        across, down = runs(p["rows"])
        answers = [w for _, _, w in across + down]
        assert len(set(answers)) == len(answers), p["id"]
        for word in answers:
            assert word in DICTIONARY, (p["id"], word)


def test_no_clue_contains_its_own_answer_or_another_answer_of_the_puzzle():
    for p in PUZZLES:
        across, down = runs(p["rows"])
        answers = {(kind, r, c): w for kind, found in (("across", across), ("down", down)) for r, c, w in found}
        for kind in ("across", "down"):
            for clue in p[kind]:
                text = clue["text"].lower().replace(",", " ")
                for (k, r, c), word in answers.items():
                    if (k, r, c) == (kind, clue["row"], clue["col"]):
                        assert word[:4].lower() not in text, (p["id"], word, clue["text"])
                    else:
                        assert word.lower() not in text.split(), (p["id"], word, clue["text"])


# ---- the rules ----

SAMPLE = cw.puzzle_from_dict(
    {
        "id": "sample",
        "rows": ["PLANT", "A#L#A", "IRONS", "N#N#T", "THEME"],
        "across": [
            {"number": 1, "row": 0, "col": 0, "text": "Grows in soil"},
            {"number": 4, "row": 2, "col": 0, "text": "Presses clothes"},
            {"number": 5, "row": 4, "col": 0, "text": "Main subject"},
        ],
        "down": [
            {"number": 1, "row": 0, "col": 0, "text": "Wall colour"},
            {"number": 2, "row": 0, "col": 2, "text": "On your own"},
            {"number": 3, "row": 0, "col": 4, "text": "Flavour sense"},
        ],
    }
)
SOLUTION = "PLANTA#L#AIRONSN#N#TTHEME"


def test_the_puzzle_of_a_day_follows_the_day_number_round_and_round():  # TC-004
    size = len(cw.bank())
    assert cw.puzzle_for(20000).id != cw.puzzle_for(20001).id
    assert cw.puzzle_for(20000).id == cw.puzzle_for(20000 + size).id
    assert [cw.puzzle_for(d).id for d in range(size)] == [p.id for p in cw.bank()]


def test_the_public_view_has_the_shape_and_clues_but_no_answers():
    view = cw.public_view(SAMPLE)
    assert view["layout"] == "....." "." "#" "." "#" "." "....." "." "#" "." "#" "." "....."
    assert view["across"][0] == {"number": 1, "row": 0, "col": 0, "length": 5, "text": "Grows in soil"}
    assert "PLANT" not in json.dumps(view) and "THEME" not in json.dumps(view)


def test_blank_has_blocks_and_empty_cells():
    assert cw.blank(SAMPLE) == cw.public_view(SAMPLE)["layout"]


def test_wrong_cells_lists_only_filled_wrong_letters():  # TC-011
    letters = list(cw.blank(SAMPLE))
    letters[0], letters[1], letters[2] = "P", "X", "A"  # P and A right, X wrong
    letters[12] = "Z"  # row 2 col 2: wrong
    assert cw.wrong_cells(SAMPLE, "".join(letters)) == [1, 12]
    assert cw.wrong_cells(SAMPLE, cw.blank(SAMPLE)) == []


def test_only_the_exact_solution_is_solved():
    assert cw.is_solved(SAMPLE, SOLUTION)
    assert not cw.is_solved(SAMPLE, SOLUTION.replace("T", ".", 1))


@pytest.mark.parametrize(
    "letters",
    ["", "." * 24, "." * 26, None, "PLANTA1L#A" + "." * 15, "PLANTAXL#A" + "." * 15],  # short, long, missing, a digit, a letter on a block
)
def test_bad_letters_are_refused(letters):  # TC-008 (rules)
    with pytest.raises(ValueError):
        cw.validate_letters(SAMPLE, letters)


def test_good_letters_are_upper_cased():
    assert cw.validate_letters(SAMPLE, "plant" + cw.blank(SAMPLE)[5:]) == "PLANT" + cw.blank(SAMPLE)[5:]


def test_reveal_letter_fills_one_cell_and_reports_it():  # TC-014 (rules)
    letters, changed = cw.reveal_letter(SAMPLE, cw.blank(SAMPLE), 2)
    assert letters[2] == "A" and changed == [2]
    again, changed_again = cw.reveal_letter(SAMPLE, letters, 2)  # already right: nothing changes, so nothing is spent
    assert again == letters and changed_again == []


def test_reveal_letter_replaces_a_wrong_letter():
    letters = "X" + cw.blank(SAMPLE)[1:]
    out, changed = cw.reveal_letter(SAMPLE, letters, 0)
    assert out[0] == "P" and changed == [0]


@pytest.mark.parametrize("cell", [-1, 25, 6, "3", True])  # 6 is a block (row 1, col 1)
def test_reveal_letter_refuses_blocks_and_bad_cells(cell):  # TC-018 (rules)
    with pytest.raises(ValueError):
        cw.reveal_letter(SAMPLE, cw.blank(SAMPLE), cell)


def test_reveal_word_fills_the_whole_word_and_keeps_crossing_letters():  # TC-015 (rules)
    start, _ = cw.reveal_letter(SAMPLE, cw.blank(SAMPLE), 0)  # P of PLANT and PAINT
    letters, changed = cw.reveal_word(SAMPLE, start, "across", 1)
    assert letters[:5] == "PLANT" and changed == [1, 2, 3, 4]
    down, changed_down = cw.reveal_word(SAMPLE, letters, "down", 1)  # PAINT: P is already there
    assert [down[i] for i in (0, 5, 10, 15, 20)] == list("PAINT") and changed_down == [5, 10, 15, 20]


def test_reveal_word_refuses_an_unknown_word():
    with pytest.raises(ValueError):
        cw.reveal_word(SAMPLE, cw.blank(SAMPLE), "down", 9)


def test_reveal_all_gives_the_solution():
    letters, changed = cw.reveal_all(SAMPLE, cw.blank(SAMPLE))
    assert letters == SOLUTION and len(changed) == 21  # 25 cells minus 4 blocks
