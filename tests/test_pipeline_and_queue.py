import io
import json
import threading
import time
from pathlib import Path

import pytest

from backend.converters import pipeline
from backend.tasks import job_queue as jq_module
from backend.tasks.job_queue import JobQueue


# --- pipeline -------------------------------------------------------------------

@pytest.fixture
def fake_engines(monkeypatch):
    calls = {}

    def fake_synth(self, text, engine, voice, output_dir, on_progress, cancel_event=None):
        calls["synth"] = (text, engine, voice, output_dir)
        on_progress(chunks_done=0, chunks_total=1, chars_done=0, notice=None)
        on_progress(chunks_done=1, chunks_total=1, chars_done=len(text), notice=None)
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


def test_convert_document_runs_all_stages(tmp_path, settings, fake_engines):
    src = tmp_path / "doc.txt"
    src.write_text("Hello pipeline")
    stages = []

    result = pipeline.convert_document(src, "gtts", "en", 1.5, tmp_path, settings,
                                       on_progress=lambda stage, **info: stages.append((stage, info)))
    assert Path(result).name == "speech_processed.mp3"
    assert fake_engines["synth"] == ("Hello pipeline", "gtts", "en", tmp_path)
    assert fake_engines["process"][1] == 1.5
    assert [stage for stage, _ in stages] == ["extracting", "synthesizing", "synthesizing", "finishing_audio"]
    # every synthesis update carries the document length so callers can estimate the time left
    assert stages[1][1] == {"text_chars": 14, "chunks_done": 0, "chunks_total": 1,
                            "chars_done": 0, "notice": None}
    assert stages[2][1]["chunks_done"] == 1
    # The raw synthesizer output is cleaned up once the processed file exists
    assert not (tmp_path / "speech_raw.mp3").exists()


def test_convert_document_without_progress_callback(tmp_path, settings, fake_engines):
    src = tmp_path / "doc.txt"
    src.write_text("Hi")
    assert pipeline.convert_document(src, "gtts", None, 1.0, tmp_path, settings)


def test_convert_document_keeps_audio_when_unprocessed(tmp_path, settings, monkeypatch):
    # Without ffmpeg, process_audio returns the synthesizer's file unchanged
    src = tmp_path / "doc.txt"
    src.write_text("Hi")
    raw = tmp_path / "speech.mp3"

    def fake_synth(self, text, engine, voice, output_dir, on_progress, cancel_event=None):
        raw.write_bytes(b"raw")
        return str(raw)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", fake_synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)
    assert pipeline.convert_document(src, "gtts", None, 1.0, tmp_path, settings) == str(raw)
    assert raw.exists()


def test_a_cancel_during_synthesis_stops_the_conversion(tmp_path, settings, monkeypatch):
    import threading

    from backend.converters.cancellation import JobCancelled

    cancel = threading.Event()
    src = tmp_path / "doc.txt"
    src.write_text("Hello")
    raw = tmp_path / "speech_raw.mp3"

    def synth_then_cancel(self, text, engine, voice, output_dir, on_progress, cancel_event=None):
        raw.write_bytes(b"raw")
        cancel.set()                      # cancelled while the last chunk was finishing
        return str(raw)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", synth_then_cancel)
    with pytest.raises(JobCancelled):
        pipeline.convert_document(src, "gtts", None, 1.0, tmp_path, settings, cancel_event=cancel)
    assert not raw.exists()               # the half-finished audio is discarded


def test_make_sample_returns_audio_bytes_and_suffix(settings, monkeypatch):
    seen = {}

    def synth(self, text, engine, voice, output_dir, max_retries=None, **kwargs):
        seen.update(text=text, engine=engine, voice=voice, max_retries=max_retries)
        path = Path(output_dir) / "speech.mp3"
        path.write_bytes(b"sample-audio")
        return str(path)

    monkeypatch.setattr(pipeline.TTSEngine, "synthesize", synth)
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)
    audio, suffix = pipeline.make_sample(settings, "gtts", "es", 1.0)
    assert (audio, suffix) == (b"sample-audio", ".mp3")
    assert seen["text"].startswith("Esta es") and seen["max_retries"] == 1


# --- job queue --------------------------------------------------------------------

def wait_for(queue, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = queue.get_job(job_id)
        if job["status"] in ("completed", "failed", "cancelled"):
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

    def _convert(file_path, engine, voice, speed, output_dir, settings, on_progress, cancel_event=None):
        seen.update(file_path=Path(file_path), engine=engine, speed=speed, output_dir=Path(output_dir))
        on_progress("extracting")
        on_progress("synthesizing", text_chars=500, chunks_done=0, chunks_total=2, chars_done=0)
        on_progress("synthesizing", text_chars=500, chunks_done=1, chunks_total=2, chars_done=250)
        on_progress("synthesizing", text_chars=500, chunks_done=2, chunks_total=2, chars_done=500)
        on_progress("finishing_audio")
        out = Path(output_dir) / "speech_x.mp3"
        out.write_bytes(b"audio")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", _convert)
    return seen


@pytest.fixture
def idle_queue(tmp_path, settings, monkeypatch):
    """A queue whose worker never runs, so submitted jobs stay queued"""
    monkeypatch.setattr(JobQueue, "_worker", lambda self: None)
    return JobQueue(tmp_path / "jobs", settings, resume=False)


def test_save_get_update(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings)
    q.save_job({"job_id": "a", "status": "queued"})
    q.update_job("a", {"status": "processing"})
    assert q.get_job("a")["status"] == "processing"
    assert (tmp_path / "jobs" / "a" / "job.json").exists()
    with pytest.raises(KeyError):
        q.get_job("missing")


@pytest.mark.parametrize("bad_id", ["", "../etc", "a/b", "a\\b", ".hidden"])
def test_job_ids_cannot_escape_the_jobs_folder(tmp_path, settings, bad_id):
    q = JobQueue(tmp_path / "jobs", settings)
    with pytest.raises(KeyError):
        q.job_dir(bad_id)


def test_enqueued_job_completes_into_its_folder(tmp_path, settings, fake_convert):
    q = JobQueue(tmp_path / "jobs", settings)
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
    assert (result["chunks_done"], result["chunks_total"]) == (2, 2)
    assert result["notice"] is None
    assert result["estimated_seconds"] > 0
    assert result["duration_seconds"] >= 0
    assert result["synthesis_seconds"] > 0


def test_progress_estimate_uses_the_measured_speed_of_this_document(tmp_path, settings, monkeypatch):
    clock = [jq_module._now()]
    monkeypatch.setattr(jq_module, "_now", lambda: clock[0])
    seen = []

    def convert(file_path, engine, voice, speed, output_dir, settings, on_progress, cancel_event=None):
        from datetime import timedelta
        on_progress("extracting")
        on_progress("synthesizing", text_chars=1000, chunks_done=0, chunks_total=4, chars_done=0)
        clock[0] += timedelta(seconds=10)            # first quarter took 10 s ...
        on_progress("synthesizing", text_chars=1000, chunks_done=1, chunks_total=4, chars_done=250,
                    notice="Google TTS (Online, High Quality) is rate limiting requests - retrying in 8 s")
        seen.append(q.get_job("j"))
        out = Path(output_dir) / "speech.mp3"
        out.write_bytes(b"a")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", convert)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    make_job(q, "j")
    q.run_job("j")

    mid = seen[0]
    assert mid["notice"].endswith("retrying in 8 s")
    assert (mid["chunks_done"], mid["chunks_total"]) == (1, 4)
    # 10 s elapsed + 750 remaining chars at 25 chars/s (30 s) + fixed overhead
    assert mid["estimated_seconds"] == pytest.approx(10 + 30 + jq_module.FIXED_OVERHEAD_SECONDS)
    assert q.get_job("j")["notice"] is None          # cleared when the job completes


def test_enqueued_job_failure_is_recorded(tmp_path, settings, monkeypatch):
    def failing(*args, **kwargs):
        raise ValueError("No readable text found in document")

    monkeypatch.setattr(jq_module, "convert_document", failing)
    q = JobQueue(tmp_path / "jobs", settings)
    q.enqueue(make_job(q, "bad", notice="stale"))
    result = wait_for(q, "bad")
    assert result["status"] == "failed"
    assert result["error"] == "No readable text found in document"
    assert result["notice"] is None


def test_worker_survives_unknown_jobs(tmp_path, settings, fake_convert):
    q = JobQueue(tmp_path / "jobs", settings)
    q.queue.put("ghost")  # no job folder at all
    q.enqueue(make_job(q, "after"))
    assert wait_for(q, "after")["status"] == "completed"


def test_jobs_run_one_at_a_time_in_submission_order(tmp_path, settings, monkeypatch):
    running, order, overlap = [], [], []

    def convert(file_path, engine, voice, speed, output_dir, settings, on_progress, cancel_event=None):
        running.append(1)
        overlap.append(len(running))
        order.append(Path(file_path).parent.name)
        time.sleep(0.05)
        running.pop()
        out = Path(output_dir) / "speech.mp3"
        out.write_bytes(b"a")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", convert)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    for name in ("first", "second", "third"):
        q.enqueue(make_job(q, name))
    for name in ("first", "second", "third"):
        wait_for(q, name)
    assert order == ["first", "second", "third"]
    assert max(overlap) == 1


def test_list_jobs_newest_first(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.save_job({"job_id": "old", "created_at": "2026-01-01T00:00:00", "status": "completed"})
    q.save_job({"job_id": "new", "created_at": "2026-02-01T00:00:00", "status": "failed"})
    assert [j["job_id"] for j in q.list_jobs()] == ["new", "old"]


def test_index_is_loaded_from_disk_at_startup_skipping_unreadable_files(tmp_path, settings):
    setup = JobQueue(tmp_path / "jobs", settings, resume=False)
    setup.save_job({"job_id": "kept", "created_at": "2026-01-01T00:00:00", "status": "completed"})
    (tmp_path / "jobs" / "corrupt").mkdir()
    (tmp_path / "jobs" / "corrupt" / "job.json").write_text("{not json")
    (tmp_path / "jobs" / "no-id").mkdir()
    (tmp_path / "jobs" / "no-id" / "job.json").write_text("{}")

    restarted = JobQueue(tmp_path / "jobs", settings, resume=False)
    assert [j["job_id"] for j in restarted.list_jobs()] == ["kept"]


def test_status_lookups_use_the_index_not_the_disk(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.save_job({"job_id": "a", "status": "queued"})
    (tmp_path / "jobs" / "a" / "job.json").unlink()      # the index still knows the job
    assert q.get_job("a")["status"] == "queued"
    assert q.list_jobs()[0]["job_id"] == "a"


def test_get_job_returns_a_copy(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.save_job({"job_id": "a", "status": "queued"})
    q.get_job("a")["status"] = "tampered"
    assert q.get_job("a")["status"] == "queued"


def test_job_status_activity():
    assert [s.value for s in jq_module.JobStatus if jq_module.JobStatus.is_active(s.value)] == ["queued", "processing"]
    assert not jq_module.JobStatus.is_active("completed")
    assert not jq_module.JobStatus.is_active(None)


def test_status_includes_server_side_elapsed_time(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.save_job({"job_id": "run", "status": "processing", "started_at": "2000-01-01T00:00:00"})
    q.save_job({"job_id": "done", "status": "completed", "started_at": "2000-01-01T00:00:00"})
    assert q.get_job_status("run")["elapsed_seconds"] > 0
    assert "elapsed_seconds" not in q.get_job_status("done")


# --- submitting: duplicates are not processed twice --------------------------------

def submit(q, data=b"hello", name="a.txt", engine="gtts", voice=None, speed=1.0):
    return q.submit(io.BytesIO(data), name, name, engine, voice, speed)


def test_submit_saves_the_upload_and_queues_a_job(idle_queue):
    result = submit(idle_queue, b"document body", "notes.txt")
    assert (result["duplicate"], result["status"]) == (False, "queued")
    job = idle_queue.get_job(result["job_id"])
    assert (job["status"], job["filename"], job["engine"], job["speed"]) == ("queued", "notes.txt", "gtts", 1.0)
    assert (idle_queue.job_dir(result["job_id"]) / "notes.txt").read_bytes() == b"document body"
    assert idle_queue.queue.get_nowait() == result["job_id"]


def test_same_file_and_settings_while_waiting_or_running_is_not_queued_again(idle_queue):
    first = submit(idle_queue)
    second = submit(idle_queue, name="renamed.txt")     # same content, different name
    assert (second["duplicate"], second["status"]) == (True, "queued")
    assert second["job_id"] == first["job_id"]
    assert "Please wait for it to finish before submitting it again" in second["message"]
    assert len(idle_queue.list_jobs()) == 1

    idle_queue.update_job(first["job_id"], {"status": "processing"})
    running = submit(idle_queue)
    assert (running["duplicate"], running["status"]) == (True, "processing")


def test_finished_conversion_is_reused_not_reprocessed(idle_queue):
    first = submit(idle_queue)
    folder = idle_queue.job_dir(first["job_id"])
    (folder / "a.mp3").write_bytes(b"audio")
    idle_queue.update_job(first["job_id"], {"status": "completed", "output_file": "a.mp3"})

    again = submit(idle_queue)
    assert (again["duplicate"], again["status"]) == (True, "completed")
    assert again["job_id"] == first["job_id"]
    assert "nothing was processed again" in again["message"]
    assert len(idle_queue.list_jobs()) == 1


@pytest.mark.parametrize("change", [
    {"data": b"different content"},
    {"engine": "system"},
    {"voice": "fr"},
    {"speed": 1.5},
])
def test_different_content_or_settings_is_a_new_job(idle_queue, change):
    first = submit(idle_queue)
    second = submit(idle_queue, **change)
    assert second["duplicate"] is False
    assert second["job_id"] != first["job_id"]


def test_default_voice_spellings_are_the_same_conversion(idle_queue):
    submit(idle_queue, voice=None)
    assert submit(idle_queue, voice="default")["duplicate"] is True


def test_failed_jobs_can_be_submitted_again(idle_queue):
    first = submit(idle_queue)
    idle_queue.update_job(first["job_id"], {"status": "failed", "error": "boom"})
    assert submit(idle_queue)["duplicate"] is False


def test_completed_job_whose_audio_is_gone_is_processed_again(idle_queue):
    first = submit(idle_queue)
    idle_queue.update_job(first["job_id"], {"status": "completed", "output_file": "gone.mp3"})
    assert submit(idle_queue)["duplicate"] is False


def test_a_job_folder_deleted_by_hand_no_longer_counts_as_a_duplicate(idle_queue):
    import shutil

    first = submit(idle_queue)
    shutil.rmtree(idle_queue.job_dir(first["job_id"]))      # the index still lists it
    again = submit(idle_queue)
    assert again["duplicate"] is False and again["job_id"] != first["job_id"]


def test_submitting_when_the_jobs_folder_does_not_exist_yet(idle_queue):
    import shutil

    shutil.rmtree(idle_queue.jobs_dir)
    assert idle_queue.find_by_fingerprint("anything") is None
    assert submit(idle_queue)["duplicate"] is False      # the folder is created again


def test_simultaneous_submissions_of_the_same_file_create_one_job(idle_queue):
    outcomes, barrier = [], threading.Barrier(8)

    def upload():
        barrier.wait()
        outcomes.append(submit(idle_queue, b"same bytes")["duplicate"])

    threads = [threading.Thread(target=upload) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == [False] + [True] * 7        # exactly one real job
    assert len(idle_queue.list_jobs()) == 1


def test_hash_stream_rewinds_and_fingerprint_depends_on_every_input():
    stream = io.BytesIO(b"x" * (jq_module.HASH_BLOCK_BYTES + 5))
    assert jq_module.hash_stream(stream) == jq_module.hash_stream(stream)
    assert stream.tell() == 0
    base = jq_module.conversion_fingerprint("h", "gtts", None, 1.0)
    assert base == jq_module.conversion_fingerprint("h", "gtts", "default", 1.0)
    assert base == jq_module.conversion_fingerprint("h", "gtts", None, 1.001)   # compared to 2 decimals
    assert len({base, jq_module.conversion_fingerprint("h2", "gtts", None, 1.0),
                jq_module.conversion_fingerprint("h", "system", None, 1.0),
                jq_module.conversion_fingerprint("h", "gtts", "fr", 1.0),
                jq_module.conversion_fingerprint("h", "gtts", None, 1.5)}) == 5


# --- resume after restart ----------------------------------------------------------

def test_unfinished_jobs_resume_on_startup_in_order(tmp_path, settings, fake_convert, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    setup = JobQueue(jobs_dir, settings, resume=False)
    make_job(setup, "second", created_at="2026-01-02T00:00:00")
    make_job(setup, "interrupted", status="processing", stage="synthesizing",
             started_at="2026-01-01T00:00:05", created_at="2026-01-01T00:00:00",
             chunks_done=3, chunks_total=9, notice="old notice")
    make_job(setup, "done", status="completed", output_file="doc.mp3", created_at="2025-12-31T00:00:00")
    make_job(setup, "broken", status="failed", created_at="2025-12-30T00:00:00")
    # what the interrupted conversion left behind
    interrupted = jobs_dir / "interrupted"
    (interrupted / ".parts-abc").mkdir()
    (interrupted / ".parts-abc" / "part_00001.mp3").write_bytes(b"x")
    (interrupted / "speech_old.mp3").write_bytes(b"x")

    order = []
    original = JobQueue.run_job

    def recording_run_job(self, job_id):
        order.append(job_id)
        return original(self, job_id)

    monkeypatch.setattr(JobQueue, "run_job", recording_run_job)
    q = JobQueue(jobs_dir, settings)  # simulates the server starting up again

    assert wait_for(q, "interrupted")["status"] == "completed"
    assert wait_for(q, "second")["status"] == "completed"
    assert order == ["interrupted", "second"]          # oldest first; finished/failed jobs untouched
    assert q.get_job("interrupted")["resumed"] is True
    assert sorted(p.name for p in interrupted.iterdir()) == ["doc.mp3", "doc.txt", "job.json"]
    assert q.get_job("done")["status"] == "completed"
    assert q.get_job("broken")["status"] == "failed"


def test_resume_reports_count(tmp_path, settings, monkeypatch):
    setup = JobQueue(tmp_path / "jobs", settings, resume=False)
    make_job(setup, "a")
    monkeypatch.setattr(JobQueue, "_worker", lambda self: None)  # don't run, just queue
    q = JobQueue(tmp_path / "jobs", settings)
    assert q.queue.qsize() == 1
    assert q.resume_pending() == 1  # still queued on disk, so found again


# --- estimates ---------------------------------------------------------------------

def test_estimate_uses_defaults_until_jobs_finish(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    assert q.chars_per_second("gtts") == jq_module.DEFAULT_CHARS_PER_SECOND["gtts"]
    assert q.chars_per_second("system") == jq_module.DEFAULT_CHARS_PER_SECOND["system"]
    assert q.chars_per_second("other") == jq_module.FALLBACK_CHARS_PER_SECOND
    assert q.estimate_remaining_seconds("gtts", 2500) == pytest.approx(
        jq_module.FIXED_OVERHEAD_SECONDS + 10.0)


def test_estimate_learns_from_this_machines_finished_jobs(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    for i, rate in enumerate([100, 200, 300]):
        q.save_job({"job_id": f"j{i}", "status": "completed", "engine": "gtts",
                    "text_chars": rate * 10, "synthesis_seconds": 10})
    q.save_job({"job_id": "other-engine", "status": "completed", "engine": "system",
                "text_chars": 99999, "synthesis_seconds": 1})
    q.save_job({"job_id": "failed", "status": "failed", "engine": "gtts"})
    assert q.chars_per_second("gtts") == 200  # median


def test_estimate_only_uses_recent_jobs(tmp_path, settings, monkeypatch):
    monkeypatch.setattr(jq_module, "LEARN_FROM_LAST_N_JOBS", 2)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    for i, seconds in enumerate([10, 10, 100, 100, 100]):    # newest two are the 10 s ones
        q.save_job({"job_id": f"j{i}", "status": "completed", "engine": "gtts", "text_chars": 1000,
                    "synthesis_seconds": seconds, "completed_at": f"2026-01-0{5 - i}T00:00:00"})
    assert q.chars_per_second("gtts") == 100


def test_job_json_is_valid_after_repeated_updates(tmp_path, settings):
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.save_job({"job_id": "c", "n": 0})
    for n in range(50):
        q.update_job("c", {"n": n})
        json.loads((tmp_path / "jobs" / "c" / "job.json").read_text())
    assert not list((tmp_path / "jobs" / "c").glob(".*.tmp"))


def test_learned_speed_excludes_audio_finishing_time(tmp_path, settings, monkeypatch):
    def slow_finish(file_path, engine, voice, speed, output_dir, settings, on_progress, cancel_event=None):
        on_progress("extracting")
        on_progress("synthesizing", text_chars=100, chunks_done=0, chunks_total=1, chars_done=0)
        time.sleep(0.05)                 # synthesis
        on_progress("finishing_audio")
        time.sleep(0.3)                  # slow post-processing (e.g. ffmpeg speed change)
        out = Path(output_dir) / "speech.mp3"
        out.write_bytes(b"a")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", slow_finish)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    make_job(q, "j")
    q.run_job("j")
    job = q.get_job("j")
    assert job["synthesis_seconds"] < 0.25      # finishing time not counted
    assert job["duration_seconds"] >= 0.3


# --- cancel, retry, delete ---------------------------------------------------------------

def test_cancelling_a_queued_job_is_immediate_and_the_worker_skips_it(idle_queue):
    job_id = submit(idle_queue)["job_id"]
    job = idle_queue.cancel_job(job_id)
    assert job["status"] == "cancelled" and job["completed_at"]
    assert idle_queue.run_job(job_id) is None             # what the worker does with it
    assert idle_queue.get_job(job_id)["status"] == "cancelled"


def test_a_cancelled_job_is_not_a_duplicate_so_the_file_can_be_resubmitted(idle_queue):
    first = submit(idle_queue)["job_id"]
    idle_queue.cancel_job(first)
    again = submit(idle_queue)
    assert again["duplicate"] is False and again["job_id"] != first


def test_cancelling_a_running_job_signals_it_and_ends_cancelled(tmp_path, settings, monkeypatch):
    from backend.converters.cancellation import JobCancelled

    started = threading.Event()
    states = {}

    def convert(file_path, engine, voice, speed, output_dir, settings, on_progress, cancel_event=None):
        on_progress("extracting")
        started.set()
        assert cancel_event.wait(5)
        raise JobCancelled()

    monkeypatch.setattr(jq_module, "convert_document", convert)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    q.enqueue(make_job(q, "j"))
    assert started.wait(5)

    states["requested"] = q.cancel_job("j")
    deadline = time.time() + 5
    while (q.get_job("j")["status"] == "processing" or q._cancel_events) and time.time() < deadline:
        time.sleep(0.02)

    assert states["requested"]["cancel_requested"] is True and states["requested"]["status"] == "processing"
    job = q.get_job("j")
    assert job["status"] == "cancelled" and job["cancel_requested"] is False and job["completed_at"]
    assert q._cancel_events == {}


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
def test_only_active_jobs_can_be_cancelled(idle_queue, status):
    job_id = submit(idle_queue)["job_id"]
    idle_queue.update_job(job_id, {"status": status})
    with pytest.raises(jq_module.InvalidJobState, match=status):
        idle_queue.cancel_job(job_id)


def test_cancel_retry_delete_unknown_job(idle_queue):
    for action in (idle_queue.cancel_job, idle_queue.retry_job, idle_queue.delete_job):
        with pytest.raises(KeyError):
            action("nope")


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_retry_requeues_the_same_job_with_a_clean_slate(idle_queue, status):
    job_id = submit(idle_queue)["job_id"]
    idle_queue.queue.get_nowait()
    idle_queue.update_job(job_id, {"status": status, "error": "boom", "stage": "synthesizing",
                                   "chunks_done": 3, "chunks_total": 9, "notice": "x",
                                   "estimated_seconds": 50, "completed_at": "2026-01-01T00:00:00"})
    job = idle_queue.retry_job(job_id)
    assert job["status"] == "queued" and job["retries"] == 1
    assert all(job[k] is None for k in ("error", "stage", "chunks_done", "chunks_total", "notice",
                                        "estimated_seconds", "completed_at", "output_file"))
    assert idle_queue.queue.get_nowait() == job_id
    idle_queue.update_job(job_id, {"status": "failed"})
    assert idle_queue.retry_job(job_id)["retries"] == 2


@pytest.mark.parametrize("status", ["queued", "processing", "completed"])
def test_only_failed_or_cancelled_jobs_can_be_retried(idle_queue, status):
    job_id = submit(idle_queue)["job_id"]
    idle_queue.update_job(job_id, {"status": status})
    with pytest.raises(jq_module.InvalidJobState, match="failed or cancelled"):
        idle_queue.retry_job(job_id)


def test_retry_is_refused_when_the_same_conversion_exists_elsewhere(idle_queue):
    old = submit(idle_queue)["job_id"]
    idle_queue.update_job(old, {"status": "failed"})
    newer = submit(idle_queue)["job_id"]                  # resubmitted after the failure
    idle_queue.update_job(old, {"status": "failed"})
    with pytest.raises(jq_module.InvalidJobState, match="already being converted"):
        idle_queue.retry_job(old)
    assert idle_queue.get_job(newer)["status"] == "queued"


def test_delete_removes_folder_index_and_fingerprint(idle_queue):
    job_id = submit(idle_queue)["job_id"]
    idle_queue.update_job(job_id, {"status": "failed"})
    folder = idle_queue.job_dir(job_id)
    fingerprint = idle_queue.get_job(job_id)["fingerprint"]

    idle_queue.delete_job(job_id)
    assert not folder.exists()
    with pytest.raises(KeyError):
        idle_queue.get_job(job_id)
    assert fingerprint not in idle_queue._fingerprints
    assert idle_queue.list_jobs() == []


def test_delete_keeps_other_jobs_with_the_same_fingerprint_indexed(idle_queue):
    first = submit(idle_queue)["job_id"]
    idle_queue.update_job(first, {"status": "failed"})
    second = submit(idle_queue)["job_id"]
    idle_queue.update_job(second, {"status": "failed"})
    idle_queue.delete_job(first)
    assert [j["job_id"] for j in idle_queue.list_jobs()] == [second]
    assert idle_queue._fingerprints[idle_queue.get_job(second)["fingerprint"]] == [second]


@pytest.mark.parametrize("status", ["queued", "processing"])
def test_active_jobs_cannot_be_deleted(idle_queue, status):
    job_id = submit(idle_queue)["job_id"]
    idle_queue.update_job(job_id, {"status": status})
    with pytest.raises(jq_module.InvalidJobState, match="Cancel the job"):
        idle_queue.delete_job(job_id)
    assert idle_queue.job_dir(job_id).is_dir()
