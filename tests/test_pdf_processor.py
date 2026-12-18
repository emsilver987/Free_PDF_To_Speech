import pytesseract
import pytest

from converters.pdf_processor import PDFProcessor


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


def test_extract_by_pages(processor, make_pdf, monkeypatch):
    monkeypatch.setattr(pytesseract, "image_to_string", lambda img, lang, config: "OCR text")
    pages = processor.extract_by_pages(make_pdf("Page one"))
    assert pages == [{"page": 1, "text": pages[0]["text"]}]
    assert pages[0]["text"].strip() == "Page one"

    blank_pages = processor.extract_by_pages(make_pdf(blank=True, name="blank.pdf"))
    assert blank_pages[0]["text"] == "OCR text"


def test_get_metadata(processor, make_pdf):
    meta = processor.get_metadata(make_pdf())
    assert meta == {"title": "Sample Title", "author": "Sample Author", "subject": "", "pages": 1}
