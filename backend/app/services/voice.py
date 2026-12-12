"""Local speech-to-text.

Audio comes from the dashboard microphone, is transcribed by faster-whisper on this
machine, and is never written to disk or sent anywhere. The speech model is NOT
downloaded implicitly during a request (it is hundreds of MB): `python run.py voice-setup`
fetches it once, and until then the API answers "not installed".
"""
import io
import threading
from typing import Dict, Optional

from ..settings import settings

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MIN_AUDIO_BYTES = 800  # shorter than this is a click, not speech

_model = None
_lock = threading.Lock()


class VoiceUnavailable(RuntimeError):
    pass


def _download_root() -> str:
    path = settings.models_dir / "whisper"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def _load(local_only: bool):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise VoiceUnavailable("faster-whisper is not installed. Run: pip install faster-whisper") from None
    device = settings.stt_device
    compute = "int8" if device == "cpu" else "float16" if device == "cuda" else "default"
    try:
        return WhisperModel(settings.stt_model, device=device, compute_type=compute,
                            download_root=_download_root(), local_files_only=local_only)
    except Exception as e:  # missing files, bad device, corrupt cache ...
        if local_only:
            raise VoiceUnavailable(f"Speech model `{settings.stt_model}` is not installed. Run: python run.py voice-setup") from None
        raise VoiceUnavailable(f"Could not load the speech model: {e}") from None


def _get_model():
    global _model
    with _lock:
        if _model is None:
            _model = _load(local_only=True)
        return _model


def setup() -> str:
    """Download (once) and load the speech model. Used by `python run.py voice-setup`."""
    global _model
    with _lock:
        _model = _load(local_only=False)
    return settings.stt_model


def reset() -> None:
    global _model
    _model = None


MAX_SECONDS = 300
SAMPLE_RATE = 16000


def _decode(audio: bytes):
    """Any browser recording format -> mono float32 samples at 16 kHz.

    Done here with PyAV's stable API instead of faster-whisper's own decoder, which breaks
    against newer PyAV releases (found when testing against the real library).
    """
    import av
    import numpy as np

    try:
        container = av.open(io.BytesIO(audio), mode="r")
    except Exception:
        raise ValueError("could not read that audio") from None
    chunks, total = [], 0
    try:
        with container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise ValueError("no audio found in the recording")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(stream):
                out = resampler.resample(frame)
                for f in (out if isinstance(out, list) else [out]):
                    if f is not None:
                        a = f.to_ndarray().reshape(-1)
                        chunks.append(a)
                        total += len(a)
                if total > SAMPLE_RATE * MAX_SECONDS:
                    raise ValueError("recording is too long")
    except ValueError:
        raise
    except Exception:
        raise ValueError("could not read that audio") from None
    if not chunks:
        raise ValueError("no speech heard")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def transcribe(audio: bytes, language: Optional[str] = None, model=None) -> Dict[str, str]:
    if len(audio) > MAX_AUDIO_BYTES:
        raise ValueError("audio is too long (limit 10 MB)")
    if len(audio) < MIN_AUDIO_BYTES:
        raise ValueError("no speech heard")
    model = model or _get_model()
    samples = _decode(audio)
    segments, info = model.transcribe(samples, language=language or settings.stt_language or None,
                                      vad_filter=True, beam_size=1)
    text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "language": getattr(info, "language", "") or ""}
