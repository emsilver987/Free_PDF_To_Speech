"""Text extraction for all supported document types

Dispatches on file extension:
- PDF / EPUB / MOBI / FB2 / XPS  -> PyMuPDF (with OCR fallback for image-only pages)
- Images                          -> Tesseract OCR
- TXT                             -> read directly
- HTML / Markdown                 -> visible prose only (scripts, nav, code blocks dropped)
- DOCX / ODT / RTF                -> python-docx / odfpy / striprtf
"""

import logging
import re
import shutil
from pathlib import Path

from .pdf_processor import PDFProcessor
from .text_cleanup import PAGE_BREAK

logger = logging.getLogger(__name__)

FITZ_EXTENSIONS = {"pdf", "epub", "mobi", "fb2", "xps"}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif", "webp"}
TEXT_EXTENSIONS = {"txt"}
HTML_EXTENSIONS = {"html", "htm"}
MARKDOWN_EXTENSIONS = {"md", "markdown"}
OFFICE_EXTENSIONS = {"docx", "odt", "rtf"}

SUPPORTED_EXTENSIONS = (
    FITZ_EXTENSIONS | IMAGE_EXTENSIONS | TEXT_EXTENSIONS
    | HTML_EXTENSIONS | MARKDOWN_EXTENSIONS | OFFICE_EXTENSIONS
)

# Elements that never contain prose worth reading aloud
# (<form> is NOT dropped: many pages, e.g. ASP.NET WebForms, wrap their whole body in one)
_HTML_DROP_ALWAYS = ["script", "style", "noscript", "template", "svg", "canvas",
                     "iframe", "object", "embed", "button", "select", "pre", "nav", "aside"]
# Site chrome — dropped unless it sits inside the article itself (e.g. an article's title header)
_HTML_DROP_OUTSIDE_ARTICLE = ["header", "footer"]
_HTML_BLOCK_TAGS = ["p", "div", "section", "article", "main", "header", "footer", "li",
                    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr", "table",
                    "ul", "ol", "dl", "dt", "dd", "figcaption", "hr"]


class UnsupportedFormatError(ValueError):
    pass


class DocumentProcessor:
    """Extract speakable text from any supported document type"""

    def __init__(self, ocr_scale=1.7):
        self.pdf_processor = PDFProcessor(ocr_scale=ocr_scale)

    @staticmethod
    def extension_of(path):
        return Path(path).suffix.lstrip(".").lower()

    @classmethod
    def is_supported(cls, filename):
        return cls.extension_of(filename) in SUPPORTED_EXTENSIONS

    def extract_text(self, file_path):
        """Return the readable text of a document, raising if none is found.

        PDF/ebook pages (and any form feeds in a text file) stay separated by PAGE_BREAK.
        """
        ext = self.extension_of(file_path)

        if ext in FITZ_EXTENSIONS:
            text = self.pdf_processor.extract_text(file_path)
        elif ext in IMAGE_EXTENSIONS:
            text = self._extract_image(file_path)
        elif ext in TEXT_EXTENSIONS:
            text = self._read_text_file(file_path)
        elif ext in HTML_EXTENSIONS:
            text = html_to_text(self._read_text_file(file_path))
        elif ext in MARKDOWN_EXTENSIONS:
            text = self._extract_markdown(file_path)
        elif ext == "docx":
            text = self._extract_docx(file_path)
        elif ext == "odt":
            text = self._extract_odt(file_path)
        elif ext == "rtf":
            text = self._extract_rtf(file_path)
        else:
            raise UnsupportedFormatError(f"Unsupported file type: .{ext}")

        text = _tidy_whitespace(text)
        if not text.replace(PAGE_BREAK, "").strip():
            raise ValueError("No readable text found in document")
        return text

    # --- individual formats -------------------------------------------------

    def _extract_image(self, file_path):
        if shutil.which("tesseract") is None:
            raise RuntimeError("Image files require Tesseract OCR, which is not installed")

        from PIL import Image, ImageSequence
        import pytesseract

        pages = []
        with Image.open(file_path) as img:
            # Multi-page TIFFs (and animated GIFs) have several frames
            for frame in ImageSequence.Iterator(img):
                pages.append(pytesseract.image_to_string(frame.convert("RGB"), lang="eng"))
        return "\n\n".join(pages)

    @staticmethod
    def _read_text_file(file_path):
        raw = Path(file_path).read_bytes()
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode("latin-1")  # never fails

    def _extract_markdown(self, file_path):
        import markdown

        html = markdown.markdown(
            self._read_text_file(file_path),
            extensions=["fenced_code", "tables"],
        )
        return html_to_text(html)

    @staticmethod
    def _extract_docx(file_path):
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = docx.Document(file_path)
        parts = []
        # Walk the body in order so tables are read where they appear
        for child in document.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                parts.append(Paragraph(child, document).text)
            elif tag == "tbl":
                # Merged cells come back once per grid column (and row) they span;
                # read each underlying cell only once. The set holds the XML elements
                # themselves (not id()s, which Python can reuse once a proxy is freed).
                seen = set()
                for row in Table(child, document).rows:
                    cells = []
                    for cell in row.cells:
                        if cell._tc in seen:
                            continue
                        seen.add(cell._tc)
                        if cell.text.strip():
                            cells.append(cell.text.strip())
                    if cells:
                        parts.append(", ".join(cells))
        return "\n".join(parts)

    @staticmethod
    def _extract_odt(file_path):
        from odf.opendocument import load
        from odf import teletype
        from odf.namespaces import TEXTNS

        block_tags = {(TEXTNS, "h"), (TEXTNS, "p")}  # headings and paragraphs
        parts = []

        def walk(node):
            for child in node.childNodes:
                if getattr(child, "qname", None) in block_tags:
                    parts.append(teletype.extractText(child))
                elif child.nodeType == child.ELEMENT_NODE:
                    walk(child)

        walk(load(file_path).text)
        return "\n".join(parts)

    def _extract_rtf(self, file_path):
        from striprtf.striprtf import rtf_to_text

        return rtf_to_text(self._read_text_file(file_path), errors="ignore")


def html_to_text(html):
    """Visible prose from an HTML string, minus scripts, site chrome and code blocks"""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(_HTML_DROP_ALWAYS):
        tag.decompose()
    for tag in soup.find_all(_HTML_DROP_OUTSIDE_ARTICLE):
        if not tag.find_parent(["article", "main"]):
            tag.decompose()
    for tag in soup.find_all(attrs={"hidden": True}):
        tag.decompose()

    # Break lines only at block boundaries so inline tags (<a>, <b>, <code>)
    # don't split sentences into fragments
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for tag in soup.find_all(_HTML_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.append("\n")
    # Table cells are inline; separate them so "Name" + "Age" isn't read as "NameAge".
    # First drop whitespace-only text between cells (Markdown emits newlines there).
    from bs4 import NavigableString
    for row in soup.find_all("tr"):
        for child in list(row.children):
            if isinstance(child, NavigableString) and not child.strip():
                child.extract()
    for cell in soup.find_all(["td", "th"]):
        if cell.find_previous_sibling(["td", "th"]):
            cell.insert_before(", ")

    root = soup.body or soup
    return root.get_text()


def _tidy_whitespace(text):
    """Normalise spaces and blank lines page by page, keeping the PAGE_BREAK markers

    (str.splitlines() would treat a form feed as a line break and lose them).
    """
    return PAGE_BREAK.join(_tidy_page(page) for page in text.split(PAGE_BREAK)).strip(PAGE_BREAK + " \n")


def _tidy_page(page):
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in page.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
