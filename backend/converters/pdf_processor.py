"""PDF (and other PyMuPDF formats) text extraction with OCR fallback"""

import logging

import fitz  # PyMuPDF
import pytesseract
from PIL import Image

from .text_cleanup import PAGE_BREAK

logger = logging.getLogger(__name__)


class PDFProcessor:
    """Extract text from PDFs with automatic OCR fallback"""

    def __init__(self, ocr_scale=1.7):
        self.ocr_scale = ocr_scale

    def extract_text(self, pdf_path):
        """All text of the document, pages separated by PAGE_BREAK; pages with no text layer are read with OCR"""
        doc = fitz.open(pdf_path)
        all_text = []

        try:
            for page_num, page in enumerate(doc, 1):
                text = page.get_text("text")

                if not text.strip():
                    logger.info("Page %d: using OCR (no text found)", page_num)
                    text = self._ocr_page(page)

                all_text.append(text)
        finally:
            doc.close()

        # Page breaks are kept (as form feeds) so cleanup can find running headers and footers
        return PAGE_BREAK.join(all_text)

    def _ocr_page(self, page):
        """OCR a single page"""
        try:
            pix = page.get_pixmap(matrix=fitz.Matrix(self.ocr_scale, self.ocr_scale), alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            return pytesseract.image_to_string(img, lang="eng", config="--psm 6")
        except Exception as e:
            logger.error("OCR failed: %s", e)
            return ""
