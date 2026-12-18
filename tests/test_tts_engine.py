from pathlib import Path
from unittest.mock import MagicMock

import pytest

from converters import tts_engine as tts_module
from converters.tts_engine import TTSEngine


@pytest.fixture
def tts():
    return TTSEngine()


def test_gtts_voices(tts):
    voices = tts.get_voices("gtts")
    assert {"id": "en", "name": "English (Google TTS)", "lang": "en"} in voices


def test_unknown_engine_has_no_voices(tts):
    assert tts.get_voices("nope") == []


def test_system_voices(tts, monkeypatch):
    voice = MagicMock(id="v1", gender="female")
    voice.name = "Voice One"
    engine = MagicMock()
    engine.getProperty.return_value = [voice]
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    assert tts.get_voices("system") == [{"id": "v1", "name": "Voice One", "gender": "female"}]


def test_system_voices_fallback_when_detection_fails(tts, monkeypatch):
    def boom():
        raise RuntimeError("no espeak")

    monkeypatch.setattr(tts_module.pyttsx3, "init", boom)
    assert tts.get_voices("system") == [{"id": "default", "name": "System Default Voice"}]


def test_system_voices_fallback_when_none_found(tts, monkeypatch):
    engine = MagicMock()
    engine.getProperty.return_value = []
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    assert tts.get_voices("system") == [{"id": "default", "name": "System Default Voice"}]


def test_synthesize_unknown_engine(tts, tmp_path):
    with pytest.raises(ValueError, match="Unknown engine"):
        tts.synthesize("hi", engine="bogus", output_dir=tmp_path)


@pytest.mark.parametrize("voice, expected_lang", [(None, "en"), ("default", "en"), ("fr", "fr")])
def test_gtts_synthesis(tts, tmp_path, monkeypatch, voice, expected_lang):
    created = {}

    class FakeGTTS:
        def __init__(self, text, lang, slow):
            created.update(text=text, lang=lang, slow=slow)

        def save(self, path):
            Path(path).write_bytes(b"mp3")

    monkeypatch.setattr(tts_module, "gTTS", FakeGTTS)
    out = tts.synthesize("Hello", engine="gtts", voice=voice, output_dir=tmp_path / "out")
    assert Path(out).read_bytes() == b"mp3"
    assert Path(out).suffix == ".mp3"
    assert created == {"text": "Hello", "lang": expected_lang, "slow": False}


def test_gtts_errors_propagate(tts, tmp_path, monkeypatch):
    class FailingGTTS:
        def __init__(self, *args, **kwargs):
            raise ConnectionError("offline")

    monkeypatch.setattr(tts_module, "gTTS", FailingGTTS)
    with pytest.raises(ConnectionError):
        tts.synthesize("Hello", output_dir=tmp_path)


def test_default_output_dir(tts, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    class FakeGTTS:
        def __init__(self, *args, **kwargs):
            pass

        def save(self, path):
            Path(path).write_bytes(b"mp3")

    monkeypatch.setattr(tts_module, "gTTS", FakeGTTS)
    out = tts.synthesize("Hello")
    assert Path(out).parent == Path("outputs")


def test_system_synthesis_sets_voice(tts, tmp_path, monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    out = tts.synthesize("Hello", engine="system", voice="v1", output_dir=tmp_path)
    assert out.endswith(".wav")
    engine.setProperty.assert_any_call("voice", "v1")
    engine.save_to_file.assert_called_once_with("Hello", out)
    engine.runAndWait.assert_called_once()


def test_system_synthesis_bad_voice_falls_back(tts, tmp_path, monkeypatch):
    engine = MagicMock()

    def set_property(name, value):
        if name == "voice":
            raise KeyError(value)

    engine.setProperty.side_effect = set_property
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    out = tts.synthesize("Hello", engine="system", voice="missing", output_dir=tmp_path)
    engine.save_to_file.assert_called_once_with("Hello", out)


def test_system_synthesis_errors_propagate(tts, tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("no driver")

    monkeypatch.setattr(tts_module.pyttsx3, "init", boom)
    with pytest.raises(RuntimeError):
        tts.synthesize("Hello", engine="system", output_dir=tmp_path)


@pytest.mark.parametrize("method", ["_elevenlabs", "_coqui_tts"])
def test_unimplemented_engines(tts, tmp_path, method):
    with pytest.raises(NotImplementedError):
        getattr(tts, method)("Hello", None, tmp_path)
