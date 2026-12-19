"""End-to-end document -> audio conversion, run by the job queue"""

import logging
from pathlib import Path

from .audio_processor import AudioProcessor
from .document_processor import DocumentProcessor
from .text_cleanup import clean_text, flatten_pages
from .tts_engine import TTSEngine

logger = logging.getLogger(__name__)

# Stages reported through on_progress, in order
STAGE_EXTRACTING = "extracting"
STAGE_SYNTHESIZING = "synthesizing"
STAGE_FINISHING = "finishing_audio"

PARTS_DIR = "parts"   # in the job folder: finished audio parts, kept so a failed job can resume


def _language(engine, voice):
    """Language code of the voice: a Google voice id is one; system voices are assumed English"""
    return voice.lower() if engine == "gtts" and voice and voice != "default" else "en"


def convert_document(file_path, engine, voice, speed, output_dir, settings, on_progress=None):
    """Extract text, synthesize speech and post-process. Returns the final audio path.

    on_progress(stage, **info) is called as the work advances. While synthesizing it
    is called for every chunk, with text_chars, chunks_done, chunks_total, chars_done,
    chars_resumed, chunks_resumed and notice, so callers can show real progress and estimate the time left.
    """
    report = on_progress or (lambda stage, **info: None)

    report(STAGE_EXTRACTING)
    logger.info("Extracting text from %s", file_path)
    text = DocumentProcessor(ocr_scale=settings.ocr_scale).extract_text(file_path)
    text = clean_text(text, _language(engine, voice)) if settings.text_cleanup else flatten_pages(text)

    audio_path = TTSEngine(settings).synthesize(
        text, engine=engine, voice=voice, output_dir=output_dir,
        on_progress=lambda **info: report(STAGE_SYNTHESIZING, text_chars=len(text), **info),
        parts_dir=Path(output_dir) / PARTS_DIR,
    )

    report(STAGE_FINISHING)
    final_path = AudioProcessor(settings.target_loudness_dbfs).process_audio(audio_path, speed=speed)
    if Path(final_path).resolve() != Path(audio_path).resolve():
        Path(audio_path).unlink(missing_ok=True)  # raw synthesizer output no longer needed
    return final_path
