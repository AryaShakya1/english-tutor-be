"""The model behind scripts/generate_clusters.py, kept behind a Protocol so tests use a fake (no network, no key).

ANTHROPIC_API_KEY is read from the shell environment only, right here. It is not a setting of the app, not in any
env example, not in the Docker image, and it is never printed, logged or put in an error message.
"""
import json
import os
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.domain.words import WordEntry

KEY_ENV = "ANTHROPIC_API_KEY"
DEFAULT_MODEL = "claude-opus-5-5"
MAX_TOKENS = 8000


class DraftError(Exception):
    """A model call or its answer could not be used. Counts as a failed attempt; never carries the API key."""


class MissingApiKey(DraftError):
    pass


@dataclass(frozen=True)
class DraftRequest:
    used_words: Collection[str]  # every word already in a cluster: the model must not reuse any
    relation_types: Sequence[str]
    failures: Sequence[str] = ()  # what was wrong with the previous attempt
    seed: WordEntry | None = None  # complete a cluster around this existing word, which becomes its daily word


class ClusterDrafter(Protocol):
    def draft(self, request: DraftRequest) -> dict[str, Any]:
        """One cluster in the JSON shape of clusters.json (id may be left out)."""
        ...

    def group(self, entries: Sequence[WordEntry], relation_types: Sequence[str], failures: Sequence[str] = ()) -> dict[str, Any]:
        """Groups existing words into clusters of five: {"clusters": [{theme, daily, related: [{word, relation, note}]}], "leftover": [word]}."""
        ...


_SYSTEM = """You write vocabulary entries for Daily Word, a 5-letter word game for English learners preparing for IELTS \
Speaking and visa interviews. A cluster is one day's set: a daily word and four related practice words that share a theme.

Rules for every word:
- exactly 5 lowercase letters a to z, a real English word a learner can use in speech; never offensive, never a proper noun;
- "syllables": the word split with the middle dot, like a·dapt;
- "ipa": British IPA between slashes, like /əˈdæpt/;
- "pos": noun, verb, adjective or adverb;
- "meaning": one plain sentence, no longer than 14 words, that does not contain the word itself;
- "example": one natural first-person sentence about study, work, travel or a visa interview, using the word or an inflected form (adapt, adapted);
- "synonyms": one to three plain words.
Rules for a cluster: "theme" is two to five words and does not contain the daily word. For every related word, the \
"meaning", "example" and "synonyms" must not contain the daily word or any form of it (a learner can play a related word \
before the daily word, so these would give the daily answer away); only the "note" may name the daily word.
Each related word has "relation", one of the allowed types, and "note": one \
short sentence explaining how it relates to the daily word (it may name the daily word).
Answer with a single JSON object and nothing else."""

_SHAPE = """{"theme": "...", "daily": {word, syllables, ipa, pos, meaning, example, synonyms}, \
"related": [{word, syllables, ipa, pos, meaning, example, synonyms, relation, note}, ... four items]}"""


def _failures_text(failures: Sequence[str]) -> str:
    if not failures:
        return ""
    return "\nYour previous attempt was rejected. Fix every one of these:\n- " + "\n- ".join(failures) + "\n"


def draft_prompt(request: DraftRequest) -> str:
    used = ", ".join(sorted(request.used_words)) or "(none yet)"
    seed = ""
    if request.seed is not None:
        s = request.seed
        seed = (
            f'\nThe daily word is fixed: "{s.word}" ({s.pos}: {s.meaning}). Use exactly this word as "daily" and write four new '
            f"related words around it.\n"
        )
    return (
        f"Write one new cluster as JSON in this shape:\n{_SHAPE}\n{seed}"
        f"Allowed relation types: {', '.join(request.relation_types)}.\n"
        f"Never use any of these words, they are taken: {used}.\n{_failures_text(request.failures)}"
    )


def group_prompt(entries: Sequence[WordEntry], relation_types: Sequence[str], failures: Sequence[str]) -> str:
    lines = "\n".join(f"- {e.word} ({e.pos}): {e.meaning}" for e in entries)
    return (
        "Group these existing words into as many clusters of exactly five words as possible, by theme. In each cluster pick "
        'one as "daily" and the other four as "related", each with a "relation" and a one-sentence "note". Use every word '
        'once. Words that cannot be placed go in "leftover".\n'
        f"Allowed relation types: {', '.join(relation_types)}.\n"
        'Answer with {"clusters": [{"theme": "...", "daily": "word", "related": [{"word": "...", "relation": "...", '
        '"note": "..."}]}], "leftover": ["word"]}.\n'
        f"Words:\n{lines}\n{_failures_text(failures)}"
    )


def parse_json_object(text: str) -> dict[str, Any]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise DraftError("The model's answer had no JSON object.")
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        raise DraftError("The model's answer was not valid JSON.") from None
    if not isinstance(value, dict):
        raise DraftError("The model's answer was not a JSON object.")
    return value


class AnthropicDrafter:
    """The real drafter. `client` is for tests; otherwise the SDK client is built on first use from the environment key."""

    def __init__(self, model: str = DEFAULT_MODEL, client: Any = None):
        self._model = model
        self._client = client
        if client is None and not os.environ.get(KEY_ENV):
            raise MissingApiKey(f"{KEY_ENV} is not set. Export it in your shell for this run (it is never read from .env).")

    def _sdk(self) -> Any:
        if self._client is None:
            try:
                import anthropic
            except ImportError:
                raise DraftError("The anthropic package is missing. Run with: uv run --group content ...") from None
            self._client = anthropic.Anthropic(api_key=os.environ[KEY_ENV])
        return self._client

    def _ask(self, prompt: str) -> dict[str, Any]:
        try:
            reply = self._sdk().messages.create(
                model=self._model, max_tokens=MAX_TOKENS, system=_SYSTEM, messages=[{"role": "user", "content": prompt}]
            )
            text = "".join(getattr(b, "text", "") for b in reply.content)
        except DraftError:
            raise
        except Exception as e:  # noqa: BLE001 - the SDK's errors can echo request details; report only the type
            raise DraftError(f"The model call failed ({type(e).__name__}).") from None
        return parse_json_object(text)

    def draft(self, request: DraftRequest) -> dict[str, Any]:
        return self._ask(draft_prompt(request))

    def group(self, entries: Sequence[WordEntry], relation_types: Sequence[str], failures: Sequence[str] = ()) -> dict[str, Any]:
        return self._ask(group_prompt(entries, relation_types, failures))
