import time
from pathlib import Path

import pytest

from converters import pipeline
from tasks import job_queue as jq_module
from tasks.job_queue import JobQueue


def test_convert_document_runs_all_stages(tmp_path, monkeypatch):
    src = tmp_path / "doc.txt"
    src.write_text("Hello pipeline")
    calls = {}

    def fake_synth(self, text, engine, voice, output_dir):
        calls["synth"] = (text, engine, voice, output_dir)
        return str(tmp_path / "speech.mp3")

    def fake_process(self, path, speed):
        calls["process"] = (path, speed)
        return "final.mp3"

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", fake_process)

    result = pipeline.convert_document(src, engine="gtts", voice="en", speed=1.5, output_dir=tmp_path)
    assert result == "final.mp3"
    assert calls["synth"] == ("Hello pipeline", "gtts", "en", tmp_path)
    assert calls["process"] == (str(tmp_path / "speech.mp3"), 1.5)


def wait_for(queue, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = queue.get_job(job_id)
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def job(job_id, **extra):
    return {"job_id": job_id, "file_path": "x.txt", "filename": "x.txt", "engine": "gtts",
            "voice": None, "speed": 1.0, "status": "queued", **extra}


def test_save_get_update(tmp_path):
    q = JobQueue(tmp_path / "jobs")
    q.save_job(job("a"))
    q.update_job("a", {"status": "processing"})
    assert q.get_job("a")["status"] == "processing"
    with pytest.raises(KeyError):
        q.get_job("missing")


def test_enqueued_job_completes(tmp_path, monkeypatch):
    seen = {}

    def fake_convert(file_path, engine, voice, speed, output_dir):
        seen.update(file_path=file_path, engine=engine, speed=speed, output_dir=output_dir)
        return "outputs/done.mp3"

    monkeypatch.setattr(jq_module, "convert_document", fake_convert)
    q = JobQueue(tmp_path / "jobs")
    q.enqueue(job("ok", speed=1.2))
    result = wait_for(q, "ok")
    assert result["status"] == "completed"
    assert result["output_file"] == "outputs/done.mp3"
    assert result["started_at"] and result["completed_at"]
    assert seen == {"file_path": "x.txt", "engine": "gtts", "speed": 1.2, "output_dir": Path("outputs")}


def test_enqueued_job_failure_is_recorded(tmp_path, monkeypatch):
    def failing_convert(**kwargs):
        raise ValueError("No readable text found in document")

    monkeypatch.setattr(jq_module, "convert_document", lambda *a, **k: failing_convert())
    q = JobQueue(tmp_path / "jobs")
    q.enqueue(job("bad"))
    result = wait_for(q, "bad")
    assert result["status"] == "failed"
    assert result["error"] == "No readable text found in document"


def test_worker_survives_unexpected_errors(tmp_path, monkeypatch):
    q = JobQueue(tmp_path / "jobs")
    monkeypatch.setattr(jq_module, "convert_document", lambda *a, **k: "out.mp3")
    # A job id with no metadata file makes _process_job's failure handler itself fail
    q.queue.put("ghost")
    q.enqueue(job("after"))
    assert wait_for(q, "after")["status"] == "completed"
