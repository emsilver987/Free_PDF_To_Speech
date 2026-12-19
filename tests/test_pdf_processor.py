import pytesseract
import pytest

from backend.converters.pdf_processor import PDFProcessor
from backend.converters.text_cleanup import PAGE_BREAK


@pytest.fixture
def processor():
    return PDFProcessor()


def test_extract_text(processor, make_pdf):
    assert processor.extract_text(make_pdf("Hello world")).strip() == "Hello world"


def test_blank_page_falls_back_to_ocr(processor, make_pdf, monkeypatch):
    monkeypatch.setattr(pytesseract, "image_to_string", lambda img, lang, config: "OCR text")
    assert processor.extract_text(make_pdf(blank=True)).strip() == "OCR text"


def test_ocr_failure_returns_empty_string(processor, make_pdf, monkeypatch):
    def boom(*args, **kwargs):
        raise pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(pytesseract, "image_to_string", boom)
    assert processor.extract_text(make_pdf(blank=True)).strip() == ""


def test_pages_are_separated_by_a_page_break(processor, tmp_path):
    import fitz

    doc = fitz.open()
    for text in ("First page", "Second page"):
        doc.new_page().insert_text((72, 72), text)
    path = tmp_path / "two.pdf"
    doc.save(path)
    doc.close()
    assert processor.extract_text(path).split(PAGE_BREAK) == ["First page\n", "Second page\n"]
