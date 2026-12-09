"""scripts/generate_audio.py with a fake synthesizer and a temp directory (TC-058)."""
from pathlib import Path

import pytest

from app.domain.words import WORDS
from app.services.speech import CLIPS, SpeechError
from scripts.generate_audio import clip_file, run


class Fake:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def synthesize(self, text, clip):
        self.calls.append((text, clip))
        err = self.fail.get((text, clip))
        if err:
            raise err
        return f"{clip}:{text}".encode()


def quiet(*_):
    pass


def test_every_clip_is_written_for_every_word(tmp_path):
    fake = Fake()
    assert run([], tmp_path, fake, sleep=quiet, log=quiet) == 0
    files = {p.name for p in tmp_path.iterdir()}
    assert files == {clip_file(w.word, c) for w in WORDS for c in CLIPS} and len(files) == len(WORDS) * 3
    adapt = next(w for w in WORDS if w.word == "adapt")
    assert (tmp_path / "adapt-word.mp3").read_bytes() == b"word:adapt"
    assert (tmp_path / "adapt-slow.mp3").read_bytes() == b"slow:adapt"
    assert (tmp_path / "adapt-example.mp3").read_bytes() == f"example:{adapt.example}".encode()


def test_existing_clips_are_skipped_unless_forced(tmp_path):
    (tmp_path / "merit-word.mp3").write_bytes(b"old")
    fake = Fake()
    assert run(["merit"], tmp_path, fake, sleep=quiet, log=quiet) == 0
    assert (tmp_path / "merit-word.mp3").read_bytes() == b"old"
    assert len(fake.calls) == 2  # slow and example only
    assert run(["merit"], tmp_path, fake, sleep=quiet, log=quiet) == 0 and len(fake.calls) == 2  # nothing left
    assert run(["merit"], tmp_path, fake, force=True, sleep=quiet, log=quiet) == 0
    assert (tmp_path / "merit-word.mp3").read_bytes() == b"word:merit"


def test_only_the_named_words_are_generated(tmp_path):
    run(["merit", "vivid"], tmp_path, Fake(), sleep=quiet, log=quiet)
    assert {p.name.split("-")[0] for p in tmp_path.iterdir()} == {"merit", "vivid"}


def test_unknown_words_fail_before_anything_is_written(tmp_path):
    lines = []
    assert run(["merit", "hello"], tmp_path, Fake(), sleep=quiet, log=lines.append) == 1
    assert "hello" in lines[0] and list(tmp_path.iterdir()) == []


def test_transient_errors_are_retried_then_reported(tmp_path):
    sleeps = []
    flaky = Fake(fail={("merit", "word"): SpeechError("upstream", "HTTP 500", 500)})
    lines = []
    assert run(["merit"], tmp_path, flaky, sleep=sleeps.append, log=lines.append) == 1
    assert sleeps == [2, 4]  # 3 attempts, backing off between them
    assert not (tmp_path / "merit-word.mp3").exists() and (tmp_path / "merit-slow.mp3").exists()
    assert any("merit-word.mp3" in line for line in lines)


@pytest.mark.parametrize("status", [401, 402, 403])
def test_a_refused_key_stops_everything_without_retrying(tmp_path, status):
    refusing = Fake(fail={(t, c): SpeechError("upstream", "refused", status) for w in WORDS for c, t in [("word", w.word)]})
    lines = []
    assert run([], tmp_path, refusing, concurrency=1, sleep=quiet, log=lines.append) == 1
    assert len(refusing.calls) == 1  # no retries, nothing after the refusal
    assert any(f"HTTP {status}" in line for line in lines)


def test_the_default_output_is_the_frontend_audio_folder():
    import scripts.generate_audio as mod

    repo_root = Path(mod.__file__).resolve().parent.parent
    assert mod.DEFAULT_OUT == repo_root.parent / "english-tutor" / "public" / "audio"
