import io
import time
from pathlib import Path

import pytest

import app as app_module
from conftest import epub_bytes
from tasks.job_queue import JobQueue


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Flask client with its job store isolated in tmp_path and TTS stubbed out"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app_module, "job_queue", JobQueue(tmp_path / "jobs"))

    spoken = []

    def fake_synth(self, text, engine, voice, output_dir):
        spoken.append(text)
        path = Path(output_dir) / f"speech_{len(spoken)}.mp3"
        path.write_bytes(b"ID3fake")
        return str(path)

    from converters import pipeline

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)

    c = app_module.app.test_client()
    c.spoken = spoken
    return c


def upload(client, name, data, **form):
    return client.post(
        "/api/convert",
        data={"file": (io.BytesIO(data), name), **form},
        content_type="multipart/form-data",
    )


def wait_done(client, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# --- health / voices --------------------------------------------------------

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


def test_root_reports_health_and_points_to_ui(client):
    r = client.get("/")
    assert r.status_code == 200
    body = r.json
    assert body["status"] == "healthy"
    assert "not the web UI" in body["message"]
    assert body["web_ui"] == "http://localhost:8080"
    assert body["endpoints"]["health"] == "GET /api/health"


def test_root_ui_link_uses_the_requested_host(client):
    # Opened from another device on the LAN, the UI link must use the same host
    r = client.get("/", base_url="http://192.168.1.87:5000")
    assert r.json["web_ui"] == "http://192.168.1.87:8080"


def test_voices(client):
    body = client.get("/api/voices?engine=gtts").json
    assert body["engine"] == "gtts" and body["voices"]


def test_voices_error(client, monkeypatch):
    def boom(self, engine):
        raise RuntimeError("broken")

    monkeypatch.setattr(app_module.TTSEngine, "get_voices", boom)
    assert client.get("/api/voices?engine=system").status_code == 400


# --- /api/convert -----------------------------------------------------------

def test_convert_sync_then_download(client, tmp_path):
    r = upload(client, "notes.md", b"# Notes\n\nRead **this**.\n\n```\ncode\n```")
    assert r.status_code == 200
    assert client.spoken == ["Notes\n\nRead this."]

    job = client.get(f"/api/jobs/{r.json['job_id']}").json
    assert job["status"] == "completed"
    assert job["output_file"] == "notes.mp3"  # named after the document
    assert job["text_chars"] == len("Notes\n\nRead this.")
    assert job["duration_seconds"] >= 0

    download = client.get(r.json["download_url"])
    assert download.status_code == 200
    assert download.data == b"ID3fake"
    assert "notes.mp3" in download.headers["Content-Disposition"]

    # Original document and audio are both kept in the job's folder
    job_dir = tmp_path / "jobs" / r.json["job_id"]
    assert sorted(p.name for p in job_dir.iterdir()) == ["job.json", "notes.md", "notes.mp3"]


def test_same_filename_uploads_do_not_overwrite(client):
    first = upload(client, "a.txt", b"first")
    second = upload(client, "a.txt", b"second")
    assert client.spoken == ["first", "second"]
    assert client.get(first.json["download_url"]).status_code == 200
    assert client.get(second.json["download_url"]).status_code == 200


def test_non_ascii_filename_keeps_extension(client, tmp_path):
    r = upload(client, "日本.md", b"# Hello")
    assert r.status_code == 200
    job = client.get(f"/api/jobs/{r.json['job_id']}").json
    assert job["filename"] == "日本.md"          # shown to the user as uploaded
    assert job["source_file"] == "document.md"  # safe name on disk, extension kept


def test_list_jobs_newest_first_with_progress(client):
    upload(client, "old.txt", b"old")
    upload(client, "new.txt", b"new")
    app_module.job_queue.save_job({"job_id": "running", "filename": "x.txt", "status": "processing",
                                   "started_at": "2000-01-01T00:00:00", "created_at": "2999-01-01"})
    jobs = client.get("/api/jobs").json["jobs"]
    assert [j["filename"] for j in jobs] == ["x.txt", "new.txt", "old.txt"]
    assert jobs[0]["elapsed_seconds"] > 0
    assert client.get("/api/jobs/running").json["elapsed_seconds"] > 0


def test_convert_epub(client):
    r = upload(client, "book.epub", epub_bytes())
    assert r.status_code == 200
    assert client.spoken == ["Hello from an EPUB chapter."]


def test_convert_async(client):
    r = upload(client, "page.html", b"<p>Async <b>html</b> page</p>", **{"async": "true"})
    assert r.status_code == 202
    job = wait_done(client, r.json["job_id"])
    assert job["status"] == "completed"
    assert client.spoken == ["Async html page"]
    assert client.get(f"/api/download/{job['job_id']}").status_code == 200


def test_convert_failure_is_recorded(client):
    r = upload(client, "blank.txt", b"   ")
    assert r.status_code == 500
    assert "No readable text" in r.json["error"]
    assert client.get(f"/api/jobs/{r.json['job_id']}").json["status"] == "failed"


def test_convert_rejects_unsupported_type(client):
    r = upload(client, "virus.exe", b"MZ")
    assert r.status_code == 400
    assert "Unsupported file type" in r.json["error"]


def test_convert_requires_file(client):
    assert client.post("/api/convert", data={}, content_type="multipart/form-data").status_code == 400


def test_convert_rejects_empty_filename(client):
    assert upload(client, "", b"x").status_code == 400


@pytest.mark.parametrize("speed", ["0.4", "2.1"])
def test_convert_rejects_bad_speed(client, speed):
    assert upload(client, "a.txt", b"hi", speed=speed).status_code == 400


# --- /api/batch -------------------------------------------------------------

def test_batch_queues_supported_files_only(client):
    r = client.post(
        "/api/batch",
        data={"files": [(io.BytesIO(b"one"), "a.txt"), (io.BytesIO(b"two"), "b.md"),
                        (io.BytesIO(b"x"), "c.exe")]},
        content_type="multipart/form-data",
    )
    assert r.status_code == 202
    assert r.json["job_count"] == 2
    for job_id in r.json["job_ids"]:
        assert wait_done(client, job_id)["status"] == "completed"
    assert sorted(client.spoken) == ["one", "two"]


def test_batch_requires_files(client):
    assert client.post("/api/batch", data={}, content_type="multipart/form-data").status_code == 400


def test_batch_empty_file_list(client):
    r = client.post("/api/batch", data={"files": []}, content_type="multipart/form-data")
    assert r.status_code == 400


# --- jobs / download --------------------------------------------------------

def test_unknown_job(client):
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/api/download/nope").status_code == 404
    assert client.get("/api/jobs/.hidden").status_code == 404


def test_download_not_completed(client):
    app_module.job_queue.save_job({"job_id": "q", "status": "queued"})
    assert client.get("/api/download/q").status_code == 400


def test_download_missing_output_file(client):
    app_module.job_queue.save_job({"job_id": "gone", "status": "completed",
                                   "output_file": "missing.mp3"})
    assert client.get("/api/download/gone").status_code == 404
    app_module.job_queue.save_job({"job_id": "nofile", "status": "completed", "output_file": None})
    assert client.get("/api/download/nofile").status_code == 404


def test_download_unexpected_error(client, monkeypatch):
    app_module.job_queue.save_job({"job_id": "broken", "status": "completed", "output_file": "a.mp3"})

    def boom(job_id):
        raise OSError("disk error")

    monkeypatch.setattr(app_module.job_queue, "output_path", boom)
    assert client.get("/api/download/broken").status_code == 500


# --- code review regressions ----------------------------------------------------

def test_too_large_upload_returns_json_error(client, monkeypatch):
    monkeypatch.setitem(app_module.app.config, "MAX_CONTENT_LENGTH", 100)
    r = upload(client, "big.txt", b"x" * 1000)
    assert r.status_code == 413
    assert r.is_json and "too large" in r.json["error"]


def test_debug_mode_does_not_start_a_second_job_worker(monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_entry", Path(__file__).resolve().parent.parent / "run.py")
    run_entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_entry)
    captured = {}
    monkeypatch.setattr(run_entry.app, "run", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setattr("sys.argv", ["run.py", "--debug", "--port", "5999"])
    run_entry.main()
    assert captured["debug"] is True
    assert captured["use_reloader"] is False
    assert captured["port"] == 5999
