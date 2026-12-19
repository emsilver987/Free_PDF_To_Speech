"""Persistent job store and single-worker queue, with progress and time estimates.

Every job lives in its own folder so nothing is lost between sessions:

    jobs/<job_id>/job.json        status, settings, timings
    jobs/<job_id>/<document>      the original upload
    jobs/<job_id>/<document>.mp3  the finished audio

Paths inside job.json are relative to the job folder, so moving the project
doesn't break old jobs. Jobs left queued or interrupted mid-conversion are
resumed automatically when the server starts.

One worker thread runs one job at a time, in the order they were submitted.
Submitting a file that is already queued, running or converted (same content and
same engine, voice and speed) does not create a second job.
"""

import hashlib
import json
import logging
import os
import queue
import shutil
import statistics
import threading
import uuid
from datetime import datetime
from pathlib import Path

from ..converters.pipeline import STAGE_FINISHING, STAGE_SYNTHESIZING, convert_document

logger = logging.getLogger(__name__)

JOB_FILE = "job.json"

# What happened to a submitted file
OUTCOME_QUEUED = "queued"
OUTCOME_ALREADY_COMPLETED = "already_completed"
OUTCOME_ALREADY_IN_PROGRESS = "already_in_progress"

ACTIVE_STATUSES = ("queued", "processing")

# Typical speech-synthesis throughput (characters/second) used until this machine
# has finished a few jobs of its own. gTTS makes one web request per ~100 chars;
# system TTS runs locally and is much faster.
DEFAULT_CHARS_PER_SECOND = {"gtts": 250.0, "system": 1500.0}
FALLBACK_CHARS_PER_SECOND = 250.0
FIXED_OVERHEAD_SECONDS = 2.0      # audio post-processing, file I/O
LEARN_FROM_LAST_N_JOBS = 10
HASH_BLOCK_BYTES = 1024 * 1024


def _now():
    return datetime.now()


def _seconds_since(iso_timestamp, now=None):
    return max(0.0, ((now or _now()) - datetime.fromisoformat(iso_timestamp)).total_seconds())


def hash_stream(stream):
    """SHA-256 of an uploaded file's content; leaves the stream rewound"""
    digest = hashlib.sha256()
    stream.seek(0)
    for block in iter(lambda: stream.read(HASH_BLOCK_BYTES), b""):
        digest.update(block)
    stream.seek(0)
    return digest.hexdigest()


def conversion_fingerprint(content_hash, engine, voice, speed):
    """Identifies one conversion: the same document with the same settings gives the same audio"""
    settings = f"{content_hash}|{engine}|{voice or 'default'}|{speed:.2f}"
    return hashlib.sha256(settings.encode()).hexdigest()


class JobQueue:
    """Manages conversion jobs: persistence, the background worker, progress"""

    def __init__(self, jobs_dir, settings, resume=True):
        self.jobs_dir = Path(jobs_dir)
        self.settings = settings
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.queue = queue.Queue()
        # Serialises "is this file already known?" + "create the job", so two uploads
        # of the same file arriving together can't both start a conversion
        self._submit_lock = threading.Lock()
        if resume:
            self.resume_pending()

        self.worker_thread = threading.Thread(target=self._worker, daemon=True)
        self.worker_thread.start()

    # --- storage ------------------------------------------------------------------

    def job_dir(self, job_id):
        if not job_id or "/" in job_id or "\\" in job_id or job_id.startswith("."):
            raise KeyError(f"Invalid job id: {job_id}")
        return self.jobs_dir / job_id

    def save_job(self, job_data):
        """Persist job metadata so it can be looked up by status/download endpoints.

        Written to a temp file and renamed into place: os.replace is atomic, so a
        concurrent status poll never sees a half-written (or truncated, empty) file.
        """
        folder = self.job_dir(job_data["job_id"])
        folder.mkdir(parents=True, exist_ok=True)
        job_file = folder / JOB_FILE
        tmp_file = folder / f".{JOB_FILE}.{threading.get_ident()}.tmp"
        with open(tmp_file, "w") as f:
            json.dump(job_data, f, indent=2)
        os.replace(tmp_file, job_file)

    def enqueue(self, job_data):
        """Save a job and add it to the queue"""
        self.save_job(job_data)
        self.queue.put(job_data["job_id"])
        logger.info("Queued job %s (%s)", job_data["job_id"], job_data.get("filename"))

    def get_job(self, job_id):
        """Get job metadata and status"""
        job_file = self.job_dir(job_id) / JOB_FILE
        if not job_file.exists():
            raise KeyError(f"Job not found: {job_id}")
        with open(job_file, "r") as f:
            return json.load(f)

    def get_job_status(self, job_id):
        """Job metadata plus elapsed_seconds for running jobs.

        Elapsed time is measured here on the server so clients with a skewed clock
        (e.g. a phone on the LAN) still show correct progress.
        """
        return self._with_elapsed(self.get_job(job_id))

    def list_jobs(self):
        """Every job on disk, newest first (includes previous sessions)"""
        jobs = []
        for job_file in self.jobs_dir.glob(f"*/{JOB_FILE}"):
            try:
                jobs.append(self._with_elapsed(json.loads(job_file.read_text())))
            except (OSError, ValueError):
                logger.warning("Skipping unreadable job file %s", job_file)
        return sorted(jobs, key=lambda j: j.get("created_at") or "", reverse=True)

    def update_job(self, job_id, updates):
        """Update job metadata"""
        job_data = self.get_job(job_id)
        job_data.update(updates)
        self.save_job(job_data)

    def output_path(self, job_id):
        """Absolute path of a completed job's audio, or None"""
        name = self.get_job(job_id).get("output_file")
        return (self.job_dir(job_id) / name).resolve() if name else None

    @staticmethod
    def _with_elapsed(job):
        if job.get("status") == "processing" and job.get("started_at"):
            job["elapsed_seconds"] = round(_seconds_since(job["started_at"]), 1)
        return job

    # --- submitting files ---------------------------------------------------------

    def submit(self, stream, filename, source_file, engine, voice, speed):
        """Queue a conversion of an uploaded file unless it is already known.

        The jobs folder is checked first: if the same content with the same engine,
        voice and speed is queued, running, or already converted (audio still on
        disk), no new job is created. Returns a dict with the filename, job_id,
        outcome (OUTCOME_*) and a message for the user.
        """
        fingerprint = conversion_fingerprint(hash_stream(stream), engine, voice, speed)

        with self._submit_lock:
            existing = self.find_by_fingerprint(fingerprint)
            if existing:
                status = existing["status"]
                outcome = (OUTCOME_ALREADY_IN_PROGRESS if status in ACTIVE_STATUSES
                           else OUTCOME_ALREADY_COMPLETED)
                logger.info("Not queuing %s again: job %s is %s", filename, existing["job_id"], status)
                return {
                    "filename": filename,
                    "job_id": existing["job_id"],
                    "outcome": outcome,
                    "message": self._duplicate_message(filename, status),
                }

            job_id = str(uuid.uuid4())
            folder = self.job_dir(job_id)
            folder.mkdir(parents=True)
            with open(folder / source_file, "wb") as saved:
                shutil.copyfileobj(stream, saved)
            self.enqueue({
                "job_id": job_id,
                "filename": filename,        # original name, for display
                "source_file": source_file,  # inside the job folder
                "fingerprint": fingerprint,
                "engine": engine,
                "voice": voice,
                "speed": speed,
                "status": "queued",
                "created_at": _now().isoformat(),
                "started_at": None,
                "completed_at": None,
                "output_file": None,
                "error": None,
            })
        return {"filename": filename, "job_id": job_id, "outcome": OUTCOME_QUEUED,
                "message": f"{filename} was added to the queue."}

    def find_by_fingerprint(self, fingerprint):
        """A queued/running job, or a completed one whose audio still exists, for this conversion"""
        if not self.jobs_dir.is_dir():
            return None
        completed = None
        for job in self.list_jobs():
            if job.get("fingerprint") != fingerprint:
                continue
            if job.get("status") in ACTIVE_STATUSES:
                return job
            if job.get("status") == "completed" and completed is None and self._has_audio(job):
                completed = job
        return completed

    def _has_audio(self, job):
        name = job.get("output_file")
        return bool(name) and (self.job_dir(job["job_id"]) / name).is_file()

    @staticmethod
    def _duplicate_message(filename, status):
        if status in ACTIVE_STATUSES:
            return (f"{filename} is already being converted with these settings. "
                    "Please wait for it to finish before submitting it again.")
        return (f"{filename} was already converted with these settings, so nothing was "
                "processed again. Download it from the Jobs tab.")

    # --- resume after restart -------------------------------------------------------

    def resume_pending(self):
        """Re-queue jobs left queued, or interrupted while processing, last session"""
        pending = [j for j in self.list_jobs() if j.get("status") in ACTIVE_STATUSES]
        for job in sorted(pending, key=lambda j: j.get("created_at") or ""):
            if job["status"] == "processing":
                logger.info("Restarting interrupted job %s", job["job_id"])
                self._remove_partial_output(self.job_dir(job["job_id"]))
                job.pop("elapsed_seconds", None)
                job.update({"status": "queued", "stage": None, "started_at": None,
                            "estimated_seconds": None, "chunks_done": None,
                            "chunks_total": None, "notice": None, "resumed": True})
            self.enqueue(job)
        if pending:
            logger.info("Resumed %d job(s) from the previous session", len(pending))
        return len(pending)

    @staticmethod
    def _remove_partial_output(folder):
        """Delete what an interrupted conversion left behind (audio parts, raw synthesizer output)"""
        for leftover in [*folder.glob(".parts-*"), *folder.glob("speech_*")]:
            if leftover.is_dir():
                shutil.rmtree(leftover, ignore_errors=True)
            else:
                leftover.unlink(missing_ok=True)

    # --- time estimates ---------------------------------------------------------

    def chars_per_second(self, engine):
        """Synthesis speed for an engine: median of recent finished jobs, else a default"""
        rates = []

        def mtime(path):
            try:
                return os.path.getmtime(path)
            except OSError:  # folder deleted since the glob
                return 0

        job_files = sorted(self.jobs_dir.glob(f"*/{JOB_FILE}"), key=mtime, reverse=True)
        for job_file in job_files[:200]:
            try:
                job = json.loads(job_file.read_text())
            except (OSError, ValueError):
                continue
            if (job.get("status") == "completed" and job.get("engine") == engine
                    and job.get("text_chars") and job.get("synthesis_seconds")):
                rates.append(job["text_chars"] / job["synthesis_seconds"])
            if len(rates) >= LEARN_FROM_LAST_N_JOBS:
                break
        if rates:
            return statistics.median(rates)
        return DEFAULT_CHARS_PER_SECOND.get(engine, FALLBACK_CHARS_PER_SECOND)

    def estimate_remaining_seconds(self, engine, text_chars):
        return FIXED_OVERHEAD_SECONDS + text_chars / self.chars_per_second(engine)

    # --- running jobs -------------------------------------------------------------

    def run_job(self, job_id):
        """Convert a saved job, recording stage, progress, estimate and outcome as it goes.

        The audio is written into the job's folder and named after the document.
        Returns the output path; re-raises conversion errors after recording them.
        """
        job_data = self.get_job(job_id)
        folder = self.job_dir(job_id)
        started_at = _now()
        self.update_job(job_id, {"status": "processing", "stage": None, "error": None,
                                 "started_at": started_at.isoformat(), "notice": None,
                                 "chunks_done": None, "chunks_total": None})
        timings = {}

        def on_progress(stage, text_chars=None, chunks_done=None, chunks_total=None,
                        chars_done=0, notice=None):
            updates = {"stage": stage}
            if stage == STAGE_FINISHING:
                timings["synthesis_finished"] = _now()
            if stage == STAGE_SYNTHESIZING:
                now = _now()
                timings.setdefault("synthesis_started", now)
                elapsed = (now - started_at).total_seconds()
                synthesis_elapsed = (now - timings["synthesis_started"]).total_seconds()
                if chars_done and synthesis_elapsed > 0:
                    # Measured speed on this very document beats the historical average
                    remaining = (FIXED_OVERHEAD_SECONDS
                                 + (text_chars - chars_done) * synthesis_elapsed / chars_done)
                else:
                    remaining = self.estimate_remaining_seconds(job_data["engine"], text_chars)
                updates.update({
                    "text_chars": text_chars,
                    "chunks_done": chunks_done,
                    "chunks_total": chunks_total,
                    "notice": notice,
                    "estimated_seconds": round(elapsed + remaining, 1),
                })
            self.update_job(job_id, updates)

        try:
            audio = Path(convert_document(
                folder / job_data["source_file"],
                engine=job_data["engine"],
                voice=job_data["voice"],
                speed=job_data["speed"],
                output_dir=folder,
                settings=self.settings,
                on_progress=on_progress,
            ))
            final_path = folder / f"{Path(job_data['source_file']).stem}{audio.suffix}"
            if audio.resolve() != final_path.resolve():
                shutil.move(str(audio), str(final_path))
        except Exception as e:
            self.update_job(job_id, {
                "status": "failed",
                "completed_at": _now().isoformat(),
                "error": str(e),
                "notice": None,
            })
            raise

        finished = _now()
        updates = {
            "status": "completed",
            "completed_at": finished.isoformat(),
            "duration_seconds": round((finished - started_at).total_seconds(), 1),
            "output_file": final_path.name,
            "notice": None,
        }
        if "synthesis_started" in timings:
            # Feeds chars_per_second() so later estimates match this machine. Only the
            # synthesis itself: post-processing is covered by FIXED_OVERHEAD_SECONDS.
            synthesis_end = timings.get("synthesis_finished", finished)
            updates["synthesis_seconds"] = max(
                0.01, round((synthesis_end - timings["synthesis_started"]).total_seconds(), 2))
        self.update_job(job_id, updates)
        logger.info("Job %s completed -> %s", job_id, final_path)
        return final_path

    def _worker(self):
        """Background worker: runs queued jobs one at a time"""
        while True:
            job_id = self.queue.get()
            try:
                self.run_job(job_id)
            except Exception:
                logger.exception("Job %s failed", job_id)
            finally:
                self.queue.task_done()
