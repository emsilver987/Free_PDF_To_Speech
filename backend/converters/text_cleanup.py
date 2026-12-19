"""Tidy extracted text before it is read aloud.

Extraction of PDFs and ebooks marks page boundaries with a form feed (PAGE_BREAK), which
lets this pass spot running headers and footers. It then removes what a listener should
not hear: page numbers, repeated headers/footers, citation brackets, footnote markers and
hyphenation breaks, and (for English) expands abbreviations the TTS engines read badly.

When unsure, text is left alone: every rule is deliberately narrow.
"""

import logging
import math
import re

logger = logging.getLogger(__name__)

PAGE_BREAK = "\f"

EDGE_LINES = 2             # how many lines at the top/bottom of a page can be a header/footer
NUMBER_EDGE_LINES = 1      # a bare page number is only trusted as the very first/last line
MAX_HEADER_CHARS = 80
MIN_PAGES_FOR_HEADERS = 3
MIN_HEADER_PAGE_SHARE = 0.4

# Page-number lines that are unambiguous wherever they appear
_EXPLICIT_PAGE_NUMBER = re.compile(
    r"^(?:[-–—]\s*\d{1,4}\s*[-–—]"                      # - 12 -
    r"|(?:page|p\.)\s*\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?"  # Page 12, Page 12 of 340
    r"|\d{1,4}\s*(?:of|/)\s*\d{1,4})$",                  # 12 of 340, 12/340
    re.IGNORECASE)
# Only trusted at the top or bottom of a page, where page numbers actually sit
_EDGE_PAGE_NUMBER = re.compile(r"^\d{1,4}$")
_ROMAN_NUMERAL = re.compile(
    r"^(?=[ivxlcdm]{1,7}$)m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})$", re.IGNORECASE)

_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-[ \t]*\n[ \t]*(?=[a-z])")
_CITATION = re.compile(r"[ \t]*\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]")
# Footnote markers follow a word of 3+ letters or punctuation; "m²" and "10³" are left alone
_SUPERSCRIPT = re.compile(r"(?:(?<=[A-Za-z]{3})|(?<=[.,;:!?)”\"']))[⁰¹²³⁴⁵⁶⁷⁸⁹]+")

_ENGLISH_ABBREVIATIONS = [
    (re.compile(r"\be\.g\."), "for example"),
    (re.compile(r"\bi\.e\."), "that is"),
    (re.compile(r"\bvs\."), "versus"),
    (re.compile(r"\bDr\.(?=\s+[A-Z])"), "Doctor"),
    (re.compile(r"\bMr\.(?=\s+[A-Z])"), "Mister"),
    (re.compile(r"\bMrs\.(?=\s+[A-Z])"), "Missus"),
    (re.compile(r"\bMs\.(?=\s+[A-Z])"), "Ms"),
    (re.compile(r"\bProf\.(?=\s+[A-Z])"), "Professor"),
    (re.compile(r"\bFigs\.(?=\s+\d)"), "Figures"),
    (re.compile(r"\bFig\.(?=\s+\d)"), "Figure"),
]
_ETC = re.compile(r"\betc\.")


def flatten_pages(text):
    """Text with page breaks turned into plain line breaks (used when cleanup is off)"""
    return text.replace(PAGE_BREAK, "\n")


def clean_text(text, language="en"):
    """Return `text` ready for speech: no page furniture, citations or footnote marks.

    `language` is the language code of the voice; abbreviations are only expanded for
    English. Falls back to the unchanged text if cleaning would leave nothing.
    """
    original = flatten_pages(text)
    pages = [_page_lines(page) for page in text.split(PAGE_BREAK)]

    repeated = _repeated_edge_lines(pages)
    paged = len(pages) > 1
    pages = [_strip_page_furniture(lines, repeated, paged) for lines in pages]
    cleaned = _join_pages(pages)

    cleaned = _HYPHEN_BREAK.sub("", cleaned)
    cleaned = _CITATION.sub("", cleaned)
    cleaned = _SUPERSCRIPT.sub("", cleaned)
    if (language or "en").lower().startswith("en"):
        cleaned = _expand_abbreviations(cleaned)
    cleaned = _collapse_whitespace(cleaned)

    if not cleaned:
        logger.warning("Text cleanup would remove all the text; keeping the original")
        return original
    logger.info("Text cleanup removed %d of %d characters", len(original) - len(cleaned), len(original))
    return cleaned


# --- pages, headers and footers ------------------------------------------------------------

def _page_lines(page):
    return [line.strip() for line in page.splitlines()]


def _edge_positions(lines, count=EDGE_LINES):
    """Indexes of the first and last `count` non-empty lines of a page"""
    filled = [i for i, line in enumerate(lines) if line]
    return set(filled[:count]) | set(filled[-count:])


def _shape(line):
    """A line with a leading or trailing number blanked, so "Smith - 12" and "Smith - 13"
    look the same while numbers inside a sentence still tell lines apart"""
    return re.sub(r"^\d+[\s|.\-–—]*|[\s|.\-–—]*\d+$", "#", line.lower())


def _repeated_edge_lines(pages):
    """Shapes of short lines that sit at the edge of many pages: running headers/footers"""
    if len(pages) < MIN_PAGES_FOR_HEADERS:
        return set()
    seen = {}
    for lines in pages:
        shapes = {_shape(lines[i]) for i in _edge_positions(lines) if len(lines[i]) <= MAX_HEADER_CHARS}
        for shape in shapes:
            seen[shape] = seen.get(shape, 0) + 1
    needed = max(MIN_PAGES_FOR_HEADERS, math.ceil(MIN_HEADER_PAGE_SHARE * len(pages)))
    return {shape for shape, count in seen.items() if count >= needed}


def _is_page_number(line, at_edge):
    if _EXPLICIT_PAGE_NUMBER.match(line):
        return True
    return at_edge and bool(_EDGE_PAGE_NUMBER.match(line) or _ROMAN_NUMERAL.match(line))


def _strip_page_furniture(lines, repeated, paged):
    """Drop page numbers and repeated headers/footers from one page's lines.

    Bare numbers and numerals are only page numbers when the text really has pages."""
    edges = _edge_positions(lines)
    number_edges = _edge_positions(lines, NUMBER_EDGE_LINES) if paged else set()
    kept = []
    for i, line in enumerate(lines):
        if line:
            if _is_page_number(line, i in number_edges):
                continue
            if i in edges and len(line) <= MAX_HEADER_CHARS and _shape(line) in repeated:
                continue
        kept.append(line)
    return kept


def _join_pages(pages):
    """Join pages, keeping a sentence that runs across a page break in one paragraph"""
    text = ""
    for lines in pages:
        body = "\n".join(lines).strip("\n")
        if not body:
            continue
        if text:
            text += "\n\n" if text.rstrip()[-1] in ".!?:\"”)" else "\n"
        text += body
    return text


# --- wording ---------------------------------------------------------------------------------

def _expand_abbreviations(text):
    for pattern, replacement in _ENGLISH_ABBREVIATIONS:
        text = pattern.sub(replacement, text)

    def etc(match):
        following = text[match.end():].lstrip()
        # keep the full stop when "etc." ends a sentence
        return "et cetera." if not following or following[0].isupper() or following[0] in "\"“(" else "et cetera"

    return _ETC.sub(etc, text)


def _collapse_whitespace(text):
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"[ \t]+(?=[,.;:!?])", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
