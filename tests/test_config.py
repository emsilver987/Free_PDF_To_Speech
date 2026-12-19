import pytest

from backend import config
from backend.config import DEFAULTS_FILE, ConfigError, Settings, read_env_file


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


# --- .env.example: the single home of every setting and default ----------------------------

def test_the_shipped_defaults_load_and_validate():
    values = read_env_file(DEFAULTS_FILE)
    settings = Settings.from_env({})
    assert settings.backend_port == int(values["BACKEND_PORT"])
    assert settings.speed_max == float(values["SPEED_MAX"])
    assert settings.jobs_dir == config.PROJECT_ROOT / values["JOBS_DIR"]


def test_every_setting_the_code_reads_is_in_the_defaults_file(tmp_path):
    """Remove each key from a copy of the defaults: loading must name exactly that key"""
    values = read_env_file(DEFAULTS_FILE)
    for key in values:
        copy = write(tmp_path, "defaults", "\n".join(f"{k}={v}" for k, v in values.items() if k != key))
        with pytest.raises(ConfigError, match=f"{key} is missing"):
            Settings.from_env({}, defaults_file=copy)


def test_the_code_does_not_repeat_the_defaults():
    source = (config.PROJECT_ROOT / "backend" / "config.py").read_text()
    assert "ENV_DEFAULTS" not in source and "5000" not in source


def test_missing_defaults_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="git checkout .env.example"):
        Settings.from_env({}, defaults_file=tmp_path / "nope")


# --- layering: defaults < .env < environment ------------------------------------------------

def test_users_env_file_overrides_defaults_and_unset_keys_fall_back(tmp_path):
    env = write(tmp_path, ".env", "BACKEND_PORT=7001\n")
    s = Settings.from_env({}, env_file=env)
    assert s.backend_port == 7001
    assert s.frontend_port == int(read_env_file(DEFAULTS_FILE)["FRONTEND_PORT"])   # not in .env


def test_a_missing_user_env_file_is_fine(tmp_path):
    assert Settings.from_env({}, env_file=tmp_path / "absent").backend_port == 5000


def test_overrides_beat_both_files(tmp_path):
    env = write(tmp_path, ".env", "BACKEND_PORT=7001\n")
    s = Settings.from_env({"BACKEND_PORT": "6000", "JOBS_DIR": str(tmp_path), "LOG_FILE": "",
                           "LOG_LEVEL": "debug", "SPEED_MAX": "3"}, env_file=env)
    assert s.backend_port == 6000
    assert s.jobs_dir == tmp_path
    assert s.log_file is None
    assert s.log_level == "DEBUG"
    assert s.speed_max == 3.0


def test_real_environment_variables_are_used_when_no_overrides_are_given(monkeypatch):
    monkeypatch.setenv("BACKEND_PORT", "9999")
    assert Settings.from_env().backend_port == 9999


def test_env_file_parsing(tmp_path):
    path = write(tmp_path, "f", "# comment\n\nHOST=10.0.0.1\nBACKEND_PORT = 7000\nLOG_FILE=\"x.log\"\nbroken line\n")
    assert read_env_file(path) == {"HOST": "10.0.0.1", "BACKEND_PORT": "7000", "LOG_FILE": "x.log"}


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


@pytest.mark.parametrize("value, expected", [
    ("true", True), ("True", True), ("yes", True), ("on", True), ("1", True),
    ("false", False), ("FALSE", False), ("no", False), ("off", False), ("0", False),
])
def test_text_cleanup_accepts_the_usual_spellings_of_a_boolean(value, expected):
    assert Settings.from_env({"TEXT_CLEANUP": value}).text_cleanup is expected


def test_text_cleanup_is_on_by_default():
    assert Settings.from_env({}).text_cleanup is True


def test_text_cleanup_rejects_anything_else():
    with pytest.raises(ConfigError, match="TEXT_CLEANUP must be true or false, got 'maybe'"):
        Settings.from_env({"TEXT_CLEANUP": "maybe"})


# --- the tracked defaults must never hold private values ---------------------------------------

def test_env_is_ignored_and_example_is_tracked():
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=config.PROJECT_ROOT, capture_output=True, text=True)

    assert git("check-ignore", ".env").returncode == 0           # .env can't be committed by accident
    assert git("ls-files", "--error-unmatch", ".env").returncode != 0
    assert git("ls-files", "--error-unmatch", ".env.example").returncode == 0
