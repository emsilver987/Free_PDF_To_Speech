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
    assert voices[0] == {"id": "en", "name": "English (Google TTS)", "lang": "en", "default": True}
    assert [v for v in voices if v.get("default")] == [voices[0]]


def test_unknown_engine_has_no_voices(tts):
    assert tts.get_voices("nope") == []


def make_voice(id, name, languages=(), gender="female"):
    voice = MagicMock(id=id, gender=gender, languages=list(languages))
    voice.name = name
    return voice


def test_system_voices_mark_english_as_default(tts, monkeypatch):
    # espeak lists voices alphabetically, so Afrikaans comes first
    voices = [make_voice("gmw/af", "Afrikaans", ["af"]),
              make_voice("gmw/en", "English (Great Britain)", ["en-gb"]),
              make_voice("gmw/en-us", "English (America)", ["en-us"])]
    engine = MagicMock()
    engine.getProperty.return_value = voices
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    result = tts.get_voices("system")
    assert result[0] == {"id": "gmw/af", "name": "Afrikaans", "lang": "af",
                         "gender": "female", "default": False}
    assert [v["id"] for v in result if v["default"]] == ["gmw/en-us"]


@pytest.mark.parametrize("voices, expected", [
    # espeak (bytes language tags with a length prefix)
    ([("a", "Afrikaans", [b"\x05af"]), ("b", "English", [b"\x05en-gb"])], "b"),
    # Windows SAPI: no language tags, English in the name
    ([("TTS_MS_DE", "Microsoft Hedda - German", []),
      ("TTS_MS_EN-US_DAVID", "Microsoft David Desktop - English (United States)", [])], "TTS_MS_EN-US_DAVID"),
    # macOS: underscore language tags
    ([("com.apple.voice.Amelie", "Amelie", ["fr_CA"]), ("com.apple.voice.Alex", "Alex", ["en_US"])],
     "com.apple.voice.Alex"),
    # "Latin America" is not English
    ([("es-419", "Spanish (Latin America)", ["es-419"]), ("en", "English (Great Britain)", ["en-gb"])], "en"),
    # No English at all
    ([("de", "German", ["de"])], None),
])
def test_pick_english_voice(voices, expected):
    picked = tts_module.pick_english_voice([make_voice(*v) for v in voices])
    assert (picked.id if picked else None) == expected


def test_system_voices_fallback_when_detection_fails(tts, monkeypatch):
    def boom():
        raise RuntimeError("no espeak")

    monkeypatch.setattr(tts_module.pyttsx3, "init", boom)
    assert tts.get_voices("system") == [{"id": "default", "name": "System Default Voice", "default": True}]


def test_system_voices_fallback_when_none_found(tts, monkeypatch):
    engine = MagicMock()
    engine.getProperty.return_value = []
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    assert tts.get_voices("system") == [{"id": "default", "name": "System Default Voice", "default": True}]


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


@pytest.mark.parametrize("voice", [None, "default"])
def test_system_synthesis_defaults_to_english(tts, tmp_path, monkeypatch, voice):
    engine = MagicMock()
    engine.getProperty.side_effect = lambda name: (
        [make_voice("af", "Afrikaans", ["af"]), make_voice("en-us", "English (America)", ["en-us"])]
        if name == "voices" else None)
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    tts.synthesize("Hello", engine="system", voice=voice, output_dir=tmp_path)
    engine.setProperty.assert_any_call("voice", "en-us")


def test_system_synthesis_without_english_uses_os_default(tts, tmp_path, monkeypatch):
    engine = MagicMock()
    engine.getProperty.side_effect = lambda name: [make_voice("de", "German", ["de"])] if name == "voices" else None
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    tts.synthesize("Hallo", engine="system", output_dir=tmp_path)
    assert not any(c.args[0] == "voice" for c in engine.setProperty.call_args_list)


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
