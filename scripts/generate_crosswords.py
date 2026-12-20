"""Build `app/data/crosswords.json`, the bank of daily 5x5 mini crosswords, from the cluster words and their meanings.

Run once (and again only to grow the bank): `python -m scripts.generate_crosswords`. The output is committed and reviewed by
hand; the app never runs this. Every puzzle uses the same layout, with blocks at (1,1), (1,3), (3,1) and (3,3):

    1 . 2 . 3        across: 1 (row 0), 4 (row 2), 5 (row 4)
    . # . # .        down:   1 (col 0), 2 (col 2), 3 (col 4)
    4 . . . .
    . # . # .
    5 . . . .

Each clue is the word's meaning from the clusters file. A grid is skipped when a meaning gives its own answer away, or names another answer in the same puzzle.
"""
import collections
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "app" / "data"
OUT = DATA / "crosswords.json"
COUNT = 32  # puzzles in the bank
MAX_USES = 3  # times one word may appear across the whole bank

# (number, row, col) of each clue in the fixed layout
ACROSS = [(1, 0, 0), (4, 2, 0), (5, 4, 0)]
DOWN = [(1, 0, 0), (2, 0, 2), (3, 0, 4)]


def load_words() -> dict[str, str]:
    clusters = json.loads((DATA / "clusters.json").read_text())["clusters"]
    words: dict[str, str] = {}
    for cluster in clusters:
        for entry in [cluster["daily"], *cluster["related"]]:
            word = entry["word"]
            if len(word) == 5 and word.isalpha():
                words[word.upper()] = entry["meaning"]
    return words


def gives_away(word: str, meaning: str) -> bool:
    """True when the meaning contains the word or its first four letters (adapt / adapted)."""
    return word[:4].lower() in meaning.lower()


def names_another_answer(six: tuple[str, ...], words: dict[str, str]) -> bool:
    """True when one clue in the puzzle contains another answer of the same puzzle as a word (BOARD's "...bus or train" and TRAIN)."""
    return any(other.lower() in words[w].lower().replace(",", " ").split() for w in six for other in six if other != w)


def grids(words: dict[str, str]):
    """Every grid of six different words: across rows 0, 2, 4 and down columns 0, 2, 4 share their crossing letters."""
    names = sorted(words)
    by3 = collections.defaultdict(list)
    by2 = collections.defaultdict(list)
    for w in names:
        by3[(w[0], w[2], w[4])].append(w)
        by2[(w[0], w[2])].append(w)
    for a1 in names:
        for a2 in names:
            if a2 == a1 or not all(by2.get((a1[k], a2[k])) for k in (0, 2, 4)):
                continue
            for a3 in names:
                if a3 in (a1, a2):
                    continue
                columns = [by3.get((a1[k], a2[k], a3[k]), []) for k in (0, 2, 4)]
                if not all(columns):
                    continue
                for d1 in columns[0]:
                    for d2 in columns[1]:
                        for d3 in columns[2]:
                            six = (a1, a2, a3, d1, d2, d3)
                            if len(set(six)) == 6:
                                yield six


def rows_of(a1: str, a2: str, a3: str, d1: str, d2: str, d3: str) -> list[str]:
    return [a1, f"{d1[1]}#{d2[1]}#{d3[1]}", a2, f"{d1[3]}#{d2[3]}#{d3[3]}", a3]


def clue_text(meaning: str) -> str:
    return meaning[0].upper() + meaning[1:].rstrip(".")


def main() -> None:
    words = load_words()
    usable = [g for g in grids(words) if not any(gives_away(w, words[w]) for w in g) and not names_another_answer(g, words)]
    uses: collections.Counter = collections.Counter()
    chosen = []
    while len(chosen) < COUNT:
        fits = [g for g in usable if g not in chosen and all(uses[w] < MAX_USES for w in g)]
        if not fits:
            raise SystemExit(f"Only {len(chosen)} puzzles fit; allow more word reuse or a bigger word list.")
        best = min(fits, key=lambda g: (sum(uses[w] for w in g), g))  # least-used words first, then alphabetical
        chosen.append(best)
        uses.update(best)
    puzzles = []
    for i, g in enumerate(chosen, 1):
        a1, a2, a3, d1, d2, d3 = g
        puzzles.append(
            {
                "id": f"cw{i:03d}",
                "rows": rows_of(*g),
                "across": [{"number": n, "row": r, "col": c, "text": clue_text(words[w])} for (n, r, c), w in zip(ACROSS, (a1, a2, a3))],
                "down": [{"number": n, "row": r, "col": c, "text": clue_text(words[w])} for (n, r, c), w in zip(DOWN, (d1, d2, d3))],
            }
        )
    OUT.write_text(json.dumps({"puzzles": puzzles}, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(puzzles)} puzzles to {OUT}")


if __name__ == "__main__":
    main()
