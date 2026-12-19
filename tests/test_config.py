import pytest

from backend import config
from backend.config import ENV_FILE, ConfigError, Settings, read_env_file


def write_env(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text)
    return path


# --- the real .env: the single home of every setting and default ---------------------------

def test_the_shipped_env_file_loads_and_validates():
    values = read_env_file(ENV_FILE)
    settings = Settings.from_env({})
    assert settings.backend_port == int(values["BACKEND_PORT"])
    assert settings.speed_max == float(values["SPEED_MAX"])
    assert settings.jobs_dir == config.PROJECT_ROOT / values["JOBS_DIR"]


def test_every_setting_the_code_reads_is_in_the_env_file(tmp_path):
    """Remove each key from a copy of .env: loading must name exactly that key"""
    values = read_env_file(ENV_FILE)
    for key in values:
        copy = write_env(tmp_path, "\n".join(f"{k}={v}" for k, v in values.items() if k != key))
        with pytest.raises(ConfigError, match=f"{key} is missing"):
            Settings.from_env({}, env_file=copy)


def test_the_code_does_not_repeat_the_defaults():
    source = (config.PROJECT_ROOT / "backend" / "config.py").read_text()
    assert "ENV_DEFAULTS" not in source and "5000" not in source


# --- reading and overriding ----------------------------------------------------------------

def test_env_file_parsing(tmp_path):
    path = write_env(tmp_path, "# comment\n\nHOST=10.0.0.1\nBACKEND_PORT = 7000\nLOG_FILE=\"x.log\"\nbroken line\n")
    assert read_env_file(path) == {"HOST": "10.0.0.1", "BACKEND_PORT": "7000", "LOG_FILE": "x.log"}


def test_missing_env_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="git checkout .env"):
        read_env_file(tmp_path / "nope.env")


def test_overrides_beat_the_file(tmp_path):
    s = Settings.from_env({"BACKEND_PORT": "6000", "JOBS_DIR": str(tmp_path), "LOG_FILE": "",
                           "LOG_LEVEL": "debug", "SPEED_MAX": "3"})
    assert s.backend_port == 6000
    assert s.jobs_dir == tmp_path
    assert s.log_file is None
    assert s.log_level == "DEBUG"
    assert s.speed_max == 3.0


def test_real_environment_variables_override_the_file(monkeypatch):
    monkeypatch.setenv("BACKEND_PORT", "9999")
    assert Settings.from_env().backend_port == 9999       # no overrides given -> os.environ


def test_relative_paths_are_resolved_against_the_project_folder():
    assert Settings.from_env({"LOG_FILE": "logs/x.log"}).log_file == config.PROJECT_ROOT / "logs" / "x.log"


@pytest.mark.parametrize("key, value, fragment", [
    ("BACKEND_PORT", "abc", "must be a number"),
    ("BACKEND_PORT", "0", "at least 1"),
    ("FRONTEND_PORT", "70000", "at most 65535"),
    ("SPEED_MIN", "nan", "finite"),
    ("SPEED_MAX", "0.05", "at least"),               # below SPEED_MIN
    ("DEFAULT_SPEED", "50", "at most"),
    ("TTS_CHUNK_CHARS", "10", "at least 50"),
    ("TTS_MAX_RETRIES", "-1", "at least 0"),
    ("TTS_BACKOFF_MAX_SECONDS", "-5", "at least"),   # below the base delay
    ("SYSTEM_TTS_VOLUME", "2", "at most 1"),
    ("LOG_LEVEL", "LOUD", "LOG_LEVEL must be one of"),
])
def test_invalid_values_are_rejected_with_the_setting_name(key, value, fragment):
    with pytest.raises(ConfigError, match=fragment):
        Settings.from_env({key: value})
