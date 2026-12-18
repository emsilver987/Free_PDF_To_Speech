"""Async job queue for batch conversions"""

import json
import os
from pathlib import Path
from datetime import datetime
import threading
import queue
import logging
import sys

# Add backend directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from converters.pipeline import convert_document

logger = logging.getLogger(__name__)


class JobQueue:
    """Manages async conversion jobs"""
    
    def __init__(self, jobs_dir):
        self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(exist_ok=True)
        self.queue = queue.Queue()
        
        # Start worker thread
        self.worker_thread = threading.Thread(target=self._worker, daemon=True)
        self.worker_thread.start()
    
    def save_job(self, job_data):
        """Persist job metadata so it can be looked up by status/download endpoints.

        Written to a temp file and renamed into place: os.replace is atomic, so a
        concurrent status poll never sees a half-written (or truncated, empty) file.
        """
        job_file = self.jobs_dir / f"{job_data['job_id']}.json"
        tmp_file = job_file.with_name(f".{job_file.name}.{threading.get_ident()}.tmp")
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
        job_file = self.jobs_dir / f"{job_id}.json"
        
        if not job_file.exists():
            raise KeyError(f"Job not found: {job_id}")
        
        with open(job_file, "r") as f:
            return json.load(f)
    
    def update_job(self, job_id, updates):
        """Update job metadata"""
        job_data = self.get_job(job_id)
        job_data.update(updates)
        self.save_job(job_data)
    
    def _worker(self):
        """Background worker that processes queued jobs"""
        while True:
            try:
                job_id = self.queue.get()
                self._process_job(job_id)
            except Exception as e:
                logger.error(f"Worker error: {str(e)}")
    
    def _process_job(self, job_id):
        """Process a single job"""
        try:
            job_data = self.get_job(job_id)
            
            # Update status
            self.update_job(job_id, {
                "status": "processing",
                "started_at": datetime.now().isoformat()
            })
            
            final_path = convert_document(
                job_data["file_path"],
                engine=job_data["engine"],
                voice=job_data["voice"],
                speed=job_data["speed"],
                output_dir=Path("outputs"),
            )
            
            # Mark complete
            self.update_job(job_id, {
                "status": "completed",
                "completed_at": datetime.now().isoformat(),
                "output_file": str(final_path)
            })
            
            logger.info(f"Job completed: {job_id} -> {final_path}")
        
        except Exception as e:
            logger.error(f"Job failed: {job_id}: {str(e)}")
            self.update_job(job_id, {
                "status": "failed",
                "completed_at": datetime.now().isoformat(),
                "error": str(e)
            })
