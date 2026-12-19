"""Document-to-Speech REST API (Flask app factory)"""

import logging
import math
import shutil
from datetime import datetime
from pathlib import Path

from flask import Blueprint, Flask, Response, current_app, jsonify, request, send_file
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from .config import Settings
from .converters.document_processor import SUPPORTED_EXTENSIONS, DocumentProcessor
from .converters.pipeline import make_sample
from .converters.tts_engine import TTSEngine, TTSError
from .logging_config import configure_logging
from .tasks.job_queue import InvalidJobState, JobQueue

logger = logging.getLogger(__name__)

api = Blueprint("api", __name__, url_prefix="/api")

UNSUPPORTED_TYPE_MESSAGE = (
    "Unsupported file type. Supported: " + ", ".join(sorted(SUPPORTED_EXTENSIONS))
)


class ValidationError(ValueError):
    """A request parameter is missing or out of range (reported to the client as HTTP 400)"""


def create_app(settings=None):
    """Build the Flask app. Nothing is started at import time: the job queue (and its
    worker thread, which resumes unfinished jobs) is created here, once per app."""
    settings = settings or Settings.from_env()
    configure_logging(settings)

    app = Flask(__name__)
    CORS(app)  # the web UI is served from another port
    app.config["MAX_CONTENT_LENGTH"] = settings.max_upload_bytes
    app.extensions["settings"] = settings
    app.extensions["tts"] = TTSEngine(settings)
    app.extensions["job_queue"] = JobQueue(settings.jobs_dir, settings)
    app.extensions["samples"] = {}   # (engine, voice, speed) -> (audio bytes, suffix), newest last

    app.register_blueprint(api)
    app.add_url_rule("/", "index", index)
    app.register_error_handler(413, file_too_large)
    app.register_error_handler(HTTPException, http_error)
    app.register_error_handler(Exception, unexpected_error)

    logger.info("Document-to-Speech API ready (jobs in %s)", settings.jobs_dir)
    return app


def _settings():
    return current_app.extensions["settings"]


def _tts():
    return current_app.extensions["tts"]


def _jobs():
    return current_app.extensions["job_queue"]


# --- error handling -------------------------------------------------------------------

def file_too_large(error):
    return jsonify({"error": f"The upload is too large - the limit is {_settings().max_upload_mb} MB "
                             "per request."}), 413


def http_error(error):
    return jsonify({"error": error.description}), error.code


def unexpected_error(error):
    logger.exception("Unhandled error on %s %s", request.method, request.path)
    return jsonify({"error": "Internal server error - see the server log for details."}), 500


@api.errorhandler(ValidationError)
def validation_error(error):
    return jsonify({"error": str(error)}), 400


@api.errorhandler(InvalidJobState)
def invalid_job_state(error):
    return jsonify({"error": str(error)}), 409


@api.errorhandler(TTSError)
def speech_failed(error):
    return jsonify({"error": str(error)}), 502


# --- info endpoints -------------------------------------------------------------------

def index():
    """The API root: report health and point people to the web UI.

    Flask prints this server's address on startup, so it's the link people click.
    """
    host = request.host.rsplit(":", 1)[0]
    payload = health_payload()
    payload.update({
        "service": "Document-to-Speech backend API",
        "message": "This is the backend API, not the web UI. Open the UI at the address below.",
        "web_ui": f"http://{host}:{_settings().frontend_port}",
        "endpoints": {
            "health": "GET /api/health",
            "options": "GET /api/options",
            "voices": "GET /api/voices?engine=gtts|system",
            "convert": "POST /api/convert",
            "jobs": "GET /api/jobs",
            "job_status": "GET /api/jobs/<job_id>",
            "cancel": "POST /api/jobs/<job_id>/cancel",
            "retry": "POST /api/jobs/<job_id>/retry",
            "delete": "DELETE /api/jobs/<job_id>",
            "sample": "GET /api/sample?engine=&voice=&speed=",
            "download": "GET /api/download/<job_id>",
        },
    })
    return jsonify(payload)


def health_payload():
    ffmpeg_available = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    tesseract_available = shutil.which("tesseract") is not None

    warnings = []
    if not ffmpeg_available:
        warnings.append("ffmpeg not installed - speed and volume adjustment disabled")
    if not tesseract_available:
        warnings.append("tesseract not installed - image files and OCR for scanned PDFs disabled")

    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "features": {"ffmpeg": ffmpeg_available, "tesseract": tesseract_available},
        "warnings": warnings or None,
        "supported_formats": sorted(SUPPORTED_EXTENSIONS),
    }


@api.route("/health", methods=["GET"])
def health():
    return jsonify(health_payload())


@api.route("/options", methods=["GET"])
def options():
    """Everything the web UI needs to build its form and validate input before uploading"""
    settings = _settings()
    return jsonify({
        "engines": _tts().engines(),
        "default_engine": settings.default_engine,
        "speed": {
            "min": settings.speed_min,
            "max": settings.speed_max,
            "step": 0.1,
            "default": settings.default_speed,
        },
        "max_upload_mb": settings.max_upload_mb,
        "supported_formats": sorted(SUPPORTED_EXTENSIONS),
    })


@api.route("/voices", methods=["GET"])
def list_voices():
    """Voices available for a TTS engine"""
    engine = request.args.get("engine", _settings().default_engine)
    try:
        voices = _tts().get_voices(engine)
    except ValueError as e:
        raise ValidationError(str(e)) from None
    return jsonify({"engine": engine, "voices": voices})


# --- converting -----------------------------------------------------------------------

def parse_engine(form):
    engine = form.get("engine", "").strip() or _settings().default_engine
    if engine not in {e["id"] for e in _tts().engines()}:
        raise ValidationError(f"Unknown engine {engine!r}. Choose one of: "
                              + ", ".join(e["id"] for e in _tts().engines()))
    return engine


def parse_voice(form, engine):
    voice = form.get("voice", "").strip() or None
    try:
        _tts().validate_voice(engine, voice)
    except ValueError as e:
        raise ValidationError(str(e)) from None
    return voice


def parse_speed(form):
    settings = _settings()
    raw = form.get("speed", "").strip()
    if not raw:
        return settings.default_speed
    message = f"Speed must be a number between {settings.speed_min} and {settings.speed_max}"
    try:
        speed = float(raw)
    except ValueError:
        raise ValidationError(f"{message}, got {raw!r}") from None
    if not math.isfinite(speed) or not settings.speed_min <= speed <= settings.speed_max:
        raise ValidationError(f"{message}, got {raw}")
    return speed


def stored_filename(filename):
    """Safe on-disk name that always keeps the extension.

    secure_filename() drops non-ASCII characters, so "日本.md" would become "md"
    (no extension, unreadable). Fall back to "document.<ext>" in that case.
    """
    ext = DocumentProcessor.extension_of(filename)
    stem = secure_filename(Path(filename).stem) or "document"
    return f"{stem}.{ext}"


def _size_of(upload):
    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    return size


@api.route("/convert", methods=["POST"])
def convert():
    """Queue one or more documents for conversion to audio.

    Form data:
    - files:  one or more documents (field repeated) - required
    - engine: TTS engine id, see /api/options (default: DEFAULT_ENGINE)
    - voice:  voice id for that engine, see /api/voices (default: the engine's default)
    - speed:  playback speed within the limits from /api/options

    Nothing is queued unless every file and parameter is valid. Files that are already
    queued, running or converted with the same settings are not processed again; each
    file's `duplicate` flag and `status` say which case it was.
    """
    uploads = [f for f in request.files.getlist("files") if f.filename]
    if not uploads:
        raise ValidationError("No files provided")

    for upload in uploads:
        if not DocumentProcessor.is_supported(upload.filename):
            raise ValidationError(f"{upload.filename}: {UNSUPPORTED_TYPE_MESSAGE}")
        if _size_of(upload) == 0:
            raise ValidationError(f"{upload.filename} is empty")

    engine = parse_engine(request.form)
    voice = parse_voice(request.form, engine)
    speed = parse_speed(request.form)

    results = [
        _jobs().submit(upload.stream, upload.filename, stored_filename(upload.filename),
                       engine, voice, speed)
        for upload in uploads
    ]
    queued = sum(not r["duplicate"] for r in results)
    skipped = len(results) - queued
    message = f"{queued} file(s) queued for conversion."
    if skipped:
        message += f" {skipped} file(s) skipped because they are already queued or converted."
    return jsonify({"jobs": results, "queued": queued, "message": message}), (202 if queued else 200)


@api.route("/jobs", methods=["GET"])
def list_jobs():
    """All jobs on disk, newest first - including ones from previous sessions"""
    return jsonify({"jobs": _jobs().list_jobs()})


@api.route("/jobs/<job_id>", methods=["GET"])
def get_job_status(job_id):
    try:
        return jsonify(_jobs().get_job_status(job_id))
    except KeyError:
        return jsonify({"error": "Job not found"}), 404


def _job_action(action, job_id):
    """Run a JobQueue action (cancel/retry), turning an unknown job into 404"""
    try:
        return action(job_id)
    except KeyError:
        return None


@api.route("/jobs/<job_id>/cancel", methods=["POST"])
def cancel_job(job_id):
    """Stop a queued job at once, or ask a running one to stop before its next chunk"""
    job = _job_action(_jobs().cancel_job, job_id)
    return (jsonify(job), 200) if job else (jsonify({"error": "Job not found"}), 404)


@api.route("/jobs/<job_id>/retry", methods=["POST"])
def retry_job(job_id):
    """Run a failed or cancelled job again, in place"""
    job = _job_action(_jobs().retry_job, job_id)
    return (jsonify(job), 202) if job else (jsonify({"error": "Job not found"}), 404)


@api.route("/jobs/<job_id>", methods=["DELETE"])
def delete_job(job_id):
    """Delete a finished job with its document and audio (cancel running jobs first)"""
    try:
        _jobs().delete_job(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    return jsonify({"deleted": job_id})


MAX_CACHED_SAMPLES = 32


@api.route("/sample", methods=["GET"])
def sample():
    """A few seconds of speech to preview an engine, voice and speed (same validation as /convert)"""
    engine = parse_engine(request.args)
    voice = parse_voice(request.args, engine)
    speed = parse_speed(request.args)

    cache = current_app.extensions["samples"]
    key = (engine, voice or "default", round(speed, 2))
    if key not in cache:
        cache[key] = make_sample(_settings(), engine, voice, speed)
        while len(cache) > MAX_CACHED_SAMPLES:
            cache.pop(next(iter(cache)))        # drop the oldest
    audio, suffix = cache[key]
    return Response(audio, mimetype="audio/mpeg" if suffix == ".mp3" else "audio/wav")


@api.route("/download/<job_id>", methods=["GET"])
def download_file(job_id):
    """Download the converted audio of a completed job"""
    try:
        job = _jobs().get_job(job_id)
        if job["status"] != "completed":
            return jsonify({"error": "Conversion not completed"}), 400

        output_path = _jobs().output_path(job_id)
        if output_path is None or not output_path.exists():
            return jsonify({"error": "File not found"}), 404
        return send_file(output_path, as_attachment=True, download_name=output_path.name)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
