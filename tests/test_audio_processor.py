import shutil
import wave
from pathlib import Path

import pytest
from pydub import AudioSegment

from backend.converters import audio_processor as ap_module
from backend.converters.audio_processor import AudioProcessor, concatenate_audio


@pytest.fixture(autouse=True)
def ffmpeg_present(monkeypatch):
    """Processing is skipped without ffmpeg; these tests pretend it is there (WAV-to-WAV
    needs none). Tests of the missing-ffmpeg path set the flag to False themselves."""
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", True)


@pytest.fixture
def ap():
    return AudioProcessor()


def test_process_audio_wav_normalizes(ap, make_wav):
    src = make_wav()
    out = ap.process_audio(src, speed=1.0, format="wav")
    assert Path(out).name == "tone_processed.wav"
    assert AudioSegment.from_file(out, format="wav").dBFS == pytest.approx(-20.0, abs=0.5)


def test_target_loudness_is_configurable(make_wav):
    out = AudioProcessor(target_loudness_dbfs=-30.0).process_audio(make_wav(), format="wav")
    assert AudioSegment.from_file(out, format="wav").dBFS == pytest.approx(-30.0, abs=0.5)


def test_process_audio_without_normalize(ap, make_wav):
    src = make_wav()
    before = AudioSegment.from_file(src, format="wav").dBFS
    out = ap.process_audio(src, normalize=False, format="wav")
    assert AudioSegment.from_file(out, format="wav").dBFS == pytest.approx(before, abs=0.1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="MP3 export needs the real ffmpeg")
def test_default_output_is_mp3(ap, make_wav):
    out = ap.process_audio(make_wav())
    assert Path(out).name == "tone_processed.mp3"
    assert len(AudioSegment.from_file(out, format="mp3")) > 0


def test_speed_skipped_without_ffmpeg(ap, make_wav, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    out = ap.process_audio(make_wav(seconds=1.0), speed=2.0, format="wav")
    assert len(AudioSegment.from_file(out, format="wav")) == pytest.approx(1000, abs=10)   # not sped up


def test_adjust_speed_shortens_audio(ap):
    faster = ap._adjust_speed(AudioSegment.silent(duration=1000, frame_rate=8000), 2.0)
    assert len(faster) == pytest.approx(500, abs=10)
    assert faster.frame_rate == 8000


def test_adjust_speed_failure_returns_original(ap, monkeypatch):
    sound = AudioSegment.silent(duration=100)
    monkeypatch.setattr(AudioSegment, "_spawn", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert ap._adjust_speed(sound, 1.5) is sound


def test_process_audio_with_speed_when_ffmpeg_available(ap, make_wav, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", True)
    out = ap.process_audio(make_wav(seconds=1.0), speed=2.0, format="wav")
    assert len(AudioSegment.from_file(out, format="wav")) == pytest.approx(500, abs=10)


def test_normalize_silence_is_left_alone(ap):
    silent = AudioSegment.silent(duration=100)  # dBFS is -inf
    assert len(ap._normalize_volume(silent)) == 100


def test_normalize_already_at_target_returns_same(ap):
    class AtTarget:
        dBFS = -20.0

    sound = AtTarget()
    assert ap._normalize_volume(sound) is sound


def test_failed_processing_returns_the_original_audio(ap, make_wav, monkeypatch):
    src = make_wav()
    monkeypatch.setattr(ap, "_normalize_volume", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    assert ap.process_audio(src, format="wav") == str(src)
    assert not (src.parent / "tone_processed.wav").exists()


def test_undecodable_audio_is_returned_as_is_not_an_error(ap, tmp_path):
    bad = tmp_path / "broken.wav"
    bad.write_bytes(b"not audio")
    assert ap.process_audio(bad, format="wav") == str(bad)


def test_without_ffmpeg_audio_is_kept_as_generated(ap, tmp_path, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    mp3 = tmp_path / "speech.mp3"
    mp3.write_bytes(b"not decodable without ffmpeg")
    assert ap.process_audio(mp3, speed=1.5) == str(mp3)
    assert mp3.read_bytes() == b"not decodable without ffmpeg"


def test_without_ffmpeg_even_wav_is_returned_as_is(ap, make_wav, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    src = make_wav()
    assert ap.process_audio(src, speed=1.5, format="wav") == str(src)
    assert not (src.parent / "tone_processed.wav").exists()


# --- joining parts ------------------------------------------------------------------

def test_concatenate_mp3_parts(tmp_path):
    parts = []
    for i, data in enumerate([b"aaa", b"bbb", b"ccc"]):
        part = tmp_path / f"{i}.mp3"
        part.write_bytes(data)
        parts.append(part)
    out = concatenate_audio(parts, tmp_path / "all.mp3")
    assert out.read_bytes() == b"aaabbbccc"


def test_concatenate_wav_parts(tmp_path, make_wav):
    first, second = make_wav("a.wav", seconds=0.5), make_wav("b.wav", seconds=0.25)
    out = concatenate_audio([first, second], tmp_path / "all.wav")
    with wave.open(str(out)) as w:
        assert w.getnframes() == 4000 + 2000
        assert w.getframerate() == 8000


def test_concatenate_unknown_format(tmp_path):
    with pytest.raises(ValueError, match="Can't join .ogg"):
        concatenate_audio([], tmp_path / "x.ogg")
