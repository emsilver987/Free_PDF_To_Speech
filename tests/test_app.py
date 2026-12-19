import io
import threading
import time
from pathlib import Path

import pytest

from backend import app as app_module
from backend.converters import pipeline
from tests.conftest import epub_bytes


@pytest.fixture
def stub_speech(monkeypatch):
    """Replace synthesis and audio post-processing with fakes; yields (spoken, gate)"""
    spoken = []
    gate = threading.Event()   # clear it to hold a conversion "in progress"
    gate.set()

    def fake_synth(self, text, engine, voice, output_dir, on_progress=None, cancel_event=None,
                   max_retries=None):
        report = on_progress or (lambda **info: None)
        report(chunks_done=0, chunks_total=1, chars_done=0, notice=None)
        gate.wait(5)
        spoken.append((text, engine, voice))
        path = Path(output_dir) / f"speech_{len(spoken)}.mp3"
        path.write_bytes(b"ID3fake")
        report(chunks_done=1, chunks_total=1, chars_done=len(text), notice=None)
        return str(path)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)
    yield spoken, gate
    gate.set()   # never leave a worker waiting on a held conversion


@pytest.fixture
def client(settings, make_app, stub_speech):
    """Flask client on a fresh app (job store in tmp_path) with TTS stubbed out"""
    c = make_app(settings).test_client()
    c.spoken, c.gate = stub_speech
    c.settings = settings
    return c


def upload(client, name="a.txt", data=b"hello", **form):
    return client.post("/api/convert", data={"files": (io.BytesIO(data), name), **form},
                       content_type="multipart/form-data")


def upload_many(client, files, **form):
    return client.post("/api/convert",
                       data={"files": [(io.BytesIO(data), name) for name, data in files], **form},
                       content_type="multipart/form-data")


def wait_done(client, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# --- app factory --------------------------------------------------------------------

def test_importing_the_module_starts_nothing():
    assert not hasattr(app_module, "app")        # no module-level app, queue or worker thread


def test_each_app_has_its_own_job_store(make_settings, make_app, stub_speech, tmp_path):
    a = make_app(make_settings(JOBS_DIR=str(tmp_path / "a"))).test_client()
    b = make_app(make_settings(JOBS_DIR=str(tmp_path / "b"))).test_client()
    assert (tmp_path / "a").is_dir() and (tmp_path / "b").is_dir()
    upload(a)
    assert len(a.get("/api/jobs").json["jobs"]) == 1
    assert b.get("/api/jobs").json["jobs"] == []


def test_unexpected_errors_are_logged_and_returned_as_json(client, monkeypatch, caplog):
    def boom():
        raise RuntimeError("disk exploded")

    with monkeypatch.context() as broken:      # only for this request, so teardown can still list jobs
        broken.setattr(client.application.extensions["job_queue"], "list_jobs", boom)
        r = client.get("/api/jobs")
    assert r.status_code == 500 and "server log" in r.json["error"]
    assert "disk exploded" in caplog.text


def test_unknown_route_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and "error" in r.json


# --- info endpoints -------------------------------------------------------------------

def test_health_reports_features_and_formats(client, monkeypatch):
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    body = client.get("/api/health").json
    assert body["status"] == "healthy"
    assert body["features"] == {"ffmpeg": False, "tesseract": False}
    assert len(body["warnings"]) == 2
    assert "docx" in body["supported_formats"]


def test_health_no_warnings_when_tools_present(client, monkeypatch):
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    assert client.get("/api/health").json["warnings"] is None


def test_options_describe_every_input_the_ui_offers(client):
    body = client.get("/api/options").json
    assert [e["id"] for e in body["engines"]] == ["gtts", "system"]
    assert body["default_engine"] == "gtts"
    assert body["speed"] == {"min": 0.5, "max": 2.0, "step": 0.1, "default": 1.0}
    assert body["max_upload_mb"] == 100
    assert "pdf" in body["supported_formats"]


def test_options_follow_the_settings(make_settings, make_app):
    c = make_app(make_settings(SPEED_MAX="3", MAX_UPLOAD_MB="7", DEFAULT_ENGINE="system")).test_client()
    body = c.get("/api/options").json
    assert body["speed"]["max"] == 3.0 and body["max_upload_mb"] == 7 and body["default_engine"] == "system"


def test_root_reports_health_and_points_to_ui(client):
    body = client.get("/").json
    assert body["status"] == "healthy"
    assert "not the web UI" in body["message"]
    assert body["web_ui"] == "http://localhost:8080"
    assert body["endpoints"]["convert"] == "POST /api/convert"


def test_root_ui_link_uses_the_requested_host(client):
    # Opened from another device on the LAN, the UI link must use the same host
    assert client.get("/", base_url="http://192.168.1.87:5000").json["web_ui"] == "http://192.168.1.87:8080"


def test_voices(client):
    body = client.get("/api/voices?engine=gtts").json
    assert body["engine"] == "gtts" and body["voices"]
    assert client.get("/api/voices").json["engine"] == "gtts"       # default engine


def test_voices_for_unknown_engine(client):
    r = client.get("/api/voices?engine=elevenlabs")
    assert r.status_code == 400 and "Unknown engine" in r.json["error"]


# --- /api/convert ---------------------------------------------------------------------

def test_convert_queues_runs_and_serves_the_audio(client):
    r = upload(client, "notes.md", b"# Notes\n\nRead **this**.\n\n```\ncode\n```", engine="gtts", voice="en")
    assert r.status_code == 202
    [job] = r.json["jobs"]
    assert (job["filename"], job["duplicate"], job["status"]) == ("notes.md", False, "queued")
    assert r.json["queued"] == 1

    done = wait_done(client, job["job_id"])
    assert done["status"] == "completed"
    assert done["output_file"] == "notes.mp3"           # named after the document
    assert done["text_chars"] == len("Notes\n\nRead this.")
    assert (done["chunks_done"], done["chunks_total"]) == (1, 1)
    assert client.spoken == [("Notes\n\nRead this.", "gtts", "en")]

    download = client.get(f"/api/download/{job['job_id']}")
    assert download.status_code == 200 and download.data == b"ID3fake"
    assert "notes.mp3" in download.headers["Content-Disposition"]

    # Original document and audio are both kept in the job's folder
    job_dir = client.settings.jobs_dir / job["job_id"]
    assert sorted(p.name for p in job_dir.iterdir()) == ["job.json", "notes.md", "notes.mp3"]


def test_defaults_come_from_settings(client):
    [job] = upload(client).json["jobs"]
    wait_done(client, job["job_id"])
    done = client.get(f"/api/jobs/{job['job_id']}").json
    assert (done["engine"], done["voice"], done["speed"]) == ("gtts", None, 1.0)


def test_convert_several_files_in_one_request(client):
    r = upload_many(client, [("a.txt", b"one"), ("b.md", b"two"), ("book.epub", epub_bytes())])
    assert r.status_code == 202 and r.json["queued"] == 3
    for job in r.json["jobs"]:
        assert wait_done(client, job["job_id"])["status"] == "completed"
    assert sorted(text for text, *_ in client.spoken) == ["Hello from an EPUB chapter.", "one", "two"]


def test_same_filename_different_content_does_not_overwrite(client):
    first = upload(client, "a.txt", b"first").json["jobs"][0]["job_id"]
    second = upload(client, "a.txt", b"second").json["jobs"][0]["job_id"]
    wait_done(client, first), wait_done(client, second)
    assert client.get(f"/api/download/{first}").status_code == 200
    assert client.get(f"/api/download/{second}").status_code == 200
    assert sorted(text for text, *_ in client.spoken) == ["first", "second"]


def test_non_ascii_filename_keeps_extension(client):
    [job] = upload(client, "日本.md", b"# Hello").json["jobs"]
    done = wait_done(client, job["job_id"])
    assert done["filename"] == "日本.md"          # shown to the user as uploaded
    assert done["source_file"] == "document.md"  # safe name on disk, extension kept


# --- duplicates -----------------------------------------------------------------------

def test_resubmitting_a_file_being_converted_tells_the_user_to_wait(client):
    client.gate.clear()                            # hold the first conversion mid-way
    first = upload(client, "report.txt", b"same").json["jobs"][0]
    second = upload(client, "report.txt", b"same")

    assert second.status_code == 200               # nothing new was queued
    [dup] = second.json["jobs"]
    assert (dup["duplicate"], dup["job_id"]) == (True, first["job_id"])
    assert dup["status"] in ("queued", "processing")
    assert "Please wait for it to finish before submitting it again" in dup["message"]
    assert second.json["queued"] == 0

    client.gate.set()
    wait_done(client, first["job_id"])
    assert len(client.get("/api/jobs").json["jobs"]) == 1
    assert len(client.spoken) == 1                  # processed once


def test_resubmitting_a_converted_file_reuses_the_audio(client):
    first = upload(client, "report.txt", b"same").json["jobs"][0]
    wait_done(client, first["job_id"])

    again = upload(client, "copy-of-report.txt", b"same")
    [dup] = again.json["jobs"]
    assert (again.status_code, dup["duplicate"], dup["status"], dup["job_id"]) == (
        200, True, "completed", first["job_id"])
    assert client.get(f"/api/download/{dup['job_id']}").status_code == 200
    assert len(client.spoken) == 1


def test_same_file_with_other_settings_is_converted_again(client):
    first = upload(client, "a.txt", b"same").json["jobs"][0]
    wait_done(client, first["job_id"])
    second = upload(client, "a.txt", b"same", speed="1.5")
    assert second.status_code == 202 and second.json["jobs"][0]["duplicate"] is False


def test_batch_with_a_duplicate_is_summarised(client):
    client.gate.clear()
    upload(client, "a.txt", b"one")
    r = upload_many(client, [("a.txt", b"one"), ("b.txt", b"two")])
    assert r.status_code == 202
    assert [j["duplicate"] for j in r.json["jobs"]] == [True, False]
    assert "1 file(s) queued" in r.json["message"] and "1 file(s) skipped" in r.json["message"]
    client.gate.set()


def test_the_same_file_twice_in_one_request_is_converted_once(client):
    client.gate.clear()
    r = upload_many(client, [("a.txt", b"dup"), ("again.txt", b"dup")])
    assert [j["duplicate"] for j in r.json["jobs"]] == [False, True]
    client.gate.set()


# --- validation: nothing is queued unless everything is valid -------------------------

def assert_rejected(client, response, fragment):
    assert response.status_code == 400, response.json
    assert fragment in response.json["error"]
    assert client.get("/api/jobs").json["jobs"] == []


def test_requires_at_least_one_file(client):
    assert_rejected(client, client.post("/api/convert", data={}, content_type="multipart/form-data"),
                    "No files provided")


def test_the_old_single_file_field_is_gone(client):
    r = client.post("/api/convert", data={"file": (io.BytesIO(b"x"), "a.txt")},
                    content_type="multipart/form-data")
    assert_rejected(client, r, "No files provided")


def test_rejects_empty_filename(client):
    assert_rejected(client, upload(client, "", b"x"), "No files provided")


def test_rejects_unsupported_type(client):
    assert_rejected(client, upload(client, "virus.exe", b"MZ"), "Unsupported file type")


def test_rejects_empty_file(client):
    assert_rejected(client, upload(client, "blank.txt", b""), "blank.txt is empty")


def test_one_bad_file_rejects_the_whole_batch(client):
    r = upload_many(client, [("ok.txt", b"fine"), ("bad.exe", b"MZ")])
    assert_rejected(client, r, "bad.exe")


@pytest.mark.parametrize("speed", ["abc", "0.4", "2.1", "-1", "nan", "inf", "1,5", "0"])
def test_rejects_invalid_speed(client, speed):
    assert_rejected(client, upload(client, speed=speed), "Speed must be a number between 0.5 and 2.0")


@pytest.mark.parametrize("speed", ["0.5", "2", "2.0", "1.25"])
def test_accepts_speeds_in_range(client, speed):
    assert upload(client, speed=speed).status_code == 202


def test_blank_speed_uses_the_default(client):
    assert upload(client, speed="").status_code == 202


def test_speed_limits_follow_the_settings(make_settings, make_app, stub_speech):
    c = make_app(make_settings(SPEED_MAX="3")).test_client()
    assert upload(c, speed="2.9").status_code == 202
    assert upload(c, name="b.txt", data=b"b", speed="3.1").status_code == 400


def test_rejects_unknown_engine(client):
    assert_rejected(client, upload(client, engine="elevenlabs"), "Unknown engine 'elevenlabs'")


def test_rejects_voice_that_does_not_belong_to_the_engine(client):
    assert_rejected(client, upload(client, engine="gtts", voice="xx"), "not available for Google TTS")


@pytest.mark.parametrize("voice", ["", "default", "fr"])
def test_accepts_valid_voices(client, voice):
    assert upload(client, voice=voice).status_code == 202


def test_system_voice_is_checked_against_the_installed_voices(client, monkeypatch):
    monkeypatch.setattr(client.application.extensions["tts"], "get_voices",
                        lambda engine: [{"id": "v1", "name": "Voice 1"}])
    monkeypatch.setattr("backend.converters.tts_engine.SystemTTS.voices",
                        lambda self: [{"id": "v1", "name": "Voice 1"}])
    assert upload(client, engine="system", voice="v1").status_code == 202
    assert upload(client, name="b.txt", data=b"b", engine="system", voice="v2").status_code == 400


def test_too_large_upload_returns_json_error(make_settings, make_app):
    c = make_app(make_settings(MAX_UPLOAD_MB="1")).test_client()
    r = upload(c, "big.txt", b"x" * (1024 * 1024 + 10))
    assert r.status_code == 413
    assert r.is_json and "limit is 1 MB" in r.json["error"]


# --- jobs / download ------------------------------------------------------------------

def test_list_jobs_newest_first_with_progress(client):
    first = upload(client, "old.txt", b"old").json["jobs"][0]["job_id"]
    wait_done(client, first)
    second = upload(client, "new.txt", b"new").json["jobs"][0]["job_id"]
    wait_done(client, second)
    queue = client.application.extensions["job_queue"]
    queue.save_job({"job_id": "running", "filename": "x.txt", "status": "processing",
                    "started_at": "2000-01-01T00:00:00", "created_at": "2999-01-01"})
    jobs = client.get("/api/jobs").json["jobs"]
    assert [j["filename"] for j in jobs] == ["x.txt", "new.txt", "old.txt"]
    assert jobs[0]["elapsed_seconds"] > 0
    assert client.get("/api/jobs/running").json["elapsed_seconds"] > 0


def test_unknown_job(client):
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/api/download/nope").status_code == 404
    assert client.get("/api/jobs/.hidden").status_code == 404


def test_download_not_completed(client):
    client.application.extensions["job_queue"].save_job({"job_id": "q", "status": "queued"})
    assert client.get("/api/download/q").status_code == 400


def test_download_missing_output_file(client):
    queue = client.application.extensions["job_queue"]
    queue.save_job({"job_id": "gone", "status": "completed", "output_file": "missing.mp3"})
    assert client.get("/api/download/gone").status_code == 404
    queue.save_job({"job_id": "nofile", "status": "completed", "output_file": None})
    assert client.get("/api/download/nofile").status_code == 404


def test_failed_conversion_is_recorded(client, monkeypatch):
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio",
                        lambda self, path, speed: (_ for _ in ()).throw(RuntimeError("encoder crashed")))
    [job] = upload(client).json["jobs"]
    done = wait_done(client, job["job_id"])
    assert done["status"] == "failed" and done["error"] == "encoder crashed"


def test_unreadable_document_fails_the_job_not_the_request(client):
    [job] = upload(client, "blank.txt", b"   \n  ").json["jobs"]
    done = wait_done(client, job["job_id"])
    assert done["status"] == "failed" and "No readable text" in done["error"]


# --- cancel / retry / delete -------------------------------------------------------------

def finished_job(client, name="a.txt", data=b"hello", **form):
    [job] = upload(client, name, data, **form).json["jobs"]
    wait_done(client, job["job_id"])
    return job["job_id"]


def test_cancel_a_queued_job(client):
    client.gate.clear()                           # the first job holds the worker
    first = upload(client, "first.txt", b"first").json["jobs"][0]["job_id"]
    second = upload(client, "second.txt", b"second").json["jobs"][0]["job_id"]

    r = client.post(f"/api/jobs/{second}/cancel")
    assert r.status_code == 200 and r.json["status"] == "cancelled"
    client.gate.set()
    assert wait_done(client, first)["status"] == "completed"
    assert wait_done(client, second)["status"] == "cancelled"      # the worker skipped it
    assert [t for t, *_ in client.spoken] == ["first"]


def test_cancel_a_running_job_stops_it(client, monkeypatch):
    started = threading.Event()

    def slow(self, text, engine, voice, output_dir, on_progress=None, cancel_event=None, max_retries=None):
        started.set()
        assert cancel_event.wait(5), "cancel was never signalled"
        from backend.converters.cancellation import JobCancelled
        raise JobCancelled()

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", slow)
    [job] = upload(client).json["jobs"]
    assert started.wait(5)

    r = client.post(f"/api/jobs/{job['job_id']}/cancel")
    assert r.status_code == 200
    final = wait_done(client, job["job_id"])
    assert final["status"] == "cancelled" and final["cancel_requested"] is False
    assert client.get(f"/api/download/{job['job_id']}").status_code == 400


def test_cannot_cancel_a_finished_job(client):
    job_id = finished_job(client)
    r = client.post(f"/api/jobs/{job_id}/cancel")
    assert r.status_code == 409 and "completed" in r.json["error"]


def test_retry_a_failed_job_runs_it_again(client, monkeypatch):
    calls = []
    real = pipeline.AudioProcessor.process_audio

    def flaky(self, path, speed):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("encoder crashed")
        return real(self, path, speed)

    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", flaky)
    [job] = upload(client).json["jobs"]
    assert wait_done(client, job["job_id"])["status"] == "failed"

    r = client.post(f"/api/jobs/{job['job_id']}/retry")
    assert r.status_code == 202 and r.json["status"] == "queued" and r.json["error"] is None
    done = wait_done(client, job["job_id"])
    assert done["status"] == "completed" and done["retries"] == 1
    assert len(client.get("/api/jobs").json["jobs"]) == 1          # same job, not a new one


def test_cannot_retry_a_job_that_did_not_fail(client):
    job_id = finished_job(client)
    r = client.post(f"/api/jobs/{job_id}/retry")
    assert r.status_code == 409 and "failed or cancelled" in r.json["error"]


def test_delete_removes_the_job_folder_and_allows_converting_again(client):
    job_id = finished_job(client, data=b"same")
    folder = client.settings.jobs_dir / job_id
    assert folder.is_dir()

    r = client.delete(f"/api/jobs/{job_id}")
    assert r.status_code == 200 and r.json == {"deleted": job_id}
    assert not folder.exists()
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.get(f"/api/download/{job_id}").status_code == 404
    again = upload(client, data=b"same")                           # no longer a duplicate
    assert again.status_code == 202 and again.json["jobs"][0]["duplicate"] is False


def test_cannot_delete_a_running_job(client):
    client.gate.clear()
    [job] = upload(client).json["jobs"]
    r = client.delete(f"/api/jobs/{job['job_id']}")
    assert r.status_code == 409 and "Cancel the job" in r.json["error"]
    assert (client.settings.jobs_dir / job["job_id"]).is_dir()


@pytest.mark.parametrize("method, path", [("post", "cancel"), ("post", "retry"), ("delete", "")])
def test_job_actions_on_an_unknown_job_are_404(client, method, path):
    url = f"/api/jobs/nope/{path}".rstrip("/")
    assert getattr(client, method)(url).status_code == 404


# --- sample ----------------------------------------------------------------------------------

def test_sample_returns_audio_for_the_chosen_voice(client):
    r = client.get("/api/sample?engine=gtts&voice=es&speed=1.0")
    assert r.status_code == 200 and r.mimetype in ("audio/mpeg", "audio/wav") and len(r.data) > 0
    assert client.spoken[-1] == ("Esta es una muestra de la voz seleccionada.", "gtts", "es")


def test_sample_uses_defaults_and_is_cached(client):
    client.get("/api/sample")
    client.get("/api/sample?engine=gtts&voice=default&speed=1.0")      # same sample, other spelling
    assert len(client.spoken) == 1
    client.get("/api/sample?speed=1.5")                                # different speed: new sample
    assert len(client.spoken) == 2


def test_the_sample_cache_is_bounded(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_CACHED_SAMPLES", 2)
    for speed in ("0.6", "0.7", "0.8"):
        client.get(f"/api/sample?speed={speed}")
    assert len(client.application.extensions["samples"]) == 2


@pytest.mark.parametrize("query, fragment", [
    ("speed=abc", "Speed must be a number"),
    ("speed=9", "Speed must be a number"),
    ("engine=nope", "Unknown engine"),
    ("engine=gtts&voice=xx", "not available"),
])
def test_sample_validates_like_convert(client, query, fragment):
    r = client.get(f"/api/sample?{query}")
    assert r.status_code == 400 and fragment in r.json["error"]


def test_sample_reports_a_speech_failure_as_502(client, monkeypatch):
    from backend.converters.tts_engine import TTSError

    def boom(self, *args, **kwargs):
        raise TTSError("Google TTS request failed")

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", boom)
    r = client.get("/api/sample")
    assert r.status_code == 502 and "request failed" in r.json["error"]


# --- run.py -----------------------------------------------------------------------------

def load_run_entry():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_entry", Path(__file__).resolve().parent.parent / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_builds_the_app_with_flag_overrides_and_no_reloader(monkeypatch, settings):
    run_entry = load_run_entry()
    captured = {}

    class FakeApp:
        def run(self, **kwargs):
            captured["run"] = kwargs

    def fake_create_app(s):
        captured["settings"] = s
        return FakeApp()

    monkeypatch.setenv("LOG_FILE", "")
    monkeypatch.setattr(run_entry, "create_app", fake_create_app)
    run_entry.main(["--debug", "--port", "5999", "--host", "127.0.0.1"])

    assert captured["run"] == {"debug": True, "use_reloader": False, "load_dotenv": False,
                               "host": "127.0.0.1", "port": 5999}
    assert (captured["settings"].host, captured["settings"].backend_port) == ("127.0.0.1", 5999)


def test_run_defaults_come_from_settings(monkeypatch):
    run_entry = load_run_entry()
    captured = {}

    class FakeApp:
        def run(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("LOG_FILE", "")
    monkeypatch.setenv("BACKEND_PORT", "5444")
    monkeypatch.setattr(run_entry, "create_app", lambda s: FakeApp())
    run_entry.main([])
    assert captured["port"] == 5444 and captured["debug"] is False
