"""GET /api/speech (TC-041, 042, 043, 044)."""
import httpx
import pytest

from app.config import Settings
from app.domain.words import WORDS
from app.services.speech import ElevenLabsSynthesizer, SpeechError, get_synthesizer

VIVID = next(w for w in WORDS if w.word == "vivid")


class FakeSynth:
    def __init__(self, audio: bytes = b"\x01\x02\x03", error: SpeechError | None = None):
        self.audio, self.error, self.calls = audio, error, []

    def synthesize(self, text, clip):
        self.calls.append((text, clip))
        if self.error:
            raise self.error
        return self.audio


@pytest.fixture
def use(client):
    def _use(synth):
        client.app.dependency_overrides[get_synthesizer] = lambda: synth
        return synth

    yield _use
    client.app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def signed_in_client(client, headers):
    """The speech route needs a session, so every call here is made as a signed-in user."""
    client.headers.update(headers)


def test_a_list_word_clip_is_served_and_cacheable_by_the_browser_only(client, use):  # TC-041
    fake = use(FakeSynth())
    res = client.get("/api/speech", params={"word": "vivid", "clip": "example"})
    assert res.status_code == 200 and res.content == b"\x01\x02\x03"
    assert res.headers["content-type"] == "audio/mpeg" and res.headers["content-length"] == "3"
    # The route needs a session, so a shared cache (CDN, proxy) must not keep or serve it.
    assert res.headers["cache-control"] == "private, max-age=604800"
    assert fake.calls == [(VIVID.example, "example")]  # the example sentence, not the word
    client.get("/api/speech", params={"word": "vivid", "clip": "slow"})
    assert fake.calls[1] == ("vivid", "slow")


def test_speech_needs_a_signed_in_user(client, use):  # TC-A33
    fake = use(FakeSynth())
    del client.headers["Cookie"]
    res = client.get("/api/speech", params={"word": "adapt", "clip": "word"})
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
    assert fake.calls == []  # nothing was synthesised, so nothing was spent on the speech account


@pytest.mark.parametrize(
    "params",
    [{"word": "hello", "clip": "word"}, {"word": "adapt", "clip": "loud"}, {"word": "adapt"}, {"clip": "word"}, {}],
)
def test_non_list_words_bad_clips_and_missing_params_are_400(client, use, params):  # TC-042
    fake = use(FakeSynth())
    res = client.get("/api/speech", params=params)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"
    assert fake.calls == []


def test_not_configured_is_503_and_not_logged_as_an_error(client, use, caplog):  # TC-043
    use(ElevenLabsSynthesizer(Settings(_env_file=None, elevenlabs_api_key=""), httpx.Client()))
    res = client.get("/api/speech", params={"word": "adapt", "clip": "word"})
    assert res.status_code == 503 and res.json()["error"] == "not-configured"
    assert "Speech failed" not in caplog.text


def test_upstream_failure_is_502_and_the_next_request_retries(client, use, caplog):  # TC-044
    responses = iter([httpx.Response(401, text="nope"), httpx.Response(200, content=b"mp3")])
    transport = httpx.MockTransport(lambda req: next(responses))
    use(ElevenLabsSynthesizer(Settings(_env_file=None, elevenlabs_api_key="k"), httpx.Client(transport=transport)))
    first = client.get("/api/speech", params={"word": "adapt", "clip": "word"})
    assert first.status_code == 502 and first.json()["error"] == "upstream"
    assert "nope" not in first.text
    second = client.get("/api/speech", params={"word": "adapt", "clip": "word"})
    assert second.status_code == 200 and second.content == b"mp3"
