import json
import time
from pathlib import Path

import pytest

from converters import pipeline
from tasks import job_queue as jq_module
from tasks.job_queue import JobQueue


# --- pipeline -------------------------------------------------------------------

@pytest.fixture
def fake_engines(tmp_path, monkeypatch):
    calls = {}

    def fake_synth(self, text, engine, voice, output_dir):
        calls["synth"] = (text, engine, voice, output_dir)
        raw = Path(output_dir) / "speech_raw.mp3"
        raw.write_bytes(b"raw")
        return str(raw)

    def fake_process(self, path, speed):
        calls["process"] = (path, speed)
        final = Path(path).with_name("speech_processed.mp3")
        final.write_bytes(b"final")
        return str(final)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", fake_process)
    return calls


def test_convert_document_runs_all_stages(tmp_path, fake_engines):
    src = tmp_path / "doc.txt"
    src.write_text("Hello pipeline")
    stages = []

    result = pipeline.convert_document(src, engine="gtts", voice="en", speed=1.5, output_dir=tmp_path,
                                       on_progress=lambda stage, **info: stages.append((stage, info)))
    assert Path(result).name == "speech_processed.mp3"
    assert fake_engines["synth"] == ("Hello pipeline", "gtts", "en", tmp_path)
    assert fake_engines["process"][1] == 1.5
    assert stages == [("extracting", {}), ("synthesizing", {"text_chars": 14}), ("finishing_audio", {})]
    # The raw synthesizer output is cleaned up once the processed file exists
    assert not (tmp_path / "speech_raw.mp3").exists()


def test_convert_document_without_progress_callback(tmp_path, fake_engines):
    src = tmp_path / "doc.txt"
    src.write_text("Hi")
    assert pipeline.convert_document(src, "gtts", None, 1.0, tmp_path)


def test_convert_document_keeps_audio_when_unprocessed(tmp_path, monkeypatch):
    # Without ffmpeg, process_audio returns the synthesizer's file unchanged
    src = tmp_path / "doc.txt"
    src.write_text("Hi")
    raw = tmp_path / "speech.mp3"

    def fake_synth(self, text, engine, voice, output_dir):
        raw.write_bytes(b"raw")
        return str(raw)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)
    assert pipeline.convert_document(src, "gtts", None, 1.0, tmp_path) == str(raw)
    assert raw.exists()


# --- job queue --------------------------------------------------------------------

def wait_for(queue, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = queue.get_job(job_id)
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def make_job(queue, job_id, text="Some text", engine="gtts", **extra):
    """Save a job with its source document in its folder"""
    folder = queue.job_dir(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "doc.txt").write_text(text)
    data = {"job_id": job_id, "filename": "doc.txt", "source_file": "doc.txt", "engine": engine,
            "voice": None, "speed": 1.0, "status": "queued", "created_at": "2026-01-01T00:00:00",
            **extra}
    queue.save_job(data)
    return data


@pytest.fixture
def fake_convert(monkeypatch):
    """Stand-in for convert_document that reports stages and writes an mp3"""
    seen = {}

    def _convert(file_path, engine, voice, speed, output_dir, on_progress):
        seen.update(file_path=Path(file_path), engine=engine, speed=speed, output_dir=Path(output_dir))
        on_progress("extracting")
        on_progress("synthesizing", text_chars=500)
        on_progress("finishing_audio")
        out = Path(output_dir) / "speech_x.mp3"
        out.write_bytes(b"audio")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", _convert)
    return seen


def test_save_get_update(tmp_path):
    q = JobQueue(tmp_path / "jobs")
    q.save_job({"job_id": "a", "status": "queued"})
    q.update_job("a", {"status": "processing"})
    assert q.get_job("a")["status"] == "processing"
    assert (tmp_path / "jobs" / "a" / "job.json").exists()
    with pytest.raises(KeyError):
        q.get_job("missing")


@pytest.mark.parametrize("bad_id", ["", "../etc", "a/b", "a\\b", ".hidden"])
def test_job_ids_cannot_escape_the_jobs_folder(tmp_path, bad_id):
    q = JobQueue(tmp_path / "jobs")
    with pytest.raises(KeyError):
        q.job_dir(bad_id)


def test_enqueued_job_completes_into_its_folder(tmp_path, fake_convert):
    q = JobQueue(tmp_path / "jobs")
    q.enqueue(make_job(q, "ok", speed=1.2))
    result = wait_for(q, "ok")
    folder = tmp_path / "jobs" / "ok"

    assert result["status"] == "completed"
    assert result["output_file"] == "doc.mp3"          # renamed after the document
    assert sorted(p.name for p in folder.iterdir()) == ["doc.mp3", "doc.txt", "job.json"]
    assert q.output_path("ok") == (folder / "doc.mp3").resolve()
    assert fake_convert["file_path"] == folder / "doc.txt"
    assert fake_convert["output_dir"] == folder
    assert result["stage"] == "finishing_audio"
    assert result["text_chars"] == 500
    assert result["estimated_seconds"] > 0
    assert result["duration_seconds"] >= 0
    assert result["synthesis_seconds"] > 0


def test_enqueued_job_failure_is_recorded(tmp_path, monkeypatch):
    def failing(*args, **kwargs):
        raise ValueError("No readable text found in document")

    monkeypatch.setattr(jq_module, "convert_document", failing)
    q = JobQueue(tmp_path / "jobs")
    q.enqueue(make_job(q, "bad"))
    result = wait_for(q, "bad")
    assert result["status"] == "failed"
    assert result["error"] == "No readable text found in document"


def test_worker_survives_unknown_jobs(tmp_path, fake_convert):
    q = JobQueue(tmp_path / "jobs")
    q.queue.put("ghost")  # no job folder at all
    q.enqueue(make_job(q, "after"))
    assert wait_for(q, "after")["status"] == "completed"


def test_list_jobs_newest_first_and_skips_unreadable(tmp_path):
    q = JobQueue(tmp_path / "jobs", resume=False)
    q.save_job({"job_id": "old", "created_at": "2026-01-01T00:00:00", "status": "completed"})
    q.save_job({"job_id": "new", "created_at": "2026-02-01T00:00:00", "status": "failed"})
    (tmp_path / "jobs" / "corrupt").mkdir()
    (tmp_path / "jobs" / "corrupt" / "job.json").write_text("{not json")
    assert [j["job_id"] for j in q.list_jobs()] == ["new", "old"]


def test_status_includes_server_side_elapsed_time(tmp_path):
    q = JobQueue(tmp_path / "jobs", resume=False)
    q.save_job({"job_id": "run", "status": "processing", "started_at": "2000-01-01T00:00:00"})
    q.save_job({"job_id": "done", "status": "completed", "started_at": "2000-01-01T00:00:00"})
    assert q.get_job_status("run")["elapsed_seconds"] > 0
    assert "elapsed_seconds" not in q.get_job_status("done")


# --- resume after restart ----------------------------------------------------------

def test_unfinished_jobs_resume_on_startup_in_order(tmp_path, fake_convert, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    setup = JobQueue(jobs_dir, resume=False)
    make_job(setup, "second", created_at="2026-01-02T00:00:00")
    make_job(setup, "interrupted", status="processing", stage="synthesizing",
             started_at="2026-01-01T00:00:05", created_at="2026-01-01T00:00:00")
    make_job(setup, "done", status="completed", output_file="doc.mp3", created_at="2025-12-31T00:00:00")
    make_job(setup, "broken", status="failed", created_at="2025-12-30T00:00:00")

    order = []
    original = JobQueue.run_job

    def recording_run_job(self, job_id):
        order.append(job_id)
        return original(self, job_id)

    monkeypatch.setattr(JobQueue, "run_job", recording_run_job)
    q = JobQueue(jobs_dir)  # simulates the server starting up again

    assert wait_for(q, "interrupted")["status"] == "completed"
    assert wait_for(q, "second")["status"] == "completed"
    assert order == ["interrupted", "second"]          # oldest first; finished/failed jobs untouched
    assert q.get_job("interrupted")["resumed"] is True
    assert q.get_job("done")["status"] == "completed"
    assert q.get_job("broken")["status"] == "failed"


def test_resume_reports_count(tmp_path, monkeypatch):
    setup = JobQueue(tmp_path / "jobs", resume=False)
    make_job(setup, "a")
    monkeypatch.setattr(JobQueue, "_worker", lambda self: None)  # don't run, just queue
    q = JobQueue(tmp_path / "jobs")
    assert q.queue.qsize() == 1
    assert q.resume_pending() == 1  # still queued on disk, so found again


# --- estimates ---------------------------------------------------------------------

def test_estimate_uses_defaults_until_jobs_finish(tmp_path):
    q = JobQueue(tmp_path / "jobs", resume=False)
    assert q.chars_per_second("gtts") == jq_module.DEFAULT_CHARS_PER_SECOND["gtts"]
    assert q.chars_per_second("system") == jq_module.DEFAULT_CHARS_PER_SECOND["system"]
    assert q.chars_per_second("other") == jq_module.FALLBACK_CHARS_PER_SECOND
    assert q.estimate_remaining_seconds("gtts", 2500) == pytest.approx(
        jq_module.FIXED_OVERHEAD_SECONDS + 10.0)


def test_estimate_learns_from_this_machines_finished_jobs(tmp_path):
    q = JobQueue(tmp_path / "jobs", resume=False)
    for i, rate in enumerate([100, 200, 300]):
        q.save_job({"job_id": f"j{i}", "status": "completed", "engine": "gtts",
                    "text_chars": rate * 10, "synthesis_seconds": 10})
    q.save_job({"job_id": "other-engine", "status": "completed", "engine": "system",
                "text_chars": 99999, "synthesis_seconds": 1})
    q.save_job({"job_id": "failed", "status": "failed", "engine": "gtts"})
    (tmp_path / "jobs" / "bad").mkdir()
    (tmp_path / "jobs" / "bad" / "job.json").write_text("nope")
    assert q.chars_per_second("gtts") == 200  # median


def test_estimate_only_uses_recent_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(jq_module, "LEARN_FROM_LAST_N_JOBS", 2)
    q = JobQueue(tmp_path / "jobs", resume=False)
    for i in range(5):
        q.save_job({"job_id": f"j{i}", "status": "completed", "engine": "gtts",
                    "text_chars": 1000, "synthesis_seconds": 10})
    assert q.chars_per_second("gtts") == 100


def test_job_json_is_valid_after_concurrent_updates(tmp_path):
    q = JobQueue(tmp_path / "jobs", resume=False)
    q.save_job({"job_id": "c", "n": 0})
    for n in range(50):
        q.update_job("c", {"n": n})
        json.loads((tmp_path / "jobs" / "c" / "job.json").read_text())
    assert not list((tmp_path / "jobs" / "c").glob(".*.tmp"))


# --- code review regressions ----------------------------------------------------

def test_estimate_survives_a_job_folder_deleted_mid_scan(tmp_path, monkeypatch):
    q = JobQueue(tmp_path / "jobs", resume=False)
    q.save_job({"job_id": "keep", "status": "completed", "engine": "gtts",
                "text_chars": 1000, "synthesis_seconds": 10})
    q.save_job({"job_id": "gone", "status": "completed", "engine": "gtts"})
    real_getmtime = jq_module.os.path.getmtime

    def flaky_getmtime(path):
        if "gone" in str(path):
            raise FileNotFoundError(path)
        return real_getmtime(path)

    monkeypatch.setattr(jq_module.os.path, "getmtime", flaky_getmtime)
    assert q.chars_per_second("gtts") == 100


def test_learned_speed_excludes_audio_finishing_time(tmp_path, monkeypatch):
    def slow_finish(file_path, engine, voice, speed, output_dir, on_progress):
        on_progress("extracting")
        on_progress("synthesizing", text_chars=100)
        time.sleep(0.05)                 # synthesis
        on_progress("finishing_audio")
        time.sleep(0.3)                  # slow post-processing (e.g. ffmpeg speed change)
        out = Path(output_dir) / "speech.mp3"
        out.write_bytes(b"a")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", slow_finish)
    q = JobQueue(tmp_path / "jobs", resume=False)
    make_job(q, "j")
    q.run_job("j")
    job = q.get_job("j")
    assert job["synthesis_seconds"] < 0.25      # finishing time not counted
    assert job["duration_seconds"] >= 0.3
