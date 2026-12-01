"""GET /api/speech?word=adapt&clip=word|slow|example -> MP3 from ElevenLabs.

Only list words and their example sentences can be spoken, so this cannot be used as a general
text-to-speech proxy on the project's ElevenLabs account. You must be signed in. The clips are the same for
everyone, so a browser may keep them, but a shared cache must not (see the Cache-Control below).
"""
import logging

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from app.api.deps import current_player
from app.config import get_settings
from app.domain.words import entry_for
from app.services.speech import CLIPS, SpeechError, Synthesizer, get_synthesizer

log = logging.getLogger("english_tutor")
router = APIRouter()


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": code, "message": message}, status_code=status)


@router.get("/api/speech", dependencies=[Depends(current_player)])
def speech(word: str | None = None, clip: str | None = None, synth: Synthesizer = Depends(get_synthesizer)):
    # Switched off with AUDIO_ENABLED=false: refuse before anything can reach (or be billed by) the speech service.
    if not get_settings().audio_enabled:
        return _error("not-configured", "Speech is switched off.", 503)
    entry = entry_for(word or "")
    if entry is None or clip not in CLIPS:
        return _error("bad-request", "Unknown word or clip.", 400)
    try:
        audio = synth.synthesize(entry.example if clip == "example" else entry.word, clip)  # type: ignore[arg-type]
    except SpeechError as e:
        if e.code == "not-configured":
            return _error("not-configured", "Speech is not set up.", 503)
        log.error("Speech failed: %s", e)
        return _error("upstream", "The speech service failed.", 502)
    return Response(
        audio,
        media_type="audio/mpeg",
        headers={
            # The same word always sounds the same, so the browser can keep it. `private`, because the route needs a
            # session: a CDN or proxy that kept a copy would hand it to people who are not signed in.
            "Cache-Control": "private, max-age=604800",
        },
    )
