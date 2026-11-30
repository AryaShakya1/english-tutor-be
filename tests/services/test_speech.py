"""The ElevenLabs client against a fake HTTP transport: request shape, cache, failures."""
import json
import logging
import threading

import httpx
import pytest

from app.config import Settings
from app.services.speech import DEFAULT_MODEL, DEFAULT_VOICE, ElevenLabsSynthesizer, SpeechError


def synth(handler, **settings) -> ElevenLabsSynthesizer:
    cfg = Settings(_env_file=None, **settings)  # never read a developer's real .env in tests
    return ElevenLabsSynthesizer(cfg, httpx.Client(transport=httpx.MockTransport(handler)))


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"\x01\x02\x03", headers={"Content-Type": "audio/mpeg"})


def test_request_uses_the_key_default_voice_model_and_clip_speed():
    seen: list[httpx.Request] = []

    def handler(req):
        seen.append(req)
        return ok(req)

    assert synth(handler, elevenlabs_api_key="test-key").synthesize("A sentence.", "slow") == b"\x01\x02\x03"
    req = seen[0]
    assert str(req.url) == f"https://api.elevenlabs.io/v1/text-to-speech/{DEFAULT_VOICE}?output_format=mp3_44100_128"
    assert req.headers["xi-api-key"] == "test-key" and req.headers["accept"] == "audio/mpeg"
    body = json.loads(req.content)
    assert body["text"] == "A sentence." and body["model_id"] == DEFAULT_MODEL
    assert body["voice_settings"] == {"stability": 0.6, "similarity_boost": 0.75, "speed": 0.7}


def test_voice_and_model_can_be_overridden():
    seen: list[httpx.Request] = []
    synth(lambda r: (seen.append(r), ok(r))[1], elevenlabs_api_key="k", elevenlabs_voice_id="voice 1", elevenlabs_model_id="m2").synthesize(
        "x", "word"
    )
    assert "/text-to-speech/voice%201?" in str(seen[0].url)
    assert json.loads(seen[0].content)["model_id"] == "m2"


def test_without_a_key_nothing_is_sent():
    calls = []
    s = synth(lambda r: (calls.append(r), ok(r))[1], elevenlabs_api_key="")
    with pytest.raises(SpeechError) as e:
        s.synthesize("x", "word")
    assert e.value.code == "not-configured" and calls == []


def test_a_clip_is_cached_and_failures_are_not(caplog):
    calls = []
    responses = iter([httpx.Response(401, text="secret details"), httpx.Response(200, content=b"mp3")])

    def handler(req):
        calls.append(req)
        return next(responses)

    s = synth(handler, elevenlabs_api_key="k")
    with caplog.at_level(logging.ERROR, logger="english_tutor"):
        with pytest.raises(SpeechError) as e:
            s.synthesize("x", "word")
    assert e.value.code == "upstream" and e.value.status == 401
    assert "secret details" not in caplog.text and "HTTP 401" in caplog.text  # status logged, body not
    assert s.synthesize("x", "word") == b"mp3"  # retried after the failure
    assert s.synthesize("x", "word") == b"mp3"  # now served from memory
    assert len(calls) == 2


def test_network_errors_and_timeouts_are_upstream_errors():
    def boom(req):
        raise httpx.ConnectTimeout("slow", request=req)

    with pytest.raises(SpeechError) as e:
        synth(boom, elevenlabs_api_key="k").synthesize("x", "word")
    assert e.value.code == "upstream" and e.value.status is None


def test_concurrent_requests_for_one_clip_share_one_upstream_call():
    calls, release = [], threading.Event()

    def handler(req):
        calls.append(req)
        release.wait(1)
        return ok(req)

    s = synth(handler, elevenlabs_api_key="k")
    results = []
    threads = [threading.Thread(target=lambda: results.append(s.synthesize("x", "word"))) for _ in range(4)]
    for t in threads:
        t.start()
    release.set()
    for t in threads:
        t.join()
    assert results == [b"\x01\x02\x03"] * 4 and len(calls) == 1
