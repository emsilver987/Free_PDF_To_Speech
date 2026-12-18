"""
Document-to-Speech REST API
Handles document conversion with configurable TTS engines and audio processing
"""

from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from werkzeug.utils import secure_filename
import os
import uuid
from pathlib import Path
from datetime import datetime
import logging
import sys

# Add backend directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from converters.document_processor import DocumentProcessor, SUPPORTED_EXTENSIONS
from converters.tts_engine import TTSEngine
from tasks.job_queue import JobQueue

# Setup
app = Flask(__name__)
CORS(app)
logger = logging.getLogger(__name__)

# Config
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Each job (original document + audio + status) lives in jobs/<job_id>/ - see tasks/job_queue.py
JOBS_FOLDER = Path(os.environ.get("JOBS_DIR", PROJECT_ROOT / "jobs"))
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100MB

app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_SIZE

# Initialize job queue (re-queues anything left unfinished last session)
job_queue = JobQueue(JOBS_FOLDER)

UNSUPPORTED_TYPE_MESSAGE = (
    "Unsupported file type. Supported: " + ", ".join(sorted(SUPPORTED_EXTENSIONS))
)


FRONTEND_PORT = int(os.environ.get("FRONTEND_PORT", 8080))


@app.errorhandler(413)
def file_too_large(error):
    limit_mb = MAX_FILE_SIZE // (1024 * 1024)
    return jsonify({"error": f"File is too large - the limit is {limit_mb} MB per upload."}), 413


@app.route("/", methods=["GET"])
def index():
    """The API root: report health and point people to the web UI.

    Flask prints this server's address on startup, so it's the link people click.
    """
    host = request.host.rsplit(":", 1)[0]
    payload = health_payload()
    payload.update({
        "service": "Document-to-Speech backend API",
        "message": "This is the backend API, not the web UI. Open the UI at the address below.",
        "web_ui": f"http://{host}:{FRONTEND_PORT}",
        "endpoints": {
            "health": "GET /api/health",
            "voices": "GET /api/voices?engine=gtts|system",
            "convert": "POST /api/convert",
            "batch": "POST /api/batch",
            "jobs": "GET /api/jobs",
            "job_status": "GET /api/jobs/<job_id>",
            "download": "GET /api/download/<job_id>",
        },
    })
    return jsonify(payload)


@app.route("/api/health", methods=["GET"])
def health():
    """Health check endpoint"""
    return jsonify(health_payload())


def health_payload():
    import shutil
    
    ffmpeg_available = shutil.which('ffmpeg') is not None and shutil.which('ffprobe') is not None
    tesseract_available = shutil.which('tesseract') is not None
    
    warnings = []
    if not ffmpeg_available:
        warnings.append("ffmpeg not installed - speed and volume adjustment disabled")
    if not tesseract_available:
        warnings.append("tesseract not installed - image files and OCR for scanned PDFs disabled")
    
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "features": {
            "ffmpeg": ffmpeg_available,
            "tesseract": tesseract_available
        },
        "warnings": warnings if warnings else None,
        "supported_formats": sorted(SUPPORTED_EXTENSIONS)
    }


@app.route("/api/voices", methods=["GET"])
def list_voices():
    """Get available voices for all TTS engines"""
    engine_type = request.args.get("engine", "gtts")  # gtts, elevenlabs, coqui, system
    
    try:
        tts = TTSEngine()
        voices = tts.get_voices(engine_type)
        return jsonify({
            "engine": engine_type,
            "voices": voices
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/convert", methods=["POST"])
def convert_document_endpoint():
    """
    Main conversion endpoint
    
    Form data:
    - file: Document file (required) - PDF, EPUB, MOBI, DOCX, ODT, RTF, TXT, MD, HTML, or image
    - engine: TTS engine (gtts, elevenlabs, coqui, system) - default: gtts
    - voice: Voice ID - optional
    - speed: Speech speed 0.5-2.0 - default: 1.0
    - async: Run asynchronously - default: false
    """
    
    # Validate file
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400
    
    file = request.files["file"]
    if file.filename == "" or not allowed_file(file.filename):
        return jsonify({"error": UNSUPPORTED_TYPE_MESSAGE}), 400
    
    # Parse parameters
    engine = request.form.get("engine", "gtts")
    voice = request.form.get("voice")
    speed = float(request.form.get("speed", 1.0))
    async_mode = request.form.get("async", "false").lower() == "true"
    
    # Validate parameters
    if not (0.5 <= speed <= 2.0):
        return jsonify({"error": "Speed must be between 0.5 and 2.0"}), 400
    
    job_data = create_job(file, engine, voice, speed)
    job_id = job_data["job_id"]
    
    if async_mode:
        # Queue for async processing
        job_queue.enqueue(job_data)
        return jsonify({
            "job_id": job_id,
            "status": "queued",
            "message": "Conversion queued. Check status with /api/jobs/{job_id}"
        }), 202
    
    # Synchronous processing - recorded in the job store like any other job,
    # so it shows in the Jobs tab and the download_url works
    try:
        job_queue.run_job(job_id)
    except Exception as e:
        logger.error(f"Conversion failed for job {job_id}: {str(e)}")
        return jsonify({"error": str(e), "job_id": job_id}), 500
    return jsonify({
        "job_id": job_id,
        "status": "completed",
        "download_url": f"/api/download/{job_id}"
    }), 200


@app.route("/api/batch", methods=["POST"])
def batch_convert():
    """
    Batch conversion endpoint
    
    JSON body:
    {
        "files": [list of file upload objects],
        "engine": "gtts",
        "voice": "optional",
        "speed": 1.0
    }
    """
    
    if "files" not in request.files:
        return jsonify({"error": "No files provided"}), 400
    
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "No files provided"}), 400
    
    engine = request.form.get("engine", "gtts")
    voice = request.form.get("voice")
    speed = float(request.form.get("speed", 1.0))
    
    job_ids = []
    
    for file in files:
        if file and allowed_file(file.filename):
            job_data = create_job(file, engine, voice, speed)
            job_queue.enqueue(job_data)
            job_ids.append(job_data["job_id"])
    
    return jsonify({
        "job_count": len(job_ids),
        "job_ids": job_ids,
        "message": "All files queued for batch processing"
    }), 202


@app.route("/api/jobs", methods=["GET"])
def list_jobs():
    """All jobs on disk, newest first - including ones from previous sessions"""
    return jsonify({"jobs": job_queue.list_jobs()})


@app.route("/api/jobs/<job_id>", methods=["GET"])
def get_job_status(job_id):
    """Get status of a conversion job"""
    try:
        return jsonify(job_queue.get_job_status(job_id)), 200
    except KeyError:
        return jsonify({"error": "Job not found"}), 404


@app.route("/api/download/<job_id>", methods=["GET"])
def download_file(job_id):
    """Download converted audio file"""
    try:
        job_data = job_queue.get_job(job_id)
        
        if job_data["status"] != "completed":
            return jsonify({"error": "Conversion not completed"}), 400
        
        output_path = job_queue.output_path(job_id)
        if output_path is None or not output_path.exists():
            return jsonify({"error": "File not found"}), 404
        
        return send_file(output_path, as_attachment=True, download_name=output_path.name)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def stored_filename(filename):
    """Safe on-disk name that always keeps the extension.

    secure_filename() drops non-ASCII characters, so "日本.md" would become "md"
    (no extension, unreadable). Fall back to "document.<ext>" in that case.
    """
    ext = DocumentProcessor.extension_of(filename)
    stem = secure_filename(Path(filename).stem) or "document"
    return f"{stem}.{ext}"


def create_job(file, engine, voice, speed):
    """Save an upload into its own job folder and record the job (not yet queued)"""
    job_id = str(uuid.uuid4())
    source_file = stored_filename(file.filename)
    job_dir = job_queue.job_dir(job_id)
    job_dir.mkdir(parents=True)
    file.save(job_dir / source_file)
    
    job_data = {
        "job_id": job_id,
        "filename": file.filename,   # original name, for display
        "source_file": source_file,  # inside the job folder
        "engine": engine,
        "voice": voice,
        "speed": speed,
        "status": "queued",
        "created_at": datetime.now().isoformat(),
        "started_at": None,
        "completed_at": None,
        "output_file": None,
        "error": None
    }
    job_queue.save_job(job_data)
    return job_data


def allowed_file(filename):
    """Check if file is allowed"""
    return DocumentProcessor.is_supported(filename)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
