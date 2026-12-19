from pathlib import Path

import pytest
from PIL import Image

from backend.converters import document_processor as dp_module
from backend.converters.document_processor import (
    SUPPORTED_EXTENSIONS,
    DocumentProcessor,
    UnsupportedFormatError,
    html_to_text,
)


@pytest.fixture
def dp():
    return DocumentProcessor()


# --- support checks ---------------------------------------------------------

@pytest.mark.parametrize("name", ["a.pdf", "A.PDF", "b.Md", "c.jpeg", "d.docx", "e.epub", "f.htm"])
def test_is_supported_true(name):
    assert DocumentProcessor.is_supported(name)


@pytest.mark.parametrize("name", ["a.exe", "noext", "archive.zip", ".pdf.bak", ""])
def test_is_supported_false(name):
    assert not DocumentProcessor.is_supported(name)


def test_supported_extensions_include_requested_formats():
    assert {"pdf", "html", "jpg", "jpeg", "png", "txt", "md", "docx", "epub"} <= SUPPORTED_EXTENSIONS


def test_unsupported_extension_raises(dp, tmp_path):
    path = tmp_path / "file.xyz"
    path.write_text("hello")
    with pytest.raises(UnsupportedFormatError):
        dp.extract_text(path)


def test_empty_document_raises(dp, tmp_path):
    path = tmp_path / "blank.txt"
    path.write_text("   \n\n\t ")
    with pytest.raises(ValueError, match="No readable text"):
        dp.extract_text(path)


# --- plain text -------------------------------------------------------------

def test_txt_utf8_and_whitespace_tidy(dp, tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("First   line here.\n\n\n\n\nSecond para.  ", encoding="utf-8")
    assert dp.extract_text(path) == "First line here.\n\nSecond para."


def test_txt_utf8_bom_is_stripped(dp, tmp_path):
    path = tmp_path / "bom.txt"
    path.write_bytes("﻿Hello".encode("utf-8"))
    assert dp.extract_text(path) == "Hello"


def test_txt_cp1252_fallback(dp, tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes("Café “quoted”".encode("cp1252"))
    assert dp.extract_text(path) == "Café “quoted”"


def test_txt_latin1_last_resort(dp, tmp_path):
    # 0x81 is undefined in cp1252 and invalid UTF-8, so only latin-1 decodes it
    path = tmp_path / "a.txt"
    path.write_bytes(b"abc\x81def")
    assert dp.extract_text(path) == "abc\x81def"


# --- HTML / Markdown --------------------------------------------------------

def test_html_drops_scripts_chrome_and_code_blocks(dp, tmp_path):
    path = tmp_path / "page.html"
    path.write_text(
        """<html><head><title>T</title><style>p{}</style><script>alert(1)</script></head>
        <body><nav>Home | About</nav><header>Site banner</header>
        <article><header><h1>Article Title</h1></header>
        <p>Use the <code>foo</code> function, <a href="#">see docs</a>.<br>New line.</p>
        <pre>print("skip me")</pre><footer>by author</footer></article>
        <div hidden>secret</div><aside>Ad</aside><footer>Copyright</footer></body></html>"""
    )
    text = dp.extract_text(path)
    assert "Article Title" in text
    assert "Use the foo function, see docs." in text  # inline tags don't split sentences
    assert "New line." in text
    assert "by author" in text  # footer inside the article is kept
    for unwanted in ["alert", "Home", "Site banner", "skip me", "secret", "Ad", "Copyright", "p{}"]:
        assert unwanted not in text


def test_html_fragment_without_body():
    assert html_to_text("<p>Just a <b>fragment</b></p>").strip() == "Just a fragment"


def test_htm_extension(dp, tmp_path):
    path = tmp_path / "page.htm"
    path.write_text("<p>HTM works</p>")
    assert dp.extract_text(path) == "HTM works"


def test_markdown_skips_fenced_code(dp, tmp_path):
    path = tmp_path / "notes.md"
    path.write_text(
        "# Heading\n\nSome **bold** text with `inline`.\n\n"
        "```python\nskip_this()\n```\n\n- item one\n- item two\n\n"
        "| Col | Val |\n|-----|-----|\n| x | y |\n"
    )
    text = dp.extract_text(path)
    assert text.startswith("Heading\n\nSome bold text with inline.")
    assert "item one" in text and "item two" in text
    assert "x" in text and "y" in text  # tables extension renders tables
    assert "skip_this" not in text
    assert "#" not in text and "**" not in text


def test_markdown_long_extension(dp, tmp_path):
    path = tmp_path / "notes.markdown"
    path.write_text("Plain *markdown*")
    assert dp.extract_text(path) == "Plain markdown"


# --- office formats ---------------------------------------------------------

def test_docx_reads_tables_in_order(dp, make_docx):
    assert dp.extract_text(make_docx()) == "Doc Title\nBefore table.\nA, B\nC, D\nAfter table."


def test_odt_headings_paragraphs_and_lists(dp, make_odt):
    assert dp.extract_text(make_odt()) == "ODT Title\nODT body.\nODT list item"


def test_rtf(dp, tmp_path):
    path = tmp_path / "a.rtf"
    path.write_text(r"{\rtf1\ansi{\fonttbl\f0 Arial;}\f0 Hello \b RTF\b0  world.\par Second line.}")
    assert dp.extract_text(path) == "Hello RTF world.\nSecond line."


# --- PyMuPDF formats --------------------------------------------------------

def test_pdf(dp, make_pdf):
    assert dp.extract_text(make_pdf("Hello PDF")) == "Hello PDF"


def test_epub(dp, make_epub):
    assert dp.extract_text(make_epub()) == "Hello from an EPUB chapter."


# --- images -----------------------------------------------------------------

def test_image_without_tesseract_gives_clear_error(dp, tmp_path, monkeypatch):
    path = tmp_path / "scan.png"
    Image.new("RGB", (10, 10), "white").save(path)
    monkeypatch.setattr(dp_module.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Tesseract"):
        dp.extract_text(path)


def test_image_ocr_reads_every_frame(dp, tmp_path, monkeypatch):
    import pytesseract

    path = tmp_path / "multi.tiff"
    frames = [Image.new("RGB", (10, 10), c) for c in ("white", "black", "red")]
    frames[0].save(path, save_all=True, append_images=frames[1:])

    calls = []

    def fake_ocr(image, lang):
        calls.append((image.mode, lang))
        return f"page {len(calls)}"

    monkeypatch.setattr(dp_module.shutil, "which", lambda name: "/usr/bin/tesseract")
    monkeypatch.setattr(pytesseract, "image_to_string", fake_ocr)

    assert dp.extract_text(path) == "page 1\n\npage 2\n\npage 3"
    assert calls == [("RGB", "eng")] * 3


@pytest.mark.parametrize("ext", ["jpg", "jpeg", "png", "bmp", "gif", "webp"])
def test_common_image_formats_route_to_ocr(dp, tmp_path, monkeypatch, ext):
    import pytesseract

    path = tmp_path / f"img.{ext}"
    Image.new("RGB", (10, 10), "white").save(path)
    monkeypatch.setattr(dp_module.shutil, "which", lambda name: "/usr/bin/tesseract")
    monkeypatch.setattr(pytesseract, "image_to_string", lambda image, lang: "Scanned words")
    assert dp.extract_text(Path(path)) == "Scanned words"


# --- code review regressions ----------------------------------------------------

def test_html_table_cells_are_separated():
    html = "<table><tr><th>Name</th><th>Age</th></tr><tr><td>Ann</td><td>34</td></tr></table>"
    lines = [l for l in html_to_text(html).splitlines() if l.strip()]
    assert lines == ["Name, Age", "Ann, 34"]


def test_markdown_table_cells_are_separated(dp, tmp_path):
    path = tmp_path / "t.md"
    path.write_text("| Name | Age |\n|------|-----|\n| Ann | 34 |\n")
    text = dp.extract_text(path)
    assert "Name, Age" in text and "Ann, 34" in text
    assert "NameAge" not in text


def test_page_wrapped_in_a_form_keeps_its_content():
    # ASP.NET WebForms and many CMS pages wrap the whole body in a <form>
    html = """<body><form id="form1" method="post"><h1>Title</h1><p>Body text.</p>
              <select><option>Choose</option></select><button>Submit</button></form></body>"""
    text = html_to_text(html)
    assert "Title" in text and "Body text." in text
    assert "Choose" not in text and "Submit" not in text


def test_docx_merged_cells_are_read_once(dp, tmp_path):
    import docx

    doc = docx.Document()
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "Quarterly results"   # across 3 columns
    table.cell(1, 0).merge(table.cell(2, 0)).text = "Q1"                  # down 2 rows
    table.cell(1, 1).text, table.cell(1, 2).text = "10", "20"
    table.cell(2, 1).text, table.cell(2, 2).text = "30", "40"
    path = tmp_path / "merged.docx"
    doc.save(path)
    assert dp.extract_text(path) == "Quarterly results\nQ1, 10, 20\n30, 40"


def test_page_breaks_survive_the_whitespace_tidy(dp, tmp_path):
    path = tmp_path / "pages.txt"
    path.write_text("Page  one.\n\n\n\n  \fPage two.  \f\fPage four.", encoding="utf-8")
    assert dp.extract_text(path).split("\f") == ["Page one.", "Page two.", "", "Page four."]


def test_a_document_of_only_page_breaks_has_no_readable_text(dp, tmp_path):
    path = tmp_path / "blank.txt"
    path.write_text("\f \f\n\f", encoding="utf-8")
    with pytest.raises(ValueError, match="No readable text"):
        dp.extract_text(path)


def test_a_multipage_pdf_is_cleaned_end_to_end(dp, tmp_path):
    import fitz

    from backend.converters.text_cleanup import clean_text

    doc = fitz.open()
    for i in range(1, 5):
        page = doc.new_page()
        page.insert_text((72, 40), "THE REPORT")
        page.insert_text((72, 100), f"Body paragraph number {i}, e.g. an example [{i}].")
        page.insert_text((72, 800), f"Page {i}")
    path = tmp_path / "report.pdf"
    doc.save(path)
    doc.close()

    cleaned = clean_text(dp.extract_text(path))
    assert "THE REPORT" not in cleaned and "Page " not in cleaned and "[" not in cleaned
    assert "Body paragraph number 3, for example an example." in cleaned
