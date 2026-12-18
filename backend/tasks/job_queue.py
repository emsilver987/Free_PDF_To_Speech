"""Persistent job store and background queue, with progress and time estimates.

Every job lives in its own folder so nothing is lost between sessions:

    jobs/<job_id>/job.json        status, settings, timings
    jobs/<job_id>/<document>      the original upload
    jobs/<job_id>/<document>.mp3  the finished audio

Paths inside job.json are relative to the job folder, so moving the project
doesn't break old jobs. Jobs left queued or interrupted mid-conversion are
resumed automatically when the server starts.
"""

import json
import os
import shutil
import statistics
from pathlib import Path
from datetime import datetime
import threading
import queue
import logging
import sys

# Add backend directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from converters.pipeline import STAGE_FINISHING, STAGE_SYNTHESIZING, convert_document

logger = logging.getLogger(__name__)

JOB_FILE = "job.json"

# Typical speech-synthesis throughput (characters/second) used until this machine
# has finished a few jobs of its own. gTTS makes one web request per ~100 chars;
# system TTS runs locally and is much faster.
DEFAULT_CHARS_PER_SECOND = {"gtts": 250.0, "system": 1500.0}
FALLBACK_CHARS_PER_SECOND = 250.0
FIXED_OVERHEAD_SECONDS = 2.0      # audio post-processing, file I/O
LEARN_FROM_LAST_N_JOBS = 10


def _now():
    return datetime.now()


def _seconds_since(iso_timestamp, now=None):
    return max(0.0, ((now or _now()) - datetime.fromisoformat(iso_timestamp)).total_seconds())


class JobQueue:
    """Manages conversion jobs: persistence, background processing, progress"""

    def __init__(self, jobs_dir, resume=True):
        self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.queue = queue.Queue()
        if resume:
            self.resume_pending()

        # Start worker thread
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
        """Add job to queue"""
        self.save_job(job_data)
        self.queue.put(job_data["job_id"])
        logger.info(f"Queued job: {job_data['job_id']}")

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
                logger.warning(f"Skipping unreadable job file {job_file}")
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

    # --- resume after restart -------------------------------------------------------

    def resume_pending(self):
        """Re-queue jobs left queued, or interrupted while processing, last session"""
        pending = [j for j in self.list_jobs() if j.get("status") in ("queued", "processing")]
        for job in sorted(pending, key=lambda j: j.get("created_at") or ""):
            if job["status"] == "processing":
                logger.info(f"Restarting interrupted job {job['job_id']}")
                job.pop("elapsed_seconds", None)
                job.update({"status": "queued", "stage": None, "started_at": None,
                            "estimated_seconds": None, "resumed": True})
            self.enqueue(job)
        if pending:
            logger.info(f"Resumed {len(pending)} job(s) from the previous session")
        return len(pending)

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
        """Convert a saved job, recording stage, estimate and outcome as it goes.

        The audio is written into the job's folder and named after the document.
        Returns the output path; re-raises conversion errors after recording them.
        Used by both the background worker and synchronous /api/convert requests.
        """
        job_data = self.get_job(job_id)
        folder = self.job_dir(job_id)
        started_at = _now()
        self.update_job(job_id, {"status": "processing", "stage": None, "error": None,
                                 "started_at": started_at.isoformat()})
        timings = {}

        def on_progress(stage, text_chars=None):
            updates = {"stage": stage}
            if stage == STAGE_FINISHING:
                timings["synthesis_finished"] = _now()
            if stage == STAGE_SYNTHESIZING:
                timings["synthesis_started"] = _now()
                elapsed = (timings["synthesis_started"] - started_at).total_seconds()
                remaining = self.estimate_remaining_seconds(job_data["engine"], text_chars)
                updates.update({
                    "text_chars": text_chars,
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
                on_progress=on_progress,
            ))
            final_path = folder / f"{Path(job_data['source_file']).stem}{audio.suffix}"
            if audio.resolve() != final_path.resolve():
                shutil.move(str(audio), str(final_path))
        except Exception as e:
            logger.error(f"Job failed: {job_id}: {str(e)}")
            self.update_job(job_id, {
                "status": "failed",
                "completed_at": _now().isoformat(),
                "error": str(e),
            })
            raise

        finished = _now()
        updates = {
            "status": "completed",
            "completed_at": finished.isoformat(),
            "duration_seconds": round((finished - started_at).total_seconds(), 1),
            "output_file": final_path.name,
        }
        if "synthesis_started" in timings:
            # Feeds chars_per_second() so later estimates match this machine. Only the
            # synthesis itself: post-processing is covered by FIXED_OVERHEAD_SECONDS.
            synthesis_end = timings.get("synthesis_finished", finished)
            updates["synthesis_seconds"] = max(
                0.01, round((synthesis_end - timings["synthesis_started"]).total_seconds(), 2))
        self.update_job(job_id, updates)
        logger.info(f"Job completed: {job_id} -> {final_path}")
        return final_path

    def _worker(self):
        """Background worker that processes queued jobs"""
        while True:
            job_id = self.queue.get()
            try:
                self.run_job(job_id)
            except Exception as e:
                logger.error(f"Worker error on job {job_id}: {str(e)}")
