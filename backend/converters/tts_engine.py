"""TTS engine abstraction supporting multiple providers"""

from gtts import gTTS
import pyttsx3
from pathlib import Path
import logging
import uuid

logger = logging.getLogger(__name__)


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


class TTSEngine:
    """Unified interface for multiple TTS engines"""
    
    def __init__(self):
        self.engines = {
            "gtts": self._gtts,
            "system": self._pyttsx3,
            # "elevenlabs": self._elevenlabs,  # TODO: requires API key
            # "coqui": self._coqui_tts,  # TODO: requires model download
        }
    
    def get_voices(self, engine="gtts"):
        """Get available voices for an engine"""
        if engine == "gtts":
            return [
                {"id": "en", "name": "English (Google TTS)", "lang": "en", "default": True},
                {"id": "es", "name": "Spanish", "lang": "es"},
                {"id": "fr", "name": "French", "lang": "fr"},
                {"id": "de", "name": "German", "lang": "de"},
                {"id": "it", "name": "Italian", "lang": "it"},
                {"id": "pt", "name": "Portuguese", "lang": "pt"},
                {"id": "ja", "name": "Japanese", "lang": "ja"},
            ]
        
        elif engine == "system":
            try:
                engine_obj = pyttsx3.init()
                voices = engine_obj.getProperty("voices")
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
                logger.error(f"Failed to get system voices: {str(e)}")
            
            # Fallback for system TTS if detection fails
            return [
                {"id": "default", "name": "System Default Voice", "default": True}
            ]
        
        return []
    
    def synthesize(self, text, engine="gtts", voice=None, output_dir=None):
        """
        Synthesize text to speech
        
        Args:
            text: Text to convert
            engine: TTS engine (gtts, system, elevenlabs, coqui)
            voice: Voice ID or language code
            output_dir: Directory to save output
            
        Returns:
            Path to generated audio file
        """
        if output_dir is None:
            output_dir = Path("outputs")
        
        output_dir = Path(output_dir)
        output_dir.mkdir(exist_ok=True)
        
        if engine not in self.engines:
            raise ValueError(f"Unknown engine: {engine}")
        
        return self.engines[engine](text, voice, output_dir)
    
    def _gtts(self, text, voice=None, output_dir=None):
        """Google TTS synthesis"""
        # Use provided voice/lang, or default to English
        lang = voice if voice and voice != "default" else "en"
        output_file = Path(output_dir) / f"speech_{uuid.uuid4()}.mp3"
        
        try:
            tts = gTTS(text, lang=lang, slow=False)
            tts.save(str(output_file))
            logger.info(f"Generated speech: {output_file} (lang: {lang})")
            return str(output_file)
        except Exception as e:
            logger.error(f"gTTS failed: {str(e)}")
            raise
    
    def _pyttsx3(self, text, voice=None, output_dir=None):
        """System TTS (Windows/macOS/Linux)"""
        output_file = Path(output_dir) / f"speech_{uuid.uuid4()}.wav"
        
        try:
            engine = pyttsx3.init()
            
            # Use the requested voice; otherwise English (the OS default isn't always English)
            if not voice or voice == "default":
                english = pick_english_voice(engine.getProperty("voices") or [])
                voice = english.id if english else None
            if voice:
                try:
                    engine.setProperty("voice", voice)
                except Exception as e:
                    logger.warning(f"Could not set voice {voice}, using default: {str(e)}")
            
            # Configure speech rate
            engine.setProperty("rate", 150)  # Words per minute
            engine.setProperty("volume", 0.9)
            
            # Save to file
            engine.save_to_file(text, str(output_file))
            engine.runAndWait()
            
            logger.info(f"Generated speech: {output_file}")
            return str(output_file)
        except Exception as e:
            logger.error(f"pyttsx3 failed: {str(e)}")
            raise
    
    def _elevenlabs(self, text, voice=None, output_dir=None):
        """
        ElevenLabs TTS (high quality, requires API key)
        TODO: Requires ELEVENLABS_API_KEY environment variable
        """
        raise NotImplementedError("ElevenLabs support coming soon. Requires API key setup.")
    
    def _coqui_tts(self, text, voice=None, output_dir=None):
        """
        Coqui TTS (open-source, offline)
        TODO: Requires model download and GPU (optional but recommended)
        """
        raise NotImplementedError("Coqui TTS support coming soon. Requires model setup.")
