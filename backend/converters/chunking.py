"""Split long text into pieces small enough to send to a TTS engine one at a time"""

import re

_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"(?<=[.!?…。！？])\s+")


def split_text(text, max_chars):
    """Split text into chunks of at most max_chars, breaking at natural boundaries.

    Prefers paragraph breaks, then sentence ends, then spaces; a single word longer
    than max_chars is cut. Short neighbouring pieces are packed together so a long
    document produces as few chunks as possible. Joining the chunks with spaces
    gives back the original words in order.
    """
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1")

    chunks = []
    current = ""
    for piece, starts_paragraph in _pieces(text, max_chars):
        separator = "\n\n" if starts_paragraph else " "
        if current and len(current) + len(separator) + len(piece) <= max_chars:
            current += separator + piece
        else:
            if current:
                chunks.append(current)
            current = piece
    if current:
        chunks.append(current)
    return chunks


def _pieces(text, max_chars):
    """Yield (piece, starts_new_paragraph); every piece fits in max_chars"""
    for paragraph in _PARAGRAPH_BREAK.split(text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        first = True
        for sentence in _SENTENCE_END.split(paragraph):
            for piece in _fit(sentence.strip(), max_chars):
                yield piece, first
                first = False


def _fit(sentence, max_chars):
    """The sentence itself if it fits, otherwise word-packed pieces (long words are cut)"""
    if len(sentence) <= max_chars:
        if sentence:
            yield sentence
        return

    line = ""
    for word in sentence.split():
        while len(word) > max_chars:
            if line:
                yield line
                line = ""
            yield word[:max_chars]
            word = word[max_chars:]
        if line and len(line) + 1 + len(word) > max_chars:
            yield line
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        yield line
