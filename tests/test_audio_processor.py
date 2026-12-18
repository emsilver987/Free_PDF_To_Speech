from pathlib import Path

import pytest
from pydub import AudioSegment

from converters import audio_processor as ap_module
from converters.audio_processor import AudioProcessor


@pytest.fixture
def ap():
    return AudioProcessor()


def test_process_audio_wav_normalizes(ap, make_wav):
    src = make_wav()
    out = ap.process_audio(src, speed=1.0, format="wav")
    assert Path(out).name == "tone_processed.wav"
    assert AudioSegment.from_file(out, format="wav").dBFS == pytest.approx(-20.0, abs=0.5)


def test_process_audio_without_normalize(ap, make_wav):
    src = make_wav()
    before = AudioSegment.from_file(src, format="wav").dBFS
    out = ap.process_audio(src, normalize=False, format="wav")
    assert AudioSegment.from_file(out, format="wav").dBFS == pytest.approx(before, abs=0.1)


def test_speed_skipped_without_ffmpeg(ap, make_wav, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    src = make_wav(seconds=1.0)
    out = ap.process_audio(src, speed=2.0, format="wav")
    assert len(AudioSegment.from_file(out, format="wav")) == pytest.approx(1000, abs=10)


def test_adjust_speed_shortens_audio(ap, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", True)
    sound = AudioSegment.silent(duration=1000, frame_rate=8000)
    faster = ap._adjust_speed(sound, 2.0)
    assert len(faster) == pytest.approx(500, abs=10)
    assert faster.frame_rate == 8000


def test_adjust_speed_noop_cases(ap, monkeypatch):
    sound = AudioSegment.silent(duration=100)
    assert ap._adjust_speed(sound, 1.0) is sound
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    assert ap._adjust_speed(sound, 1.5) is sound


def test_adjust_speed_failure_returns_original(ap, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", True)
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
    assert ap._normalize_volume(sound, target_db=-20.0) is sound


def test_temp_source_files_are_cleaned_up(ap, make_wav):
    src = make_wav(name="temp_speech.wav")
    ap.process_audio(src, format="wav")
    assert not src.exists()


def test_fallback_conversion_when_processing_fails(ap, make_wav, monkeypatch):
    src = make_wav()
    monkeypatch.setattr(ap, "_normalize_volume", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    out = ap.process_audio(src, format="wav")
    assert Path(out).exists()


def test_fallback_failure_raises(ap, tmp_path):
    bad = tmp_path / "broken.wav"
    bad.write_bytes(b"not audio")
    with pytest.raises(Exception):
        ap.process_audio(bad, format="wav")


def test_get_audio_info(ap, make_wav):
    info = ap.get_audio_info(make_wav(seconds=0.5, rate=8000))
    assert info["filename"] == "tone.wav"
    assert info["format"] == "wav"
    assert info["duration_seconds"] == pytest.approx(0.5, abs=0.01)
    assert info["channels"] == 1
    assert info["sample_rate"] == 8000
    assert info["file_size_mb"] > 0


def test_split_by_chapters(ap, make_wav, monkeypatch):
    exported = []

    def fake_export(self, path, format):
        exported.append((Path(path).name, len(self), format))
        Path(path).write_bytes(b"mp3")

    monkeypatch.setattr(AudioSegment, "export", fake_export)
    paths = ap.split_by_chapters(make_wav(seconds=1.0), [("intro", 0), ("main", 400)])
    assert [Path(p).name for p in paths] == ["00_intro.mp3", "01_main.mp3"]
    assert exported == [("00_intro.mp3", 400, "mp3"), ("01_main.mp3", 600, "mp3")]


def test_without_ffmpeg_audio_is_kept_as_generated(ap, tmp_path, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    mp3 = tmp_path / "speech.mp3"
    mp3.write_bytes(b"not decodable without ffmpeg")
    assert ap.process_audio(mp3, speed=1.5) == str(mp3)
    assert mp3.read_bytes() == b"not decodable without ffmpeg"


def test_without_ffmpeg_wav_is_still_processed(ap, make_wav, monkeypatch):
    monkeypatch.setattr(ap_module, "FFMPEG_AVAILABLE", False)
    out = ap.process_audio(make_wav(), format="wav")
    assert Path(out).name == "tone_processed.wav"
