"""All settings, read from the environment (and the project's .env file).

SETUP.sh writes a .env containing ENV_DEFAULTS; edit that file to change a setting.
A real environment variable always wins over .env, so start.sh can pick a free port
for one run without touching the file.
"""

import math
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# Every setting and its default. SETUP.sh writes these same values into .env
# (tests/test_config.py fails if the two drift apart).
ENV_DEFAULTS = {
    "HOST": "0.0.0.0",
    "BACKEND_PORT": "5000",
    "FRONTEND_PORT": "8080",
    "JOBS_DIR": "jobs",
    "LOG_LEVEL": "INFO",
    "LOG_FILE": "logs/document_to_speech.log",   # empty = log to the console only
    "MAX_UPLOAD_MB": "100",
    "DEFAULT_ENGINE": "gtts",
    "SPEED_MIN": "0.5",
    "SPEED_MAX": "2.0",
    "DEFAULT_SPEED": "1.0",
    "TTS_CHUNK_CHARS": "1000",                   # text is sent to the TTS engine in pieces this big
    "TTS_MAX_RETRIES": "5",                      # per piece, on rate limits / network errors
    "TTS_BACKOFF_BASE_SECONDS": "2",             # wait 2, 4, 8, 16, ... seconds between retries
    "TTS_BACKOFF_MAX_SECONDS": "60",
    "OCR_SCALE": "1.7",
    "TARGET_LOUDNESS_DBFS": "-20",
    "SYSTEM_TTS_RATE": "150",                    # words per minute
    "SYSTEM_TTS_VOLUME": "0.9",
}

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(ValueError):
    """A setting has a value the program can't use"""


def load_env_file(path=ENV_FILE):
    """Copy KEY=VALUE lines from a .env file into os.environ (existing variables win)"""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


def _number(env, key, kind, minimum=None, maximum=None):
    raw = env.get(key, ENV_DEFAULTS[key]).strip()
    try:
        value = kind(raw)
    except ValueError:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from None
    if not math.isfinite(value):
        raise ConfigError(f"{key} must be a finite number, got {raw!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be at least {minimum}, got {raw}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{key} must be at most {maximum}, got {raw}")
    return value


def _path(env, key):
    raw = env.get(key, ENV_DEFAULTS[key]).strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    host: str
    backend_port: int
    frontend_port: int
    jobs_dir: Path
    log_level: str
    log_file: Path | None
    max_upload_mb: int
    default_engine: str
    speed_min: float
    speed_max: float
    default_speed: float
    tts_chunk_chars: int
    tts_max_retries: int
    tts_backoff_base_seconds: float
    tts_backoff_max_seconds: float
    ocr_scale: float
    target_loudness_dbfs: float
    system_tts_rate: int
    system_tts_volume: float

    @classmethod
    def from_env(cls, environ=None):
        """Settings from `environ` (default: the .env file plus real environment variables).

        A mapping passed in is used as-is, with defaults for anything missing.
        """
        if environ is None:
            load_env_file()
            environ = os.environ

        log_level = environ.get("LOG_LEVEL", ENV_DEFAULTS["LOG_LEVEL"]).strip().upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, got {log_level!r}")

        speed_min = _number(environ, "SPEED_MIN", float, minimum=0.1)
        speed_max = _number(environ, "SPEED_MAX", float, minimum=speed_min)
        default_speed = _number(environ, "DEFAULT_SPEED", float, minimum=speed_min, maximum=speed_max)
        backoff_base = _number(environ, "TTS_BACKOFF_BASE_SECONDS", float, minimum=0)

        return cls(
            host=environ.get("HOST", ENV_DEFAULTS["HOST"]).strip(),
            backend_port=_number(environ, "BACKEND_PORT", int, minimum=1, maximum=65535),
            frontend_port=_number(environ, "FRONTEND_PORT", int, minimum=1, maximum=65535),
            jobs_dir=_path(environ, "JOBS_DIR"),
            log_level=log_level,
            log_file=_path(environ, "LOG_FILE"),
            max_upload_mb=_number(environ, "MAX_UPLOAD_MB", int, minimum=1),
            default_engine=environ.get("DEFAULT_ENGINE", ENV_DEFAULTS["DEFAULT_ENGINE"]).strip(),
            speed_min=speed_min,
            speed_max=speed_max,
            default_speed=default_speed,
            tts_chunk_chars=_number(environ, "TTS_CHUNK_CHARS", int, minimum=50),
            tts_max_retries=_number(environ, "TTS_MAX_RETRIES", int, minimum=0),
            tts_backoff_base_seconds=backoff_base,
            tts_backoff_max_seconds=_number(environ, "TTS_BACKOFF_MAX_SECONDS", float, minimum=backoff_base),
            ocr_scale=_number(environ, "OCR_SCALE", float, minimum=0.5),
            target_loudness_dbfs=_number(environ, "TARGET_LOUDNESS_DBFS", float, maximum=0),
            system_tts_rate=_number(environ, "SYSTEM_TTS_RATE", int, minimum=50),
            system_tts_volume=_number(environ, "SYSTEM_TTS_VOLUME", float, minimum=0, maximum=1),
        )

    @property
    def max_upload_bytes(self):
        return self.max_upload_mb * 1024 * 1024
