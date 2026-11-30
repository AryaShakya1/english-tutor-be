"""Generates every pronunciation clip once with ElevenLabs and saves it as <word>-<clip>.mp3, so the
frontend serves static files and makes no ElevenLabs calls at runtime. 51 words x 3 clips.

Run from the english-tutor-be directory:

    uv run python -m scripts.generate_audio                  # only the clips that are missing
    uv run python -m scripts.generate_audio --force          # all clips again (after changing voice/model)
    uv run python -m scripts.generate_audio merit vivid      # just these words (add --force to redo them)
    uv run python -m scripts.generate_audio --out some/dir   # default: ../english-tutor/public/audio

Reads ELEVENLABS_API_KEY (and optional ELEVENLABS_VOICE_ID / ELEVENLABS_MODEL_ID) from .env or the
environment. Commit the frontend's public/audio afterwards.
"""
import argparse
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.config import get_settings
from app.domain.words import WORDS
from app.services.speech import CLIPS, ElevenLabsSynthesizer, SpeechError, Synthesizer

DEFAULT_OUT = Path(__file__).resolve().parent.parent.parent / "english-tutor" / "public" / "audio"
CONCURRENCY = 2  # stays under ElevenLabs' per-account concurrency limits
RETRIES = 3


def clip_file(word: str, clip: str) -> str:
    return f"{word}-{clip}.mp3"


def run(
    words: Sequence[str],
    out_dir: Path,
    synth: Synthesizer,
    *,
    force: bool = False,
    concurrency: int = CONCURRENCY,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    """Generates the missing clips. Returns the process exit code (0 when everything is saved)."""
    only = set(words)
    unknown = sorted(only - {w.word for w in WORDS})
    if unknown:
        log(f"Not in the word list: {', '.join(unknown)}")
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)

    chosen = [w for w in WORDS if not only or w.word in only]
    jobs = []
    for entry in chosen:
        for clip in CLIPS:
            path = out_dir / clip_file(entry.word, clip)
            if force or not path.exists():
                jobs.append((path, clip, entry.example if clip == "example" else entry.word))
    total = len(chosen) * len(CLIPS)
    if not jobs:
        log(f"All {total} clips are already in {out_dir}. Use --force to generate them again.")
        return 0
    log(f"Generating {len(jobs)} of {total} clips into {out_dir} ...")

    done = 0
    counter = threading.Lock()
    failed: list[str] = []
    stop: list[str] = []  # set on an error that retrying cannot fix (bad key, no credits)

    def work(job) -> None:
        nonlocal done
        path, clip, text = job
        for attempt in range(1, RETRIES + 1):
            if stop:
                return
            try:
                path.write_bytes(synth.synthesize(text, clip))
                with counter:
                    done += 1
                    log(f"[{done}/{len(jobs)}] {path.name}")
                return
            except SpeechError as e:
                if e.code == "not-configured":
                    stop.append("ELEVENLABS_API_KEY is not set. Add it to .env (see .env.example) and run again.")
                    return
                if e.status in (401, 402, 403):
                    stop.append(
                        f"ElevenLabs refused the request (HTTP {e.status}): check the API key, its "
                        "Text to Speech permission and your credits."
                    )
                    return
                if attempt == RETRIES:
                    failed.append(f"{path.name}: {e}")
                    return
                sleep(2 * 2 ** (attempt - 1))  # 2 s, 4 s: rate limits and blips usually clear

    with ThreadPoolExecutor(concurrency) as pool:
        list(pool.map(work, jobs))

    log(f"\nSaved {done} clips to {out_dir}.")
    if stop:
        log(stop[0])
    if failed:
        log("Failed (run again to retry only these):\n  " + "\n  ".join(failed))
    return 1 if (stop or failed) else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate pronunciation clips with ElevenLabs.")
    parser.add_argument("words", nargs="*", help="only these words (default: all)")
    parser.add_argument("--force", action="store_true", help="regenerate clips that already exist")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    args = parser.parse_args(argv)
    settings = get_settings()
    if not settings.elevenlabs_api_key:
        print("ELEVENLABS_API_KEY is not set. Add it to .env (see .env.example) and run again.", file=sys.stderr)
        return 1
    return run(args.words, args.out, ElevenLabsSynthesizer(settings), force=args.force)


if __name__ == "__main__":
    sys.exit(main())
