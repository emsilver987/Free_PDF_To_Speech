from pathlib import Path
from unittest.mock import MagicMock

import pytest
from gtts import gTTSError

from backend.converters import tts_engine as tts_module
from backend.converters.tts_engine import TTSEngine, TTSError


@pytest.fixture
def tts(settings):
    return TTSEngine(settings)


def make_voice(id, name, languages=(), gender="female"):
    voice = MagicMock(id=id, gender=gender, languages=list(languages))
    voice.name = name
    return voice


class FakeGTTS:
    """Stand-in for gTTS that records requests and writes a tiny 'mp3' per chunk"""

    calls = []
    failures = []   # exceptions to raise, one per call, before succeeding

    def __init__(self, text, lang, slow):
        self.text, self.lang = text, lang
        FakeGTTS.calls.append((text, lang, slow))

    def save(self, path):
        if FakeGTTS.failures:
            raise FakeGTTS.failures.pop(0)
        Path(path).write_bytes(f"<{self.text}>".encode())


@pytest.fixture
def fake_gtts(monkeypatch):
    FakeGTTS.calls, FakeGTTS.failures = [], []
    monkeypatch.setattr(tts_module, "gTTS", FakeGTTS)
    return FakeGTTS


# --- engines and voices -----------------------------------------------------------

def test_engine_list(tts):
    assert tts.engines() == [
        {"id": "gtts", "label": "Google TTS (Online, High Quality)"},
        {"id": "system", "label": "System TTS (Offline, Fast)"},
    ]


def test_gtts_voices(tts):
    voices = tts.get_voices("gtts")
    assert voices[0] == {"id": "en", "name": "English (Google TTS)", "lang": "en", "default": True}
    assert [v for v in voices if v.get("default")] == [voices[0]]


def test_unknown_engine(tts, tmp_path):
    with pytest.raises(ValueError, match="Unknown engine"):
        tts.get_voices("nope")
    with pytest.raises(ValueError, match="Unknown engine"):
        tts.synthesize("hi", engine="bogus", voice=None, output_dir=tmp_path)


@pytest.mark.parametrize("voice", [None, "", "default", "fr"])
def test_valid_voices_pass_validation(tts, voice):
    tts.validate_voice("gtts", voice)


def test_unknown_voice_is_rejected(tts):
    with pytest.raises(ValueError, match="'xx' is not available for Google TTS"):
        tts.validate_voice("gtts", "xx")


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


# --- chunked synthesis ----------------------------------------------------------------

@pytest.mark.parametrize("voice, expected_lang", [(None, "en"), ("default", "en"), ("fr", "fr")])
def test_gtts_synthesis(tts, tmp_path, fake_gtts, voice, expected_lang):
    out = tts.synthesize("Hello", engine="gtts", voice=voice, output_dir=tmp_path / "out")
    assert Path(out).read_bytes() == b"<Hello>"
    assert Path(out).suffix == ".mp3"
    assert fake_gtts.calls == [("Hello", expected_lang, False)]
    assert list((tmp_path / "out").iterdir()) == [Path(out)]   # no parts left behind


def test_long_text_is_synthesized_in_chunks_and_joined_in_order(make_settings, tmp_path, fake_gtts):
    tts = TTSEngine(make_settings(TTS_CHUNK_CHARS="50"))
    text = "Alpha one is here. Beta two is here. Gamma three is here. Delta four is here."
    progress = []
    out = tts.synthesize(text, engine="gtts", voice="en", output_dir=tmp_path,
                         on_progress=lambda **info: progress.append(info))

    spoken = [call[0] for call in fake_gtts.calls]
    assert len(spoken) > 1 and all(len(s) <= 50 for s in spoken)
    assert " ".join(spoken).split() == text.split()
    assert Path(out).read_bytes() == b"".join(f"<{s}>".encode() for s in spoken)

    assert progress[0] == {"chunks_done": 0, "chunks_total": len(spoken), "chars_done": 0, "notice": None}
    assert [p["chunks_done"] for p in progress] == list(range(len(spoken) + 1))
    assert progress[-1]["chars_done"] == sum(len(s) for s in spoken)
    assert list(tmp_path.iterdir()) == [Path(out)]


def test_rate_limited_chunk_is_retried_with_backoff(make_settings, tmp_path, fake_gtts):
    tts = TTSEngine(make_settings(TTS_MAX_RETRIES="3"))
    response = MagicMock(status_code=429)
    fake_gtts.failures = [gTTSError("429 (Too Many Requests)", response=response)] * 2
    progress = []
    out = tts.synthesize("Hello", engine="gtts", voice=None, output_dir=tmp_path,
                         on_progress=lambda **info: progress.append(info))

    assert Path(out).read_bytes() == b"<Hello>"
    assert len(fake_gtts.calls) == 3
    notices = [p["notice"] for p in progress if p["notice"]]
    assert len(notices) == 2
    assert "Google TTS (Online, High Quality) is rate limiting requests - retrying in" in notices[0]
    assert "(retry 1 of 3)" in notices[0] and "(retry 2 of 3)" in notices[1]
    assert progress[-1]["notice"] is None      # cleared once the chunk went through


def test_waits_grow_exponentially_between_retries(make_settings, tmp_path, fake_gtts, monkeypatch):
    waits = []
    monkeypatch.setattr("backend.converters.backoff.time.sleep", waits.append)
    monkeypatch.setattr("backend.converters.backoff.random.random", lambda: 0.0)
    tts = TTSEngine(make_settings(TTS_MAX_RETRIES="4", TTS_BACKOFF_BASE_SECONDS="2",
                                  TTS_BACKOFF_MAX_SECONDS="60"))
    fake_gtts.failures = [gTTSError("boom")] * 3
    tts.synthesize("Hello", engine="gtts", voice=None, output_dir=tmp_path)
    assert waits == [2, 4, 8]


def test_gives_up_with_a_clear_error_and_cleans_up(make_settings, tmp_path, fake_gtts):
    tts = TTSEngine(make_settings(TTS_MAX_RETRIES="2", TTS_CHUNK_CHARS="50"))
    fake_gtts.failures = [gTTSError("429")] * 10
    with pytest.raises(TTSError, match=r"gave up on part 1 of 2 after 2 retries"):
        tts.synthesize("First part is long enough. Second part is also long enough.", engine="gtts",
                       voice=None, output_dir=tmp_path)
    assert len(fake_gtts.calls) == 3
    assert list(tmp_path.iterdir()) == []


def test_non_network_errors_are_not_retried(tts, tmp_path, monkeypatch):
    class BadLanguage:
        calls = 0

        def __init__(self, *args, **kwargs):
            BadLanguage.calls += 1
            raise ValueError("Language not supported: xx")

    monkeypatch.setattr(tts_module, "gTTS", BadLanguage)
    with pytest.raises(ValueError, match="Language not supported"):
        tts.synthesize("Hello", engine="gtts", voice="xx", output_dir=tmp_path)
    assert BadLanguage.calls == 1


def test_connection_failure_is_described_as_a_failed_request(make_settings, tmp_path, fake_gtts):
    tts = TTSEngine(make_settings(TTS_MAX_RETRIES="1"))
    fake_gtts.failures = [gTTSError("Failed to connect")]
    notices = []
    tts.synthesize("Hello", engine="gtts", voice=None, output_dir=tmp_path,
                   on_progress=lambda **info: notices.append(info["notice"]))
    assert any(n and "request failed - retrying" in n for n in notices)


def test_no_text_is_rejected(tts, tmp_path):
    with pytest.raises(ValueError, match="No text"):
        tts.synthesize("   ", engine="gtts", voice=None, output_dir=tmp_path)


# --- system engine ----------------------------------------------------------------------

def fake_pyttsx3(monkeypatch, voices=()):
    """pyttsx3 stand-in whose save_to_file writes a real (tiny) WAV"""
    import wave

    engine = MagicMock()
    engine.getProperty.side_effect = lambda name: list(voices) if name == "voices" else None

    def save_to_file(text, path):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x01\x00" * 10)

    engine.save_to_file.side_effect = save_to_file
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    return engine


def test_system_synthesis_sets_voice_rate_and_volume(tts, tmp_path, monkeypatch):
    engine = fake_pyttsx3(monkeypatch)
    out = tts.synthesize("Hello", engine="system", voice="v1", output_dir=tmp_path)
    assert out.endswith(".wav")
    engine.setProperty.assert_any_call("voice", "v1")
    engine.setProperty.assert_any_call("rate", 150)
    engine.setProperty.assert_any_call("volume", 0.9)
    engine.runAndWait.assert_called_once()


def test_system_synthesis_chunks_are_joined_into_one_wav(make_settings, tmp_path, monkeypatch):
    import wave

    engine = fake_pyttsx3(monkeypatch)
    tts = TTSEngine(make_settings(TTS_CHUNK_CHARS="50"))
    out = tts.synthesize("One sentence here. Another sentence here. A third sentence here.",
                         engine="system", voice=None, output_dir=tmp_path)
    parts = engine.save_to_file.call_count
    assert parts > 1
    with wave.open(out) as w:
        assert w.getnframes() == 10 * parts


@pytest.mark.parametrize("voice", [None, "default"])
def test_system_synthesis_defaults_to_english(tts, tmp_path, monkeypatch, voice):
    engine = fake_pyttsx3(monkeypatch, [make_voice("af", "Afrikaans", ["af"]),
                                        make_voice("en-us", "English (America)", ["en-us"])])
    tts.synthesize("Hello", engine="system", voice=voice, output_dir=tmp_path)
    engine.setProperty.assert_any_call("voice", "en-us")


def test_system_synthesis_without_english_uses_os_default(tts, tmp_path, monkeypatch):
    engine = fake_pyttsx3(monkeypatch, [make_voice("de", "German", ["de"])])
    tts.synthesize("Hallo", engine="system", voice=None, output_dir=tmp_path)
    assert not any(c.args[0] == "voice" for c in engine.setProperty.call_args_list)


def test_system_synthesis_bad_voice_falls_back(tts, tmp_path, monkeypatch):
    engine = fake_pyttsx3(monkeypatch)
    real_set = engine.setProperty

    def set_property(name, value):
        if name == "voice":
            raise KeyError(value)

    real_set.side_effect = set_property
    out = tts.synthesize("Hello", engine="system", voice="missing", output_dir=tmp_path)
    assert Path(out).exists()


def test_system_synthesis_errors_propagate_without_retrying(tts, tmp_path, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("no driver")

    monkeypatch.setattr(tts_module.pyttsx3, "init", boom)
    with pytest.raises(RuntimeError, match="no driver"):
        tts.synthesize("Hello", engine="system", voice=None, output_dir=tmp_path)
    assert len(calls) == 1


# --- cancelling ----------------------------------------------------------------------------

def test_cancelling_stops_before_the_next_chunk(make_settings, tmp_path, fake_gtts):
    import threading

    from backend.converters.cancellation import JobCancelled

    cancel = threading.Event()
    tts = TTSEngine(make_settings(TTS_CHUNK_CHARS="50"))

    def cancel_after_first_chunk(**info):
        if info["chunks_done"] == 1:
            cancel.set()

    with pytest.raises(JobCancelled):
        tts.synthesize("One sentence here. Another sentence here. A third sentence here.",
                       engine="gtts", voice=None, output_dir=tmp_path,
                       on_progress=cancel_after_first_chunk, cancel_event=cancel)
    assert len(fake_gtts.calls) == 1
    assert list(tmp_path.iterdir()) == []              # no parts left behind


def test_cancelling_ends_a_retry_wait_early(make_settings, tmp_path, fake_gtts):
    import threading
    import time

    from backend.converters.cancellation import JobCancelled

    tts = TTSEngine(make_settings(TTS_BACKOFF_BASE_SECONDS="30", TTS_BACKOFF_MAX_SECONDS="60"))
    fake_gtts.failures = [gTTSError("429")] * 5
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()

    started = time.time()
    with pytest.raises(JobCancelled):
        tts.synthesize("Hello", engine="gtts", voice=None, output_dir=tmp_path, cancel_event=cancel)
    assert time.time() - started < 5                    # not the 30 s the backoff asked for
    assert len(fake_gtts.calls) == 1                    # and it did not try again


def test_max_retries_can_be_overridden_per_call(make_settings, tmp_path, fake_gtts):
    tts = TTSEngine(make_settings(TTS_MAX_RETRIES="5"))
    fake_gtts.failures = [gTTSError("429")] * 10
    with pytest.raises(TTSError, match="after 1 retries"):
        tts.synthesize("Hello", engine="gtts", voice=None, output_dir=tmp_path, max_retries=1)
    assert len(fake_gtts.calls) == 2


# --- sample text -----------------------------------------------------------------------------

@pytest.mark.parametrize("voice, expected_start", [
    (None, "This is a sample"), ("default", "This is a sample"), ("en", "This is a sample"),
    ("es", "Esta es una muestra"), ("fr", "Voici un échantillon"), ("ja", "これは"),
])
def test_google_sample_text_follows_the_voice_language(tts, voice, expected_start):
    assert tts.sample_text("gtts", voice).startswith(expected_start)


def test_system_sample_text_uses_the_voices_language(tts, monkeypatch):
    voices = [make_voice("v-fr", "Amelie", ["fr_CA"]), make_voice("v-xx", "Unknown", ["xx"])]
    engine = MagicMock()
    engine.getProperty.return_value = voices
    monkeypatch.setattr(tts_module.pyttsx3, "init", lambda: engine)
    assert tts.sample_text("system", "v-fr").startswith("Voici")
    assert tts.sample_text("system", "v-xx").startswith("This is a sample")   # unknown -> English
    assert tts.sample_text("system", None).startswith("This is a sample")


def test_system_speech_is_never_synthesized_twice_at_once(tts, tmp_path, monkeypatch):
    import threading
    import time

    running, peak = [], []

    def slow_init():
        engine = MagicMock()
        engine.getProperty.return_value = []

        def run():
            running.append(1)
            peak.append(len(running))
            time.sleep(0.05)
            running.pop()

        engine.runAndWait.side_effect = run
        return engine

    monkeypatch.setattr(tts_module.pyttsx3, "init", slow_init)
    system = tts_module.SystemTTS()
    threads = [threading.Thread(target=system.synthesize_chunk, args=("hi", None, tmp_path / f"{i}.wav"))
               for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(peak) == 1
