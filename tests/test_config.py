import os
import re
from pathlib import Path

import pytest

from backend import config
from backend.config import ENV_DEFAULTS, ConfigError, Settings

ROOT = Path(__file__).resolve().parent.parent


def test_defaults():
    s = Settings.from_env({})
    assert (s.host, s.backend_port, s.frontend_port) == ("0.0.0.0", 5000, 8080)
    assert s.jobs_dir == config.PROJECT_ROOT / "jobs"
    assert s.log_file == config.PROJECT_ROOT / "logs" / "document_to_speech.log"
    assert (s.speed_min, s.speed_max, s.default_speed) == (0.5, 2.0, 1.0)
    assert s.max_upload_bytes == 100 * 1024 * 1024
    assert s.tts_chunk_chars == 1000 and s.tts_max_retries == 5
    assert s.default_engine == "gtts"


def test_overrides_and_absolute_paths(tmp_path):
    s = Settings.from_env({"BACKEND_PORT": "6000", "JOBS_DIR": str(tmp_path), "LOG_FILE": "",
                           "LOG_LEVEL": "debug", "SPEED_MAX": "3"})
    assert s.backend_port == 6000
    assert s.jobs_dir == tmp_path
    assert s.log_file is None
    assert s.log_level == "DEBUG"
    assert s.speed_max == 3.0


@pytest.mark.parametrize("key, value, fragment", [
    ("BACKEND_PORT", "abc", "must be a number"),
    ("BACKEND_PORT", "0", "at least 1"),
    ("FRONTEND_PORT", "70000", "at most 65535"),
    ("SPEED_MIN", "nan", "finite"),
    ("SPEED_MAX", "0.2", "at least 0.5"),          # below SPEED_MIN
    ("DEFAULT_SPEED", "5", "at most 2.0"),
    ("TTS_CHUNK_CHARS", "10", "at least 50"),
    ("TTS_MAX_RETRIES", "-1", "at least 0"),
    ("TTS_BACKOFF_MAX_SECONDS", "1", "at least 2"),  # below the base delay
    ("SYSTEM_TTS_VOLUME", "2", "at most 1"),
    ("LOG_LEVEL", "LOUD", "LOG_LEVEL must be one of"),
])
def test_invalid_values_are_rejected_with_the_setting_name(key, value, fragment):
    with pytest.raises(ConfigError, match=f"{key}.*{fragment}|{fragment}"):
        Settings.from_env({key: value})


def test_env_file_fills_missing_variables_only(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\n\nHOST=10.0.0.1\nBACKEND_PORT = 7000\nLOG_FILE=\"x.log\"\nbroken line\n")
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("LOG_FILE", raising=False)
    monkeypatch.setenv("BACKEND_PORT", "9999")  # a real variable beats .env

    config.load_env_file(env_file)
    try:
        s = Settings.from_env(None)
        assert s.host == "10.0.0.1"
        assert s.backend_port == 9999
        assert s.log_file == config.PROJECT_ROOT / "x.log"   # quotes stripped
    finally:
        # load_env_file wrote these straight into os.environ; remove them for the other tests
        os.environ.pop("HOST", None)
        os.environ.pop("LOG_FILE", None)


def test_missing_env_file_is_fine(tmp_path):
    config.load_env_file(tmp_path / "nope.env")


def test_setup_script_writes_the_same_defaults_as_the_code():
    """SETUP.sh creates .env from a block of KEY=VALUE lines; it must match ENV_DEFAULTS"""
    script = (ROOT / "SETUP.sh").read_text()
    block = re.search(r"<<'ENV_DEFAULTS'\n(.*?)\nENV_DEFAULTS\n", script, re.S).group(1)
    in_script = dict(line.split("=", 1) for line in block.splitlines()
                     if line and not line.startswith("#"))
    in_script = {k: v.split("#")[0].strip() for k, v in in_script.items()}
    assert in_script == ENV_DEFAULTS
