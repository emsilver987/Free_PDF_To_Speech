"""Persistent job store and single-worker queue, with progress and time estimates.

Every job lives in its own folder so nothing is lost between sessions:

    jobs/<job_id>/job.json        status, settings, timings
    jobs/<job_id>/<document>      the original upload
    jobs/<job_id>/<document>.mp3  the finished audio

Paths inside job.json are relative to the job folder, so moving the project
doesn't break old jobs. Jobs left queued or interrupted mid-conversion are
resumed automatically when the server starts.

In memory the queue keeps an index, loaded from those folders at start-up and
written through to job.json on every change:

    _jobs          job_id      -> job record (status, settings, progress ...)
    _fingerprints  fingerprint -> [job_id, ...]   (to spot duplicate submissions)
    queue          FIFO of job_ids waiting for the worker

so status polls and duplicate checks are dictionary lookups, not folder scans. One
lock guards the index. One worker thread runs one job at a time, in submission order.
Submitting a file that is already queued, running or converted (same content and the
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
from enum import Enum
from pathlib import Path

from ..converters.cancellation import JobCancelled
from ..converters.pipeline import STAGE_FINISHING, STAGE_SYNTHESIZING, convert_document

logger = logging.getLogger(__name__)

JOB_FILE = "job.json"


class InvalidJobState(Exception):
    """The requested action isn't possible in the job's current state (e.g. deleting a running job)"""


class JobStatus(str, Enum):
    """Where a job is in its life. Stored in job.json as the plain lowercase string."""

    QUEUED = "queued"          # waiting for the worker
    PROCESSING = "processing"  # the worker is converting it
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"    # stopped by the user

    @staticmethod
    def is_active(status):
        """True while a job still needs (or is getting) the worker: queued or processing"""
        return status in (JobStatus.QUEUED.value, JobStatus.PROCESSING.value)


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
    """Manages conversion jobs: the in-memory index, persistence, the worker, progress"""

    def __init__(self, jobs_dir, settings, resume=True):
        self.jobs_dir = Path(jobs_dir)
        self.settings = settings
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.queue = queue.Queue()
        # Guards _jobs and _fingerprints, and makes "is this file already known?" +
        # "create the job" one step, so two uploads of the same file arriving together
        # can't both start a conversion
        self._lock = threading.RLock()
        self._jobs = {}
        self._fingerprints = {}
        self._cancel_events = {}    # job_id -> Event, for the job the worker is running
        self._load_index()
        if resume:
            self.resume_pending()

        self.worker_thread = threading.Thread(target=self._worker, daemon=True)
        self.worker_thread.start()

    # --- the index ----------------------------------------------------------------

    def _load_index(self):
        """Read every job.json once, at start-up"""
        for job_file in self.jobs_dir.glob(f"*/{JOB_FILE}"):
            try:
                job = json.loads(job_file.read_text())
                self._index(job["job_id"], job)
            except (OSError, ValueError, KeyError):
                logger.warning("Skipping unreadable job file %s", job_file)

    def _index(self, job_id, job):
        self._jobs[job_id] = job
        fingerprint = job.get("fingerprint")
        if fingerprint:
            ids = self._fingerprints.setdefault(fingerprint, [])
            if job_id not in ids:
                ids.append(job_id)

    # --- storage ------------------------------------------------------------------

    def job_dir(self, job_id):
        if not job_id or "/" in job_id or "\\" in job_id or job_id.startswith("."):
            raise KeyError(f"Invalid job id: {job_id}")
        return self.jobs_dir / job_id

    def save_job(self, job_data):
        """Record a job in the index and persist it to its job.json.

        Written to a temp file and renamed into place: os.replace is atomic, so a crash
        mid-write never leaves a truncated job.json behind.
        """
        job_id = job_data["job_id"]
        folder = self.job_dir(job_id)
        with self._lock:
            self._index(job_id, dict(job_data))
            folder.mkdir(parents=True, exist_ok=True)
            tmp_file = folder / f".{JOB_FILE}.tmp"
            with open(tmp_file, "w") as f:
                json.dump(job_data, f, indent=2)
            os.replace(tmp_file, folder / JOB_FILE)

    def enqueue(self, job_data):
        """Save a job and add it to the queue"""
        self.save_job(job_data)
        self.queue.put(job_data["job_id"])
        logger.info("Queued job %s (%s)", job_data["job_id"], job_data.get("filename"))

    def get_job(self, job_id):
        """A copy of the job's record (KeyError if there is no such job)"""
        self.job_dir(job_id)   # rejects ids that could point outside the jobs folder
        with self._lock:
            try:
                return dict(self._jobs[job_id])
            except KeyError:
                raise KeyError(f"Job not found: {job_id}") from None

    def get_job_status(self, job_id):
        """Job record plus elapsed_seconds for running jobs.

        Elapsed time is measured here on the server so clients with a skewed clock
        (e.g. a phone on the LAN) still show correct progress.
        """
        return self._with_elapsed(self.get_job(job_id))

    def list_jobs(self):
        """Every job, newest first (includes previous sessions)"""
        with self._lock:
            jobs = [self._with_elapsed(dict(job)) for job in self._jobs.values()]
        return sorted(jobs, key=lambda j: j.get("created_at") or "", reverse=True)

    def update_job(self, job_id, updates):
        """Merge updates into a job's record and persist it"""
        with self._lock:
            job_data = self.get_job(job_id)
            job_data.update(updates)
            self.save_job(job_data)

    def output_path(self, job_id):
        """Absolute path of a completed job's audio, or None"""
        name = self.get_job(job_id).get("output_file")
        return (self.job_dir(job_id) / name).resolve() if name else None

    @staticmethod
    def _with_elapsed(job):
        if job.get("status") == JobStatus.PROCESSING.value and job.get("started_at"):
            job["elapsed_seconds"] = round(_seconds_since(job["started_at"]), 1)
        return job

    # --- cancel, retry, delete ------------------------------------------------------

    def cancel_job(self, job_id):
        """Stop a queued or running job.

        A queued job is cancelled at once. A running job is asked to stop: it halts
        before its next chunk (or the end of the current retry wait), so `cancel_requested`
        is set until then. InvalidJobState for a job that has already finished.
        """
        with self._lock:
            job = self.get_job(job_id)
            if job["status"] == JobStatus.QUEUED.value:
                self.update_job(job_id, {"status": JobStatus.CANCELLED.value,
                                         "completed_at": _now().isoformat(), "notice": None})
            elif job["status"] == JobStatus.PROCESSING.value:
                event = self._cancel_events.get(job_id)
                if event is not None:
                    event.set()
                self.update_job(job_id, {"cancel_requested": True})
            else:
                raise InvalidJobState(f"Only queued or running jobs can be cancelled (this one is {job['status']})")
            logger.info("Cancel requested for job %s (%s)", job_id, job["status"])
            return self.get_job_status(job_id)

    def retry_job(self, job_id):
        """Run a failed or cancelled job again, in place (same folder, same settings)"""
        with self._lock:
            job = self.get_job(job_id)
            if job["status"] not in (JobStatus.FAILED.value, JobStatus.CANCELLED.value):
                raise InvalidJobState(f"Only failed or cancelled jobs can be retried (this one is {job['status']})")
            other = self.find_by_fingerprint(job.get("fingerprint"))
            if other and other["job_id"] != job_id:
                raise InvalidJobState(
                    f"{job['filename']} was submitted again and is already "
                    f"{'being converted' if JobStatus.is_active(other['status']) else 'converted'}; "
                    "use that job instead.")
            job.update({"status": JobStatus.QUEUED.value, "stage": None, "error": None,
                        "started_at": None, "completed_at": None, "estimated_seconds": None,
                        "chunks_done": None, "chunks_total": None, "notice": None,
                        "output_file": None, "cancel_requested": False, "resumed": False,
                        "retries": job.get("retries", 0) + 1})
            self.enqueue(job)
            return self.get_job_status(job_id)

    def delete_job(self, job_id):
        """Remove a finished job: its record, its folder, the document and the audio"""
        with self._lock:
            job = self.get_job(job_id)
            if JobStatus.is_active(job["status"]):
                raise InvalidJobState("Cancel the job before deleting it")
            shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
            del self._jobs[job_id]
            fingerprint = job.get("fingerprint")
            if fingerprint in self._fingerprints:
                self._fingerprints[fingerprint].remove(job_id)
                if not self._fingerprints[fingerprint]:
                    del self._fingerprints[fingerprint]
            logger.info("Deleted job %s (%s)", job_id, job.get("filename"))

    # --- submitting files ---------------------------------------------------------

    def submit(self, stream, filename, source_file, engine, voice, speed):
        """Queue a conversion of an uploaded file unless it is already known.

        If the same content with the same engine, voice and speed is queued, running,
        or already converted (audio still on disk), no new job is created. Returns a
        dict: filename, job_id, duplicate (True if an existing job was found), status
        (that job's status) and a message for the user.
        """
        fingerprint = conversion_fingerprint(hash_stream(stream), engine, voice, speed)

        with self._lock:
            existing = self.find_by_fingerprint(fingerprint)
            if existing:
                logger.info("Not queuing %s again: job %s is %s",
                            filename, existing["job_id"], existing["status"])
                return {
                    "filename": filename,
                    "job_id": existing["job_id"],
                    "duplicate": True,
                    "status": existing["status"],
                    "message": self._duplicate_message(filename, existing["status"]),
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
                "status": JobStatus.QUEUED.value,
                "created_at": _now().isoformat(),
                "started_at": None,
                "completed_at": None,
                "output_file": None,
                "error": None,
            })
        return {"filename": filename, "job_id": job_id, "duplicate": False,
                "status": JobStatus.QUEUED.value, "message": f"{filename} was added to the queue."}

    def find_by_fingerprint(self, fingerprint):
        """A queued/running job, or a completed one whose audio still exists, for this conversion.

        The index says what was submitted; the jobs folder says what still exists. A job
        whose folder (or audio) has since been deleted by hand doesn't count.
        """
        with self._lock:
            completed = None
            for job_id in self._fingerprints.get(fingerprint, []):
                job = self._jobs[job_id]
                if not self.job_dir(job_id).is_dir():
                    continue
                if JobStatus.is_active(job.get("status")):
                    return dict(job)
                if (job.get("status") == JobStatus.COMPLETED.value and self._has_audio(job)
                        and (completed is None
                             or (job.get("completed_at") or "") > (completed.get("completed_at") or ""))):
                    completed = job
            return dict(completed) if completed else None

    def _has_audio(self, job):
        name = job.get("output_file")
        return bool(name) and (self.job_dir(job["job_id"]) / name).is_file()

    @staticmethod
    def _duplicate_message(filename, status):
        if JobStatus.is_active(status):
            return (f"{filename} is already being converted with these settings. "
                    "Please wait for it to finish before submitting it again.")
        return (f"{filename} was already converted with these settings, so nothing was "
                "processed again. Download it from the Jobs tab.")

    # --- resume after restart -------------------------------------------------------

    def resume_pending(self):
        """Re-queue jobs left queued, or interrupted while processing, last session"""
        with self._lock:
            pending = [dict(j) for j in self._jobs.values() if JobStatus.is_active(j.get("status"))]
        for job in sorted(pending, key=lambda j: j.get("created_at") or ""):
            if job["status"] == JobStatus.PROCESSING.value:
                logger.info("Restarting interrupted job %s", job["job_id"])
                self._remove_partial_output(self.job_dir(job["job_id"]))
                job.pop("elapsed_seconds", None)
                job.update({"status": JobStatus.QUEUED.value, "stage": None, "started_at": None,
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
        with self._lock:
            finished = [j for j in self._jobs.values()
                        if j.get("status") == JobStatus.COMPLETED.value and j.get("engine") == engine
                        and j.get("text_chars") and j.get("synthesis_seconds")]
        finished.sort(key=lambda j: j.get("completed_at") or j.get("created_at") or "", reverse=True)
        rates = [j["text_chars"] / j["synthesis_seconds"] for j in finished[:LEARN_FROM_LAST_N_JOBS]]
        if rates:
            return statistics.median(rates)
        return DEFAULT_CHARS_PER_SECOND.get(engine, FALLBACK_CHARS_PER_SECOND)

    def estimate_remaining_seconds(self, engine, text_chars):
        return FIXED_OVERHEAD_SECONDS + text_chars / self.chars_per_second(engine)

    # --- running jobs -------------------------------------------------------------

    def run_job(self, job_id):
        """Convert a saved job, recording stage, progress, estimate and outcome as it goes.

        The audio is written into the job's folder and named after the document.
        Returns the output path (None if the job was cancelled); re-raises conversion
        errors after recording them.
        """
        folder = self.job_dir(job_id)
        started_at = _now()
        cancel_event = threading.Event()
        with self._lock:
            job_data = self.get_job(job_id)
            if job_data["status"] == JobStatus.CANCELLED.value:
                logger.info("Skipping job %s: it was cancelled while waiting", job_id)
                return None
            self.update_job(job_id, {"status": JobStatus.PROCESSING.value, "stage": None, "error": None,
                                     "started_at": started_at.isoformat(), "notice": None,
                                     "chunks_done": None, "chunks_total": None, "cancel_requested": False})
            self._cancel_events[job_id] = cancel_event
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
                cancel_event=cancel_event,
            ))
            final_path = folder / f"{Path(job_data['source_file']).stem}{audio.suffix}"
            if audio.resolve() != final_path.resolve():
                shutil.move(str(audio), str(final_path))
        except JobCancelled:
            self.update_job(job_id, {
                "status": JobStatus.CANCELLED.value,
                "completed_at": _now().isoformat(),
                "stage": None, "notice": None, "cancel_requested": False,
            })
            logger.info("Job %s cancelled", job_id)
            return None
        except Exception as e:
            self.update_job(job_id, {
                "status": JobStatus.FAILED.value,
                "completed_at": _now().isoformat(),
                "error": str(e),
                "notice": None,
                "cancel_requested": False,
            })
            raise
        finally:
            with self._lock:
                self._cancel_events.pop(job_id, None)

        finished = _now()
        updates = {
            "status": JobStatus.COMPLETED.value,
            "completed_at": finished.isoformat(),
            "duration_seconds": round((finished - started_at).total_seconds(), 1),
            "output_file": final_path.name,
            "notice": None,
            "cancel_requested": False,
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
