"""Audio post-processing (speed, volume, MP3 export) and joining of synthesized parts"""

import logging
import shutil
import wave
from pathlib import Path

from pydub import AudioSegment

logger = logging.getLogger(__name__)

# Check if ffmpeg is available
FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def concatenate_audio(parts, destination):
    """Join audio files of the same format into one file, without needing ffmpeg.

    MP3 frames are self-contained, so MP3 parts can simply be appended; WAV parts are
    merged through the wave module (they must share one sample format).
    """
    destination = Path(destination)
    kind = destination.suffix.lower()

    if kind == ".mp3":
        with open(destination, "wb") as out:
            for part in parts:
                with open(part, "rb") as source:
                    shutil.copyfileobj(source, out)
    elif kind == ".wav":
        with wave.open(str(destination), "wb") as out:
            for index, part in enumerate(parts):
                with wave.open(str(part), "rb") as source:
                    if index == 0:
                        out.setparams(source.getparams())
                    out.writeframes(source.readframes(source.getnframes()))
    else:
        raise ValueError(f"Can't join {kind or 'unknown'} audio parts")
    return destination


class AudioProcessor:
    """Post-process synthesized audio"""

    def __init__(self, target_loudness_dbfs=-20.0):
        self.target_loudness_dbfs = target_loudness_dbfs

    def process_audio(self, audio_path, speed=1.0, normalize=True, format="mp3"):
        """Adjust speed, normalize volume and export (MP3 by default).

        Without ffmpeg, pydub can't read MP3 or export MP3, so the audio is kept
        exactly as the synthesizer produced it rather than failing the whole job.

        Returns the path of the processed file (the input path if it was kept as is).
        """
        audio_path = Path(audio_path)

        if not FFMPEG_AVAILABLE and not (audio_path.suffix.lower() == ".wav" and format == "wav"):
            logger.warning("ffmpeg not installed - keeping audio as generated "
                           "(no speed or volume adjustment)")
            return str(audio_path)

        output_path = audio_path.parent / f"{audio_path.stem}_processed.{format}"
        file_format = audio_path.suffix.lstrip(".").lower()
        try:
            sound = AudioSegment.from_file(str(audio_path), format=file_format)
            if speed != 1.0:
                if FFMPEG_AVAILABLE:
                    sound = self._adjust_speed(sound, speed)
                else:
                    logger.warning("Speed adjustment skipped (ffmpeg not installed)")
            if normalize:
                sound = self._normalize_volume(sound)
            sound.export(str(output_path), format=format)
        except Exception as e:
            logger.error("Audio processing failed (%s); falling back to plain conversion", e)
            sound = AudioSegment.from_file(str(audio_path), format=file_format)
            sound.export(str(output_path), format=format)

        logger.info("Processed audio saved: %s", output_path)
        return str(output_path)

    @staticmethod
    def _adjust_speed(sound, speed_factor):
        """Speed up (or slow down) playback by resampling"""
        try:
            faster = sound._spawn(sound.raw_data,
                                  overrides={"frame_rate": int(sound.frame_rate * speed_factor)})
            return faster.set_frame_rate(sound.frame_rate)
        except Exception as e:
            logger.warning("Speed adjustment failed, keeping original speed: %s", e)
            return sound

    def _normalize_volume(self, sound):
        """Bring the audio to the target loudness"""
        try:
            gain = self.target_loudness_dbfs - sound.dBFS
            return sound.apply_gain(gain) if gain != 0 else sound
        except Exception as e:
            logger.warning("Normalization failed: %s", e)
            return sound
