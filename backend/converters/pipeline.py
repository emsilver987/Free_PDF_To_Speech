"""End-to-end document -> audio conversion, run by the job queue"""

import logging
from pathlib import Path

from .audio_processor import AudioProcessor
from .document_processor import DocumentProcessor
from .tts_engine import TTSEngine

logger = logging.getLogger(__name__)

# Stages reported through on_progress, in order
STAGE_EXTRACTING = "extracting"
STAGE_SYNTHESIZING = "synthesizing"
STAGE_FINISHING = "finishing_audio"


def convert_document(file_path, engine, voice, speed, output_dir, settings, on_progress=None):
    """Extract text, synthesize speech and post-process. Returns the final audio path.

    on_progress(stage, **info) is called as the work advances. While synthesizing it
    is called for every chunk, with text_chars, chunks_done, chunks_total, chars_done
    and notice, so callers can show real progress and estimate the time left.
    """
    report = on_progress or (lambda stage, **info: None)

    report(STAGE_EXTRACTING)
    logger.info("Extracting text from %s", file_path)
    text = DocumentProcessor(ocr_scale=settings.ocr_scale).extract_text(file_path)

    audio_path = TTSEngine(settings).synthesize(
        text, engine=engine, voice=voice, output_dir=output_dir,
        on_progress=lambda **info: report(STAGE_SYNTHESIZING, text_chars=len(text), **info),
    )

    report(STAGE_FINISHING)
    final_path = AudioProcessor(settings.target_loudness_dbfs).process_audio(audio_path, speed=speed)
    if Path(final_path).resolve() != Path(audio_path).resolve():
        Path(audio_path).unlink(missing_ok=True)  # raw synthesizer output no longer needed
    return final_path
