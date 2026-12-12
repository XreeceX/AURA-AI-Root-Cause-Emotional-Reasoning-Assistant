from types import SimpleNamespace

import pytest

from app.core import killswitch
from app.services import voice
from app.settings import settings

AUDIO = b"RIFF" + b"\x00" * 2000  # contents are irrelevant: the model is faked


class FakeModel:
    def __init__(self, words=("Add", "a task:", "buy milk")):
        self.words, self.calls = words, []

    def transcribe(self, samples, **kw):
        self.calls.append((samples, kw))
        return iter([SimpleNamespace(text=f" {w} ") for w in self.words]), SimpleNamespace(language="en")


@pytest.fixture
def fake(monkeypatch):
    m = FakeModel()
    monkeypatch.setattr(voice, "_get_model", lambda: m)
    monkeypatch.setattr(voice, "_decode", lambda audio: "decoded-samples")  # decoding is tested separately, with real audio
    return m


def test_transcribe_joins_segments_and_reports_language(fake):
    out = voice.transcribe(AUDIO)
    assert out == {"text": "Add a task: buy milk", "language": "en"}
    assert fake.calls[0][0] == "decoded-samples" and fake.calls[0][1]["vad_filter"] is True


def make_wav(seconds=1.0, rate=22050):
    import io, math, struct, wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(int(rate * seconds))))
    return buf.getvalue()


def test_real_decoder_gives_16khz_mono_float_samples():
    pytest.importorskip("av")
    samples = voice._decode(make_wav(1.0, rate=22050))
    assert samples.dtype.name == "float32" and samples.ndim == 1
    assert abs(len(samples) - 16000) < 400  # resampled 22.05 kHz -> 16 kHz
    assert 0.1 < float(abs(samples).max()) <= 1.0


def test_real_decoder_rejects_garbage_cleanly():
    pytest.importorskip("av")
    with pytest.raises(ValueError, match="could not read"):
        voice._decode(b"this is definitely not audio" * 100)


def test_language_hint_is_passed_through(fake):
    voice.transcribe(AUDIO, language="fr")
    assert fake.calls[0][1]["language"] == "fr"


def test_audio_size_limits(fake):
    with pytest.raises(ValueError, match="no speech"):
        voice.transcribe(b"tiny")
    with pytest.raises(ValueError, match="too long"):
        voice.transcribe(b"x" * (voice.MAX_AUDIO_BYTES + 1))


def test_missing_speech_model_gives_a_helpful_error(monkeypatch):
    monkeypatch.setattr(voice, "_model", None)
    monkeypatch.setattr(settings, "stt_model", "no-such-model-xyz")
    with pytest.raises(voice.VoiceUnavailable, match="voice-setup|faster-whisper"):
        voice.transcribe(AUDIO)


def test_api_transcribes_and_stores_nothing(client, fake):
    before = sorted(p.name for p in settings.data_dir.rglob("*") if p.is_file())
    r = client.post("/api/voice/transcribe", content=AUDIO, headers={"content-type": "audio/webm"})
    assert r.status_code == 200 and r.json()["text"] == "Add a task: buy milk"
    assert sorted(p.name for p in settings.data_dir.rglob("*") if p.is_file()) == before  # audio never written to disk


def test_api_reports_missing_model_as_503(client, monkeypatch):
    monkeypatch.setattr(voice, "_model", None)
    monkeypatch.setattr(settings, "stt_model", "no-such-model-xyz")
    r = client.post("/api/voice/transcribe", content=AUDIO, headers={"content-type": "audio/webm"})
    assert r.status_code == 503 and "voice-setup" in r.json()["detail"] or "faster-whisper" in r.json()["detail"]


def test_api_limits_and_guards(client, fake):
    assert client.post("/api/voice/transcribe", content=b"tiny").status_code == 422
    assert client.post("/api/voice/transcribe", content=b"x" * (voice.MAX_AUDIO_BYTES + 10)).status_code == 413
    assert client.post("/api/voice/transcribe", content=AUDIO, headers={"origin": "https://evil.example"}).status_code == 403
    killswitch.set_paused(True)
    try:
        assert client.post("/api/voice/transcribe", content=AUDIO).status_code == 423
    finally:
        killswitch.set_paused(False)
