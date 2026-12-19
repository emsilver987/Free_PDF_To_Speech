"""All settings, read at runtime from .env.example (the defaults), .env (yours) and the
environment, in that order of increasing priority.

The values live only in those files; nothing is repeated here. SETUP.sh copies
.env.example to .env. A real environment variable overrides both for one run
(start.sh uses this to move to a free port without touching a file).
"""

import math
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULTS_FILE = PROJECT_ROOT / ".env.example"
ENV_FILE = PROJECT_ROOT / ".env"

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(ValueError):
    """A setting has a value the program can't use"""


def read_env_file(path, required=True):
    """KEY=VALUE pairs from a .env-style file (comments and blank lines skipped, quotes stripped)

    A missing file is an error when `required`, otherwise just empty.
    """
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        if not required:
            return {}
        raise ConfigError(f"Settings file not found: {path}. "
                          "Restore it with `git checkout .env.example`.") from None
    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _get(env, key):
    try:
        return env[key].strip()
    except KeyError:
        raise ConfigError(f"{key} is missing - add it to {DEFAULTS_FILE}") from None


def _number(env, key, kind, minimum=None, maximum=None):
    raw = _get(env, key)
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


_TRUE = ("true", "yes", "on", "1")
_FALSE = ("false", "no", "off", "0")


def _boolean(env, key):
    raw = _get(env, key)
    if raw.lower() in _TRUE:
        return True
    if raw.lower() in _FALSE:
        return False
    raise ConfigError(f"{key} must be true or false, got {raw!r}")


def _path(env, key):
    raw = _get(env, key)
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
    text_cleanup: bool
    ocr_scale: float
    target_loudness_dbfs: float
    system_tts_rate: int
    system_tts_volume: float

    @classmethod
    def from_env(cls, overrides=None, env_file=None, defaults_file=None):
        """Settings: defaults file, then the user's .env, then `overrides`.

        `overrides` defaults to the real environment variables; tests pass a dict of
        their own so the environment can't leak in.
        """
        environ = {
            **read_env_file(DEFAULTS_FILE if defaults_file is None else defaults_file),
            **read_env_file(ENV_FILE if env_file is None else env_file, required=False),
            **(os.environ if overrides is None else overrides),
        }

        log_level = _get(environ, "LOG_LEVEL").upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, got {log_level!r}")

        speed_min = _number(environ, "SPEED_MIN", float, minimum=0.1)
        speed_max = _number(environ, "SPEED_MAX", float, minimum=speed_min)
        default_speed = _number(environ, "DEFAULT_SPEED", float, minimum=speed_min, maximum=speed_max)
        backoff_base = _number(environ, "TTS_BACKOFF_BASE_SECONDS", float, minimum=0)

        return cls(
            host=_get(environ, "HOST"),
            backend_port=_number(environ, "BACKEND_PORT", int, minimum=1, maximum=65535),
            frontend_port=_number(environ, "FRONTEND_PORT", int, minimum=1, maximum=65535),
            jobs_dir=_path(environ, "JOBS_DIR"),
            log_level=log_level,
            log_file=_path(environ, "LOG_FILE"),
            max_upload_mb=_number(environ, "MAX_UPLOAD_MB", int, minimum=1),
            default_engine=_get(environ, "DEFAULT_ENGINE"),
            speed_min=speed_min,
            speed_max=speed_max,
            default_speed=default_speed,
            tts_chunk_chars=_number(environ, "TTS_CHUNK_CHARS", int, minimum=50),
            tts_max_retries=_number(environ, "TTS_MAX_RETRIES", int, minimum=0),
            tts_backoff_base_seconds=backoff_base,
            tts_backoff_max_seconds=_number(environ, "TTS_BACKOFF_MAX_SECONDS", float, minimum=backoff_base),
            text_cleanup=_boolean(environ, "TEXT_CLEANUP"),
            ocr_scale=_number(environ, "OCR_SCALE", float, minimum=0.5),
            target_loudness_dbfs=_number(environ, "TARGET_LOUDNESS_DBFS", float, maximum=0),
            system_tts_rate=_number(environ, "SYSTEM_TTS_RATE", int, minimum=50),
            system_tts_volume=_number(environ, "SYSTEM_TTS_VOLUME", float, minimum=0, maximum=1),
        )

    @property
    def max_upload_bytes(self):
        return self.max_upload_mb * 1024 * 1024
