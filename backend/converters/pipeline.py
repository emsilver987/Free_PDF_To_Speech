"""End-to-end document -> audio conversion, shared by sync requests and the job queue"""

import logging

from .document_processor import DocumentProcessor
from .tts_engine import TTSEngine
from .audio_processor import AudioProcessor

logger = logging.getLogger(__name__)


def convert_document(file_path, engine, voice, speed, output_dir):
    """Extract text, synthesize speech and post-process. Returns the final audio path."""
    logger.info(f"Extracting text from {file_path}")
    text = DocumentProcessor().extract_text(file_path)

    logger.info(f"Synthesizing {len(text)} characters with {engine}")
    audio_path = TTSEngine().synthesize(text, engine=engine, voice=voice, output_dir=output_dir)

    return AudioProcessor().process_audio(audio_path, speed=speed)
