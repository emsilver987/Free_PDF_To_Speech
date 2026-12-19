"""Text-to-speech engines.

Text is split into chunks before synthesis. Each chunk is synthesized on its own,
retried with exponential backoff when the engine rate-limits or the network drops,
and the resulting audio parts are joined into one file.
"""

import logging
import shutil
import tempfile
import threading
import uuid
from pathlib import Path

import pyttsx3
from gtts import gTTS, gTTSError

from .audio_processor import concatenate_audio
from .backoff import call_with_backoff
from .cancellation import JobCancelled
from .chunking import split_text

logger = logging.getLogger(__name__)

HTTP_TOO_MANY_REQUESTS = 429

# A short sentence in each language the Google engine offers, for the "Play sample" button
SAMPLE_TEXT = {
    "en": "This is a sample of the selected voice.",
    "es": "Esta es una muestra de la voz seleccionada.",
    "fr": "Voici un échantillon de la voix sélectionnée.",
    "de": "Dies ist eine Hörprobe der ausgewählten Stimme.",
    "it": "Questo è un campione della voce selezionata.",
    "pt": "Esta é uma amostra da voz selecionada.",
    "ja": "これは選択した音声のサンプルです。",
}

# pyttsx3 can't run two speech loops at once, and a sample may be requested while a
# job is being synthesized
_SYSTEM_TTS_LOCK = threading.Lock()


class TTSError(RuntimeError):
    """Speech synthesis failed (after any retries)"""


def _voice_languages(voice):
    """Normalised language tags of a pyttsx3 voice (espeak may return bytes like b'\\x05en-us')"""
    langs = []
    for lang in getattr(voice, "languages", None) or []:
        if isinstance(lang, bytes):
            lang = lang.decode("utf-8", "ignore")
        langs.append("".join(c for c in str(lang) if c.isprintable()).lower().replace("_", "-"))
    return langs


def _english_rank(voice):
    """0 = US English, 1 = other English, None = not English"""
    langs = _voice_languages(voice)
    text = f"{voice.id} {getattr(voice, 'name', '')}".lower().replace("_", "-")
    english_named = "english" in text
    if "en-us" in langs or "en-us" in text or (
            english_named and ("united states" in text or "america" in text)):
        return 0
    if any(lang == "en" or lang.startswith("en-") for lang in langs) or english_named:
        return 1
    return None


def pick_english_voice(voices):
    """The best English voice from a list of pyttsx3 voices, or None if there is none"""
    ranked = [(rank, i, v) for i, v in enumerate(voices)
              if (rank := _english_rank(v)) is not None]
    return min(ranked)[2] if ranked else None


class GoogleTTS:
    """Google Translate's text-to-speech: online, MP3 output, rate limited"""

    id = "gtts"
    label = "Google TTS (Online, High Quality)"
    extension = "mp3"
    retry_on = (gTTSError,)   # gTTS wraps every HTTP and network failure in this

    VOICES = [
        {"id": "en", "name": "English (Google TTS)", "lang": "en", "default": True},
        {"id": "es", "name": "Spanish", "lang": "es"},
        {"id": "fr", "name": "French", "lang": "fr"},
        {"id": "de", "name": "German", "lang": "de"},
        {"id": "it", "name": "Italian", "lang": "it"},
        {"id": "pt", "name": "Portuguese", "lang": "pt"},
        {"id": "ja", "name": "Japanese", "lang": "ja"},
    ]

    def voices(self):
        return [dict(v) for v in self.VOICES]

    def synthesize_chunk(self, text, voice, output_file):
        lang = voice if voice and voice != "default" else "en"
        gTTS(text, lang=lang, slow=False).save(str(output_file))


class SystemTTS:
    """The operating system's speech engine via pyttsx3: offline, WAV output"""

    id = "system"
    label = "System TTS (Offline, Fast)"
    extension = "wav"
    retry_on = ()   # local synthesis: a failure won't go away by waiting

    def __init__(self, rate=150, volume=0.9):
        self.rate = rate
        self.volume = volume

    def voices(self):
        try:
            with _SYSTEM_TTS_LOCK:
                voices = pyttsx3.init().getProperty("voices")
            if voices:
                english = pick_english_voice(voices)
                return [
                    {
                        "id": v.id,
                        "name": v.name,
                        "lang": (_voice_languages(v) or [""])[0],
                        "gender": getattr(v, "gender", "unknown"),
                        "default": v is english,
                    }
                    for v in voices
                ]
        except Exception as e:
            logger.error("Failed to get system voices: %s", e)
        return [{"id": "default", "name": "System Default Voice", "default": True}]

    def synthesize_chunk(self, text, voice, output_file):
        with _SYSTEM_TTS_LOCK:
            engine = pyttsx3.init()

            # Use the requested voice; otherwise English (the OS default isn't always English)
            if not voice or voice == "default":
                english = pick_english_voice(engine.getProperty("voices") or [])
                voice = english.id if english else None
            if voice:
                try:
                    engine.setProperty("voice", voice)
                except Exception as e:
                    logger.warning("Could not set voice %s, using default: %s", voice, e)

            engine.setProperty("rate", self.rate)
            engine.setProperty("volume", self.volume)
            engine.save_to_file(text, str(output_file))
            engine.runAndWait()


def _describe_failure(label, error):
    """Plain-language cause for the user: a rate limit, or just a failed request"""
    status = getattr(getattr(error, "rsp", None), "status_code", None)
    if status == HTTP_TOO_MANY_REQUESTS:
        return f"{label} is rate limiting requests"
    return f"{label} request failed"


class TTSEngine:
    """The available engines, with chunked and retried synthesis"""

    def __init__(self, settings):
        self.settings = settings
        engines = (GoogleTTS(), SystemTTS(settings.system_tts_rate, settings.system_tts_volume))
        self._engines = {engine.id: engine for engine in engines}

    def engines(self):
        return [{"id": e.id, "label": e.label} for e in self._engines.values()]

    def _engine(self, engine_id):
        try:
            return self._engines[engine_id]
        except KeyError:
            raise ValueError(f"Unknown engine: {engine_id}. "
                             f"Choose one of: {', '.join(self._engines)}") from None

    def get_voices(self, engine):
        """Voices of an engine (ValueError for an unknown engine)"""
        return self._engine(engine).voices()

    def validate_voice(self, engine, voice):
        """ValueError unless `voice` is empty, "default" or one of the engine's voices"""
        backend = self._engine(engine)
        if not voice or voice == "default":
            return
        if voice not in {v["id"] for v in backend.voices()}:
            raise ValueError(f"Voice {voice!r} is not available for {backend.label}")

    def sample_text(self, engine, voice):
        """A short sentence, in the voice's language when known, to preview a voice with"""
        backend = self._engine(engine)
        language = ""
        if voice and voice != "default":
            match = next((v for v in backend.voices() if v["id"] == voice), None)
            language = (match or {}).get("lang") or ""
        elif engine == "gtts":
            language = "en"
        return SAMPLE_TEXT.get(language.lower().split("-")[0], SAMPLE_TEXT["en"])

    def synthesize(self, text, engine, voice, output_dir, on_progress=None,
                   cancel_event=None, max_retries=None):
        """Synthesize text into one audio file inside output_dir; returns its path.

        on_progress(**info) is called with chunks_done, chunks_total, chars_done and
        notice (set while waiting to retry a failed chunk, else None).

        If `cancel_event` (a threading.Event) is set, JobCancelled is raised before the
        next chunk, and any wait between retries ends early. `max_retries` overrides
        the setting (a sample shouldn't wait a minute for a rate limit to clear).
        """
        backend = self._engine(engine)
        report = on_progress or (lambda **info: None)

        chunks = split_text(text, self.settings.tts_chunk_chars)
        if not chunks:
            raise ValueError("No text to synthesize")
        total = len(chunks)
        logger.info("Synthesizing %d characters in %d part(s) with %s", len(text), total, backend.id)

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        final_path = output_dir / f"speech_{uuid.uuid4()}.{backend.extension}"

        report(chunks_done=0, chunks_total=total, chars_done=0, notice=None)
        chars_done = 0
        # The parts live in a temporary folder that is removed even if a chunk fails
        with tempfile.TemporaryDirectory(dir=output_dir, prefix=".parts-") as parts_dir:
            parts = []
            for index, chunk in enumerate(chunks, 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise JobCancelled()
                part = Path(parts_dir) / f"part_{index:05d}.{backend.extension}"
                self._synthesize_chunk(backend, chunk, voice, part, index, total, chars_done,
                                       report, cancel_event, max_retries)
                parts.append(part)
                chars_done += len(chunk)
                report(chunks_done=index, chunks_total=total, chars_done=chars_done, notice=None)

            if total == 1:
                shutil.move(str(parts[0]), final_path)
            else:
                concatenate_audio(parts, final_path)

        logger.info("Generated speech: %s", final_path)
        return str(final_path)

    def _synthesize_chunk(self, backend, chunk, voice, part, index, total, chars_done, report,
                          cancel_event=None, max_retries=None):
        settings = self.settings
        retries = settings.tts_max_retries if max_retries is None else max_retries

        def attempt():
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled()
            backend.synthesize_chunk(chunk, voice, part)

        def on_retry(attempt_number, delay, error):
            report(chunks_done=index - 1, chunks_total=total, chars_done=chars_done,
                   notice=f"{_describe_failure(backend.label, error)} - retrying in "
                          f"{delay:.0f} s (retry {attempt_number} of {retries})")

        try:
            call_with_backoff(
                attempt,
                retry_on=backend.retry_on,
                max_retries=retries,
                base_seconds=settings.tts_backoff_base_seconds,
                max_seconds=settings.tts_backoff_max_seconds,
                on_retry=on_retry,
                sleep=cancel_event.wait if cancel_event is not None else None,   # a cancel ends the wait
            )
        except backend.retry_on as e:
            raise TTSError(f"{_describe_failure(backend.label, e)}: gave up on part {index} of "
                           f"{total} after {retries} retries ({e})") from e
