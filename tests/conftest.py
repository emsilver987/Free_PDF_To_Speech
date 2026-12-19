"""Shared fixtures: sample documents of every supported type, built on the fly"""

import io
import wave
import zipfile

import pytest

import time

from backend.app import create_app
from backend.config import Settings


@pytest.fixture(autouse=True)
def no_real_speech_services(monkeypatch):
    """Safety net: a test that forgets to stub speech synthesis fails instead of calling Google"""
    from backend.converters import tts_engine

    def refuse(*args, **kwargs):
        raise AssertionError("test tried to use the real Google TTS service")

    monkeypatch.setattr(tts_engine, "gTTS", refuse)


@pytest.fixture
def make_app():
    """create_app() for tests. At teardown it waits for the app's job queue to go idle, so a
    worker thread can never outlive the test (and its monkeypatches) and touch real services."""
    apps = []

    def _make(settings):
        app = create_app(settings)
        apps.append(app)
        return app

    yield _make

    for app in apps:
        jobs = app.extensions["job_queue"]
        deadline = time.time() + 10
        while time.time() < deadline and jobs.queue.unfinished_tasks:
            time.sleep(0.02)


# Values the tests assert on. Pinned here so editing your own .env (a different port or
# speed limit) can't break the suite; everything else comes from the real .env.
TEST_SETTINGS = {
    "HOST": "0.0.0.0", "BACKEND_PORT": "5000", "FRONTEND_PORT": "8080",
    "MAX_UPLOAD_MB": "100", "DEFAULT_ENGINE": "gtts",
    "SPEED_MIN": "0.5", "SPEED_MAX": "2.0", "DEFAULT_SPEED": "1.0",
    "TTS_CHUNK_CHARS": "1000", "TTS_MAX_RETRIES": "5",
    "TARGET_LOUDNESS_DBFS": "-20", "SYSTEM_TTS_RATE": "150", "SYSTEM_TTS_VOLUME": "0.9",
    "LOG_LEVEL": "INFO", "LOG_FILE": "",                       # console only
    "TTS_BACKOFF_BASE_SECONDS": "0", "TTS_BACKOFF_MAX_SECONDS": "0",   # no waiting in tests
}


@pytest.fixture
def make_settings(tmp_path):
    """Settings for tests: jobs in tmp_path plus TEST_SETTINGS, then any overrides.

    Built from a dict, so the real environment variables never leak in.
    """

    def _make(**overrides):
        return Settings.from_env({"JOBS_DIR": str(tmp_path / "jobs"), **TEST_SETTINGS, **overrides})

    return _make


@pytest.fixture
def settings(make_settings):
    return make_settings()


@pytest.fixture
def make_pdf(tmp_path):
    def _make(text="PDF text here.", name="sample.pdf", blank=False):
        import fitz

        doc = fitz.open()
        page = doc.new_page()
        if not blank:
            page.insert_text((72, 72), text)
        path = tmp_path / name
        doc.set_metadata({"title": "Sample Title", "author": "Sample Author"})
        doc.save(path)
        doc.close()
        return path

    return _make


def epub_bytes(body="<p>Hello from an EPUB chapter.</p>"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        z.writestr(
            "content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
            'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier>'
            "<dc:language>en</dc:language></metadata><manifest>"
            '<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr(
            "c1.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>c</title></head><body>{body}</body></html>",
        )
    return buf.getvalue()


@pytest.fixture
def make_epub(tmp_path):
    def _make(name="book.epub"):
        path = tmp_path / name
        path.write_bytes(epub_bytes())
        return path

    return _make


@pytest.fixture
def make_docx(tmp_path):
    def _make(name="sample.docx"):
        import docx

        doc = docx.Document()
        doc.add_heading("Doc Title")
        doc.add_paragraph("Before table.")
        table = doc.add_table(rows=3, cols=2)
        table.cell(0, 0).text = "A"
        table.cell(0, 1).text = "B"
        table.cell(1, 0).text = "C"
        table.cell(1, 1).text = "D"
        # row 2 left empty on purpose: empty rows must be skipped
        doc.add_paragraph("After table.")
        path = tmp_path / name
        doc.save(path)
        return path

    return _make


@pytest.fixture
def make_odt(tmp_path):
    def _make(name="sample.odt"):
        from odf.opendocument import OpenDocumentText
        from odf.text import H, List, ListItem, P

        doc = OpenDocumentText()
        doc.text.addElement(H(outlinelevel=1, text="ODT Title"))
        doc.text.addElement(P(text="ODT body."))
        lst = List()
        item = ListItem()
        item.addElement(P(text="ODT list item"))
        lst.addElement(item)
        doc.text.addElement(lst)
        path = tmp_path / name
        doc.save(str(path))
        return path

    return _make


@pytest.fixture
def make_wav(tmp_path):
    """A short 440Hz-ish square-wave WAV (pydub reads/writes WAV without ffmpeg)"""

    def _make(name="tone.wav", seconds=1.0, rate=8000):
        path = tmp_path / name
        frames = bytearray()
        for i in range(int(seconds * rate)):
            sample = 8000 if (i // 9) % 2 else -8000
            frames += int(sample).to_bytes(2, "little", signed=True)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(bytes(frames))
        return path

    return _make
