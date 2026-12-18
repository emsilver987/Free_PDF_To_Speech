"""End-to-end document -> audio conversion, shared by sync requests and the job queue"""

import logging
from pathlib import Path

from .document_processor import DocumentProcessor
from .tts_engine import TTSEngine
from .audio_processor import AudioProcessor

logger = logging.getLogger(__name__)

# Stages reported through on_progress, in order
STAGE_EXTRACTING = "extracting"
STAGE_SYNTHESIZING = "synthesizing"
STAGE_FINISHING = "finishing_audio"


def convert_document(file_path, engine, voice, speed, output_dir, on_progress=None):
    """Extract text, synthesize speech and post-process. Returns the final audio path.

    on_progress(stage, **info) is called as each stage starts; the synthesizing stage
    includes text_chars so callers can estimate how long the rest will take.
    """
    report = on_progress or (lambda stage, **info: None)

    report(STAGE_EXTRACTING)
    logger.info(f"Extracting text from {file_path}")
    text = DocumentProcessor().extract_text(file_path)

    report(STAGE_SYNTHESIZING, text_chars=len(text))
    logger.info(f"Synthesizing {len(text)} characters with {engine}")
    audio_path = TTSEngine().synthesize(text, engine=engine, voice=voice, output_dir=output_dir)

    report(STAGE_FINISHING)
    final_path = AudioProcessor().process_audio(audio_path, speed=speed)
    if Path(final_path).resolve() != Path(audio_path).resolve():
        Path(audio_path).unlink(missing_ok=True)  # raw synthesizer output no longer needed
    return final_path
