import pytest

from backend.converters.chunking import split_text


def test_short_text_is_one_chunk():
    assert split_text("Hello there.", 100) == ["Hello there."]


def test_empty_text_has_no_chunks():
    assert split_text("  \n\n  ", 100) == []


def test_chunks_respect_the_limit_and_keep_every_word():
    text = " ".join(f"Sentence number {i} is here." for i in range(200))
    chunks = split_text(text, 120)
    assert all(len(c) <= 120 for c in chunks)
    assert " ".join(chunks).split() == text.split()


def test_prefers_sentence_boundaries():
    chunks = split_text("First sentence. Second sentence. Third sentence.", 35)
    assert chunks == ["First sentence. Second sentence.", "Third sentence."]


def test_paragraphs_stay_separated_inside_a_chunk():
    assert split_text("One.\n\nTwo.", 100) == ["One.\n\nTwo."]


def test_new_paragraph_starts_when_the_chunk_is_full():
    assert split_text("Aaaa bbbb.\n\nCccc dddd.", 12) == ["Aaaa bbbb.", "Cccc dddd."]


def test_a_long_sentence_is_split_at_spaces():
    chunks = split_text("word " * 50, 40)
    assert all(len(c) <= 40 for c in chunks) and len(chunks) > 1
    assert " ".join(chunks).split() == ["word"] * 50


def test_a_word_longer_than_the_limit_is_cut():
    chunks = split_text("x" * 25, 10)
    assert chunks == ["x" * 10, "x" * 10, "x" * 5]


def test_long_word_in_the_middle_of_a_sentence():
    chunks = split_text("ab " + "y" * 12 + " cd", 5)
    assert all(len(c) <= 5 for c in chunks)
    assert "".join(chunks).replace(" ", "") == "ab" + "y" * 12 + "cd"


def test_max_chars_must_be_positive():
    with pytest.raises(ValueError):
        split_text("hi", 0)
