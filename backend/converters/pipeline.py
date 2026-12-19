"""End-to-end document -> audio conversion, run by the job queue"""

import logging
import tempfile
from pathlib import Path

from .audio_processor import AudioProcessor
from .cancellation import JobCancelled
from .document_processor import DocumentProcessor
from .tts_engine import TTSEngine

logger = logging.getLogger(__name__)

# Stages reported through on_progress, in order
STAGE_EXTRACTING = "extracting"
STAGE_SYNTHESIZING = "synthesizing"
STAGE_FINISHING = "finishing_audio"


def convert_document(file_path, engine, voice, speed, output_dir, settings, on_progress=None,
                     cancel_event=None):
    """Extract text, synthesize speech and post-process. Returns the final audio path.

    on_progress(stage, **info) is called as the work advances. While synthesizing it
    is called for every chunk, with text_chars, chunks_done, chunks_total, chars_done
    and notice, so callers can show real progress and estimate the time left.

    If `cancel_event` (a threading.Event) is set, the conversion stops at the next
    chunk (or before audio post-processing) by raising JobCancelled.
    """
    report = on_progress or (lambda stage, **info: None)

    report(STAGE_EXTRACTING)
    logger.info("Extracting text from %s", file_path)
    text = DocumentProcessor(ocr_scale=settings.ocr_scale).extract_text(file_path)

    audio_path = TTSEngine(settings).synthesize(
        text, engine=engine, voice=voice, output_dir=output_dir,
        on_progress=lambda **info: report(STAGE_SYNTHESIZING, text_chars=len(text), **info),
        cancel_event=cancel_event,
    )

    if cancel_event is not None and cancel_event.is_set():
        Path(audio_path).unlink(missing_ok=True)
        raise JobCancelled()
    report(STAGE_FINISHING)
    final_path = AudioProcessor(settings.target_loudness_dbfs).process_audio(audio_path, speed=speed)
    if Path(final_path).resolve() != Path(audio_path).resolve():
        Path(audio_path).unlink(missing_ok=True)  # raw synthesizer output no longer needed
    return final_path


def make_sample(settings, engine, voice, speed):
    """A few seconds of audio to preview an engine/voice/speed. Returns (audio bytes, file suffix).

    Retries only once on a rate limit: a button press shouldn't hang for a minute.
    """
    tts = TTSEngine(settings)
    with tempfile.TemporaryDirectory(prefix="sample-") as work_dir:
        raw = tts.synthesize(tts.sample_text(engine, voice), engine=engine, voice=voice,
                             output_dir=work_dir, max_retries=1)
        final = AudioProcessor(settings.target_loudness_dbfs).process_audio(raw, speed=speed)
        return Path(final).read_bytes(), Path(final).suffix
