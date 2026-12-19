"""Text-to-speech engines.

Text is split into chunks before synthesis. Each chunk is synthesized on its own,
retried with exponential backoff when the engine rate-limits or the network drops,
and the resulting audio parts are joined into one file. Given a parts folder, finished
parts survive a failure or restart and a later run only synthesizes what is missing.
"""

import hashlib
import json
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path

import pyttsx3
from gtts import gTTS, gTTSError

from .audio_processor import concatenate_audio
from .backoff import call_with_backoff
from .chunking import split_text

logger = logging.getLogger(__name__)

HTTP_TOO_MANY_REQUESTS = 429
MANIFEST = "manifest.json"   # in the parts folder: which synthesis plan the parts belong to
INFLIGHT = ".inflight"       # in the parts folder: a part being written, never reused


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

    def synthesize(self, text, engine, voice, output_dir, on_progress=None, parts_dir=None):
        """Synthesize text into one audio file inside output_dir; returns its path.

        on_progress(**info) is called with chunks_done, chunks_total, chars_done, notice
        (set while waiting to retry a failed chunk, else None), and chars_resumed /
        chunks_resumed (what earlier runs had already finished).

        With `parts_dir`, each finished part is kept there (written atomically, under a
        manifest naming the exact text/voice/chunk size it belongs to). If synthesis
        fails or the process dies, calling again with the same arguments reuses those
        parts and only synthesizes the rest. The folder is deleted once the audio is
        joined. Without it, parts live in a temporary folder that is always removed.
        """
        backend = self._engine(engine)
        report = on_progress or (lambda **info: None)

        chunks = split_text(text, self.settings.tts_chunk_chars)
        if not chunks:
            raise ValueError("No text to synthesize")
        logger.info("Synthesizing %d characters in %d part(s) with %s", len(text), len(chunks), backend.id)

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        final_path = output_dir / f"speech_{uuid.uuid4()}.{backend.extension}"

        if parts_dir is None:
            with tempfile.TemporaryDirectory(dir=output_dir, prefix=".parts-") as temp_dir:
                self._synthesize_parts(backend, chunks, voice, Path(temp_dir), final_path, report)
        else:
            self._synthesize_parts(backend, chunks, voice, Path(parts_dir), final_path, report)
            shutil.rmtree(parts_dir, ignore_errors=True)   # only reached when everything succeeded

        logger.info("Generated speech: %s", final_path)
        return str(final_path)

    def _synthesize_parts(self, backend, chunks, voice, work_dir, final_path, report):
        total = len(chunks)
        work_dir.mkdir(parents=True, exist_ok=True)
        parts = [work_dir / f"part_{i:05d}.{backend.extension}" for i in range(1, total + 1)]
        reusable = self._reusable_parts(work_dir, parts, self._plan_key(backend, voice, chunks))

        resumed_chars = sum(len(chunks[i]) for i in reusable)
        state = {"done": len(reusable), "chars": resumed_chars}
        if reusable:
            logger.info("Reusing %d of %d finished part(s) from an earlier run", len(reusable), total)

        def progress(notice=None):
            report(chunks_done=state["done"], chunks_total=total, chars_done=state["chars"],
                   chars_resumed=resumed_chars, chunks_resumed=len(reusable), notice=notice)

        progress()
        for i, chunk in enumerate(chunks):
            if i in reusable:
                continue
            self._synthesize_chunk(backend, chunk, voice, parts[i], i + 1, total, progress)
            state["done"] += 1
            state["chars"] += len(chunk)
            progress()

        if total == 1:
            shutil.move(str(parts[0]), final_path)
        else:
            concatenate_audio(parts, final_path)

    def _plan_key(self, backend, voice, chunks):
        """Identifies one synthesis plan: parts only fit the exact text, voice and chunk size they were made for"""
        digest = hashlib.sha256()
        for field in (backend.id, voice or "default", str(self.settings.tts_chunk_chars), *chunks):
            digest.update(field.encode())
            digest.update(b"\0")
        return digest.hexdigest()

    @staticmethod
    def _reusable_parts(work_dir, parts, key):
        """Indexes of finished parts from an earlier run of the same plan (others are discarded)"""
        manifest = work_dir / MANIFEST
        try:
            stored = json.loads(manifest.read_text()).get("key")
        except (OSError, ValueError, AttributeError):
            stored = None

        shutil.rmtree(work_dir / INFLIGHT, ignore_errors=True)   # a half-written part is never reused
        if stored != key:
            for leftover in work_dir.iterdir():
                shutil.rmtree(leftover, ignore_errors=True) if leftover.is_dir() else leftover.unlink()
            tmp = work_dir / f".{MANIFEST}.tmp"
            tmp.write_text(json.dumps({"key": key}))
            os.replace(tmp, manifest)
            return set()
        return {i for i, part in enumerate(parts) if part.is_file() and part.stat().st_size > 0}

    def _synthesize_chunk(self, backend, chunk, voice, part, index, total, progress):
        settings = self.settings
        inflight = part.parent / INFLIGHT / part.name   # written here, moved to `part` only when complete
        inflight.parent.mkdir(exist_ok=True)

        def on_retry(attempt, delay, error):
            progress(notice=f"{_describe_failure(backend.label, error)} - retrying in "
                            f"{delay:.0f} s (retry {attempt} of {settings.tts_max_retries})")

        try:
            call_with_backoff(
                lambda: backend.synthesize_chunk(chunk, voice, inflight),
                retry_on=backend.retry_on,
                max_retries=settings.tts_max_retries,
                base_seconds=settings.tts_backoff_base_seconds,
                max_seconds=settings.tts_backoff_max_seconds,
                on_retry=on_retry,
            )
        except backend.retry_on as e:
            raise TTSError(f"{_describe_failure(backend.label, e)}: gave up on part {index} of "
                           f"{total} after {settings.tts_max_retries} retries ({e})") from e
        os.replace(inflight, part)
