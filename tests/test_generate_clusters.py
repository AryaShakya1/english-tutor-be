"""scripts/generate_clusters.py with a fake drafter and temp files. No network, no API key (TC-C06 to TC-C11)."""
import json
import logging
import tomllib
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.cluster_checks import check_clusters
from app.domain.words import load_clusters
from scripts import generate_clusters as gc
from scripts.cluster_drafter import AnthropicDrafter, DraftError, DraftRequest, MissingApiKey
from tests.domain.factories import RELATIONS, entry_json
from app.domain.words import WordEntry

ROOT = Path(__file__).resolve().parent.parent


def W(i: int) -> str:
    """The i-th made-up five-letter word: q, three letters that count up, z. Unique and valid for i < 17576."""
    return f"q{chr(97 + i // 676 % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i % 26)}z"


def cluster_dict(daily: str, others: list[str]) -> dict:
    return {
        "theme": "A themed set of words",
        "daily": entry_json(daily),
        "related": [{**entry_json(w), "relation": "same topic", "note": f"Goes with {daily}."} for w in others],
    }


class FakeDrafter:
    """Hands out clusters made of fresh words. `bad_calls` lists the call numbers (from 1) that return a duplicate word."""

    def __init__(self, bad_calls=(), always_bad=False):
        self.n = 0
        self.calls: list[DraftRequest] = []
        self.group_calls: list[tuple] = []
        self.bad_calls, self.always_bad = set(bad_calls), always_bad
        self.group_answers: list[dict] = []

    def draft(self, request: DraftRequest) -> dict:
        self.calls.append(request)
        call = len(self.calls)
        if self.always_bad or call in self.bad_calls:
            taken = sorted(request.used_words)[:1] or ["adapt"]
            return cluster_dict(taken[0], [W(900 + call)] )  # reuses a taken word (or is too short on an empty set)
        first = self.n
        self.n += 5
        if request.seed is not None:
            seed = request.seed
            return {**cluster_dict(seed.word, [W(first + k) for k in range(1, 5)]), "daily": entry_json(seed.word) | {"meaning": "ignored"}}
        return cluster_dict(W(first), [W(first + k) for k in range(1, 5)])

    def group(self, entries, relation_types, failures=()):
        self.group_calls.append((tuple(e.word for e in entries), tuple(failures)))
        return self.group_answers.pop(0)


def setup(tmp_path, existing_clusters=1):
    """clusters.json with `existing_clusters` clusters, its dictionary (all their words), and paths for the rest."""
    words = [W(1000 + k) for k in range(5 * existing_clusters)]
    clusters = [cluster_dict(words[5 * i], words[5 * i + 1 : 5 * i + 5]) | {"id": f"c{i + 1:03d}"} for i in range(existing_clusters)]
    paths = {
        "clusters": tmp_path / "clusters.json",
        "draft": tmp_path / "clusters.draft.json",
        "review": tmp_path / "clusters.review.md",
        "dictionary": tmp_path / "dictionary.txt",
        "legacy": tmp_path / "words.json",
    }
    paths["clusters"].write_text(json.dumps({"startDate": "2026-12-01", "relationTypes": list(RELATIONS), "clusters": clusters}), encoding="utf-8")
    paths["dictionary"].write_text("\n".join(sorted(words)) + "\n", encoding="utf-8")
    return paths


def argv(paths, *extra):
    flags = []
    for key, value in paths.items():
        flags += [f"--{key}", str(value)]
    return [*flags, *extra]


def snapshot(paths):
    return {k: p.read_bytes() for k, p in paths.items() if k in ("clusters", "dictionary") and p.exists()}


# ---------------------------------------------------------------- drafting


def test_a_bad_cluster_is_retried_with_the_failures_fed_back(tmp_path):  # TC-C06
    paths = setup(tmp_path)
    fake = FakeDrafter(bad_calls={1})
    existing = load_clusters(paths["clusters"])
    out = gc.draft_clusters(fake, count=1, existing=existing.clusters, dictionary=gc.read_dictionary(paths["dictionary"]), relation_types=RELATIONS)
    assert len(fake.calls) == 2
    assert fake.calls[0].failures == ()
    assert any("already used" in f or "not exactly 5" in f for f in fake.calls[1].failures)
    assert len(out.clusters) == 1 and out.dropped == 0
    assert out.retried == {out.clusters[0].id}


def test_a_cluster_that_keeps_failing_is_dropped_not_padded(tmp_path):  # TC-C07
    paths = setup(tmp_path)
    fake = FakeDrafter(always_bad=True)
    existing = load_clusters(paths["clusters"])
    out = gc.draft_clusters(fake, count=3, existing=existing.clusters, dictionary=gc.read_dictionary(paths["dictionary"]), relation_types=RELATIONS)
    assert len(fake.calls) == 3 * gc.MAX_ATTEMPTS
    assert out.clusters == [] and out.dropped == 3
    assert len(out.problems) >= 3


def test_the_command_exits_non_zero_when_clusters_were_dropped(tmp_path, capsys):  # TC-C07
    paths = setup(tmp_path)
    assert gc.main(argv(paths, "--count", "2"), drafter=FakeDrafter(always_bad=True)) == 1
    assert "dropped" in capsys.readouterr().err


def test_drafting_writes_only_the_draft_and_the_review_sheet(tmp_path):  # TC-C08
    paths = setup(tmp_path)
    before = snapshot(paths)
    assert gc.main(argv(paths, "--count", "20"), drafter=FakeDrafter(bad_calls={4})) == 0
    assert snapshot(paths) == before  # clusters.json and dictionary.txt are byte-identical
    draft = load_clusters(paths["draft"])
    assert len(draft.clusters) == 20
    assert [c.id for c in draft.clusters][:2] == ["c002", "c003"]  # numbering continues after the existing cluster
    used = {w for c in load_clusters(paths["clusters"]).clusters for w in gc._words(c)}
    assert not used & {w for c in draft.clusters for w in gc._words(c)}
    sheet = paths["review"].read_text(encoding="utf-8")
    listed = [line for line in sheet.splitlines() if line.startswith("## ")]
    assert len(listed) == 3  # clusters 0 and 10 of the draft (1 in 10) plus the one retried cluster
    assert sum("(retried)" in line for line in listed) == 1
    assert check_clusters(load_clusters(paths["draft"]).clusters, {w for c in draft.clusters for w in gc._words(c)}, RELATIONS) == []


def test_drafting_needs_a_count_a_regroup_or_an_accept(tmp_path, capsys):  # TC-C08
    paths = setup(tmp_path)
    assert gc.main(argv(paths), drafter=FakeDrafter()) == 1
    assert "--count" in capsys.readouterr().err


# ---------------------------------------------------------------- accepting


def draft_file(paths, clusters):
    gc.write_draft(paths["draft"], load_clusters(paths["clusters"]).start_date, RELATIONS, clusters)


def new_clusters(paths, n):
    existing = load_clusters(paths["clusters"]).clusters
    return gc.draft_clusters(FakeDrafter(), count=n, existing=existing, dictionary=gc.read_dictionary(paths["dictionary"]), relation_types=RELATIONS).clusters


def test_accept_appends_in_order_and_extends_the_dictionary(tmp_path):  # TC-C09
    paths = setup(tmp_path)
    old = load_clusters(paths["clusters"]).clusters
    fresh = new_clusters(paths, 2)
    draft_file(paths, fresh)
    assert gc.main(argv(paths, "--accept")) == 0
    after = load_clusters(paths["clusters"])
    assert [c.id for c in after.clusters] == ["c001", "c002", "c003"]
    assert after.clusters[0] == old[0]  # earlier days are untouched
    assert after.start_date.isoformat() == "2026-12-01"
    words = paths["dictionary"].read_text(encoding="utf-8").split()
    assert words == sorted(set(words))  # sorted, no duplicates
    assert {w for c in fresh for w in gc._words(c)} <= set(words)
    assert check_clusters(after.clusters, set(words), RELATIONS) == []


def test_accept_refuses_an_invalid_draft_and_writes_nothing(tmp_path, capsys):  # TC-C09
    paths = setup(tmp_path)
    fresh = new_clusters(paths, 1)
    taken = load_clusters(paths["clusters"]).clusters[0].daily.word
    bad = [gc.replace(fresh[0], daily=gc.replace(fresh[0].daily, word=taken))]
    draft_file(paths, bad)
    before = snapshot(paths)
    assert gc.main(argv(paths, "--accept")) == 1
    assert snapshot(paths) == before
    assert "already used" in capsys.readouterr().err


def test_accepting_the_same_draft_twice_is_refused(tmp_path):  # TC-C09
    paths = setup(tmp_path)
    draft_file(paths, new_clusters(paths, 1))
    assert gc.main(argv(paths, "--accept")) == 0
    before = snapshot(paths)
    assert gc.main(argv(paths, "--accept")) == 1
    assert snapshot(paths) == before


# ---------------------------------------------------------------- regrouping the existing words


def legacy_words(n):
    return [{**entry_json(W(2000 + i))} for i in range(n)]


def test_regroup_keeps_every_old_entry_and_places_every_old_word(tmp_path):  # TC-C10
    paths = setup(tmp_path)
    paths["clusters"].unlink()  # regroup creates the file
    legacy = legacy_words(11)
    paths["legacy"].write_text(json.dumps(legacy), encoding="utf-8")
    words = [e["word"] for e in legacy]
    answer = {
        "clusters": [
            {"theme": "One", "daily": words[0], "related": [{"word": w, "relation": "synonym", "note": "n"} for w in words[1:5]]},
            {"theme": "Two", "daily": words[5], "related": [{"word": w, "relation": "antonym", "note": "n"} for w in words[6:10]]},
        ],
        "leftover": [words[10]],
    }
    fake = FakeDrafter()
    fake.group_answers = [answer]
    paths["dictionary"].write_text("\n".join(sorted(words)) + "\n", encoding="utf-8")
    assert gc.main(argv(paths, "--regroup", "--start-date", "2026-12-01"), drafter=fake) == 0
    draft = load_clusters(paths["draft"])
    assert len(draft.clusters) == 3  # two groups of five plus the cluster seeded by the leftover word
    placed = [w for c in draft.clusters for w in gc._words(c)]
    for w in words:
        assert placed.count(w) == 1
    by_word = {e["word"]: e for e in legacy}
    for c in draft.clusters:
        for e in [c.daily, *(r.entry for r in c.related)]:
            if e.word in by_word:  # the old entries are unchanged, field for field
                assert e == WordEntry(**{**by_word[e.word], "synonyms": tuple(by_word[e.word]["synonyms"])})
    seeded = draft.clusters[2]
    assert seeded.daily.word == words[10] and len(seeded.related) == 4
    assert not {r.entry.word for r in seeded.related} & set(words)  # four new words
    assert gc.main(argv(paths, "--accept")) == 0  # accepting creates clusters.json
    assert load_clusters(paths["clusters"]).start_date.isoformat() == "2026-12-01"


def test_regroup_retries_a_grouping_that_misses_or_repeats_a_word(tmp_path):  # TC-C10
    legacy = [WordEntry(**{**e, "synonyms": tuple(e["synonyms"])}) for e in legacy_words(5)]
    words = [e.word for e in legacy]
    good = {"clusters": [{"theme": "T", "daily": words[0], "related": [{"word": w, "relation": "synonym", "note": "n"} for w in words[1:]]}], "leftover": []}
    missing = {"clusters": [{"theme": "T", "daily": words[0], "related": [{"word": w, "relation": "synonym", "note": "n"} for w in words[1:4]]}], "leftover": []}
    repeated = {"clusters": [{"theme": "T", "daily": words[0], "related": [{"word": words[0], "relation": "synonym", "note": "n"}]}], "leftover": []}
    fake = FakeDrafter()
    fake.group_answers = [missing, repeated, good]
    out = gc.regroup(fake, legacy, dictionary=set(words), relation_types=RELATIONS)
    assert len(fake.group_calls) == 3
    assert any("not placed" in f for f in fake.group_calls[1][1])
    assert any("placed 2 times" in f or "not placed" in f for f in fake.group_calls[2][1])
    assert len(out.clusters) == 1 and out.dropped == 0


def test_regroup_gives_up_after_three_bad_groupings(tmp_path, capsys):  # TC-C10
    paths = setup(tmp_path)
    paths["clusters"].unlink()
    legacy = legacy_words(5)
    paths["legacy"].write_text(json.dumps(legacy), encoding="utf-8")
    fake = FakeDrafter()
    fake.group_answers = [{"clusters": [], "leftover": []}] * 3
    assert gc.main(argv(paths, "--regroup", "--start-date", "2026-12-01"), drafter=fake) == 1
    assert not paths["draft"].exists()
    assert "not placed" in capsys.readouterr().err


# ---------------------------------------------------------------- the key stays out of everything deployed


def test_the_key_is_read_from_the_environment_only_and_never_shown(monkeypatch, caplog, capsys):  # TC-C11
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(MissingApiKey) as missing:
        AnthropicDrafter()
    assert "ANTHROPIC_API_KEY" in str(missing.value) and "sk-" not in str(missing.value)

    secret = "sk-test-123-secret"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)

    class Exploding:
        class messages:  # noqa: N801
            @staticmethod
            def create(**kw):
                raise RuntimeError(f"401 for key {secret}")

    caplog.set_level(logging.DEBUG)
    drafter = AnthropicDrafter(client=Exploding())
    with pytest.raises(DraftError) as err:
        drafter.draft(DraftRequest(used_words=set(), relation_types=RELATIONS))
    shown = str(err.value) + repr(err.value) + caplog.text + capsys.readouterr().out + capsys.readouterr().err
    assert secret not in shown
    assert err.value.__cause__ is None and err.value.__suppress_context__  # the original (with the key) is not chained


def test_a_fake_model_answer_is_parsed_from_the_text(monkeypatch):  # TC-C11
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    class Reply:
        def __init__(self, text):
            self.content = [type("B", (), {"text": text})()]

    class Client:
        class messages:  # noqa: N801
            @staticmethod
            def create(**kw):
                assert kw["messages"][0]["role"] == "user" and "Never use any of these words" in kw["messages"][0]["content"]
                return Reply('Here you go: {"theme": "T", "daily": {}, "related": []} thanks')

    assert AnthropicDrafter(client=Client()).draft(DraftRequest(used_words={"adapt"}, relation_types=RELATIONS))["theme"] == "T"


def test_the_key_is_in_no_setting_and_no_deployed_file():  # TC-C11
    assert not [f for f in Settings.model_fields if "anthropic" in f.lower()]
    for name in (".env.example", "Dockerfile", "docker-compose.yml"):
        assert "anthropic" not in (ROOT / name).read_text(encoding="utf-8").lower(), name
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert any("anthropic" in d for d in pyproject["dependency-groups"]["content"])
    assert not any("anthropic" in d for d in pyproject["project"]["dependencies"])
    assert not any("anthropic" in d for d in pyproject["dependency-groups"]["dev"])
    assert "default-groups" not in pyproject.get("tool", {}).get("uv", {})  # the content group is never installed by default


def test_a_seeded_cluster_keeps_the_existing_daily_entry_whatever_the_model_sends(tmp_path):  # TC-C10
    seed = WordEntry(**{**entry_json(W(3000)), "synonyms": ("other",)})
    existing, dictionary = [], set()

    class Bare(FakeDrafter):
        def draft(self, request):
            raw = super().draft(request)
            return {**raw, "daily": {"word": request.seed.word}}  # the model sent only the word

    out = gc.draft_clusters(Bare(), count=0, existing=existing, dictionary=dictionary, relation_types=RELATIONS, seeds=[seed])
    assert out.dropped == 0 and out.clusters[0].daily == seed

    class Wrong(FakeDrafter):
        def draft(self, request):
            return {**super().draft(request), "daily": {"word": "wrong"}}

    out = gc.draft_clusters(Wrong(), count=0, existing=existing, dictionary=dictionary, relation_types=RELATIONS, seeds=[seed])
    assert out.dropped == 1 and out.clusters == []
