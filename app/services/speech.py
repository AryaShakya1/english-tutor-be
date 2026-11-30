"""Pronunciation audio from ElevenLabs text-to-speech. The API key stays on the server.

Only list words and their examples are ever spoken, so there are at most 3 clips per word.
Normally every clip is generated once with scripts/generate_audio.py and served as a static file by
the frontend; /api/speech (which uses this module) is the fallback for a clip not generated yet.
"""
import logging
import threading
from functools import lru_cache
from typing import Literal, Protocol
from urllib.parse import quote

import httpx

from app.config import Settings, get_settings

log = logging.getLogger("english_tutor")

API = "https://api.elevenlabs.io/v1/text-to-speech"
DEFAULT_VOICE = "JBFqnCBsd6RMkjVDRZzb"  # "George", a British English premade voice
DEFAULT_MODEL = "eleven_multilingual_v2"
TIMEOUT_S = 15.0

Clip = Literal["word", "slow", "example"]
CLIPS: tuple[Clip, ...] = ("word", "slow", "example")

# ElevenLabs speed: 1 is normal, lower is slower (0.7 is its documented minimum).
SPEED: dict[str, float] = {"word": 0.9, "slow": 0.7, "example": 0.95}


class SpeechError(Exception):
    def __init__(self, code: Literal["not-configured", "upstream"], message: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status  # ElevenLabs' HTTP status, when it answered


class Synthesizer(Protocol):
    def synthesize(self, text: str, clip: Clip) -> bytes:
        """MP3 audio of the text, or raises SpeechError."""
        ...


class ElevenLabsSynthesizer:
    """The real thing. Identical clips are kept in memory, and concurrent requests for one clip share a call."""

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self._settings = settings
        self._client = client or httpx.Client(timeout=TIMEOUT_S)
        self._cache: dict[str, bytes] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def generate(self, text: str, clip: Clip) -> bytes:
        """One uncached request."""
        key = self._settings.elevenlabs_api_key
        if not key:
            raise SpeechError("not-configured", "ELEVENLABS_API_KEY is not set.")
        voice = self._settings.elevenlabs_voice_id or DEFAULT_VOICE
        try:
            res = self._client.post(
                f"{API}/{quote(voice, safe='')}",
                params={"output_format": "mp3_44100_128"},
                headers={"xi-api-key": key, "Accept": "audio/mpeg"},
                json={
                    "text": text,
                    "model_id": self._settings.elevenlabs_model_id or DEFAULT_MODEL,
                    "voice_settings": {"stability": 0.6, "similarity_boost": 0.75, "speed": SPEED[clip]},
                },
            )
        except httpx.HTTPError as e:
            raise SpeechError("upstream", f"ElevenLabs request failed: {type(e).__name__}.") from e
        if res.status_code != 200:
            # The body can echo request details; log the status only.
            log.error("ElevenLabs text-to-speech failed: HTTP %s", res.status_code)
            raise SpeechError("upstream", f"ElevenLabs returned HTTP {res.status_code}.", res.status_code)
        return res.content

    def synthesize(self, text: str, clip: Clip) -> bytes:
        """Cached. Failures are not cached, so the next request tries again."""
        cache_key = f"{clip}:{text}"
        with self._guard:
            lock = self._locks.setdefault(cache_key, threading.Lock())
        with lock:
            if cache_key not in self._cache:
                self._cache[cache_key] = self.generate(text, clip)
            return self._cache[cache_key]


@lru_cache
def get_synthesizer() -> Synthesizer:
    """FastAPI dependency; tests override it with a fake."""
    return ElevenLabsSynthesizer(get_settings())
