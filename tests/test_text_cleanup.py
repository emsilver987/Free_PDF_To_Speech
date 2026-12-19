import pytest

from backend.converters.text_cleanup import PAGE_BREAK, clean_text, flatten_pages


def book(*pages):
    return PAGE_BREAK.join(pages)


def test_plain_text_with_nothing_to_clean_is_unchanged():
    text = "A normal paragraph.\n\nAnother one, with a comma."
    assert clean_text(text) == text


def test_the_result_never_contains_page_breaks():
    assert PAGE_BREAK not in clean_text(book("One.", "Two.", "Three."))
    assert flatten_pages(book("a", "b")) == "a\nb"


# --- page numbers -------------------------------------------------------------------------

@pytest.mark.parametrize("line", ["- 12 -", "– 7 –", "Page 12", "page 3", "p. 4", "Page 12 of 340", "12 of 340", "12/340"])
def test_explicit_page_number_lines_are_removed_anywhere(line):
    assert clean_text(f"Before the number.\n{line}\nAfter the number.") == "Before the number.\nAfter the number."


def test_bare_numbers_are_only_page_numbers_at_the_edge_of_a_page():
    pages = book("Chapter text one.\n\n12", "Top.\n13\nChapter text two.\n14")
    assert clean_text(pages) == "Chapter text one.\n\nTop.\n13\nChapter text two."


def test_a_bare_number_in_the_middle_of_a_page_is_kept():
    text = "The answers were:\n\n42\n\nAnd then the lecture continued for a while longer."
    assert clean_text(text) == text


@pytest.mark.parametrize("numeral", ["iv", "XII", "ix"])
def test_roman_numeral_page_numbers_at_the_edge(numeral):
    assert clean_text(book(f"Preface text.\n{numeral}", "Next page text.")) == "Preface text.\n\nNext page text."


def test_a_roman_looking_word_inside_a_sentence_is_kept():
    text = "Louis XIV ruled. The mix was civil."
    assert clean_text(text) == text


def test_a_real_sentence_ending_in_a_number_is_kept():
    text = "The treaty was signed in 1648.\nIt ended the war on page 12"
    assert clean_text(text) == text


# --- running headers and footers ----------------------------------------------------------------

def test_repeated_header_and_footer_are_removed_from_every_page():
    pages = [f"THE GREAT BOOK\nText of page {i} goes here.\nMore text {i}.\nChapter One | {i}" for i in range(1, 6)]
    # (body lines carry their own digits mid-line, so they are not mistaken for furniture)
    out = clean_text(book(*pages))
    assert "THE GREAT BOOK" not in out and "Chapter One" not in out
    assert "Text of page 3 goes here." in out and "More text 5." in out


def test_headers_that_differ_only_by_digits_are_still_matched():
    pages = [f"Smith - {i}\nBody {i}." for i in range(10, 16)]
    out = clean_text(book(*pages))
    assert "Smith" not in out and out.count("Body") == 6


def test_a_repeated_line_in_the_middle_of_pages_is_not_a_header():
    pages = [f"Top {i}.\nIntro line {i}.\nthe refrain\nMiddle {i}.\nOutro {i}.\nBottom {i}." for i in range(5)]
    assert clean_text(book(*pages)).count("the refrain") == 5


def test_a_line_repeated_on_too_few_pages_is_kept():
    pages = ["Shared line\nBody 1."] + [f"Body {i}.\nTail {i}." for i in range(2, 9)] + ["Shared line\nBody 9."]
    assert clean_text(book(*pages)).count("Shared line") == 2        # 2 of 9 pages: below the threshold


def test_fewer_than_three_pages_never_count_as_having_headers():
    out = clean_text(book("Header\nBody one.", "Header\nBody two."))
    assert out.count("Header") == 2


def test_long_repeated_lines_are_not_treated_as_headers():
    long_line = "This is a very long line that repeats on every page but is far too long to be a running header. " * 2
    pages = [f"{long_line}\nBody {i}." for i in range(5)]
    assert clean_text(book(*pages)).count("far too long") == 10


# --- joining pages and hyphenation ----------------------------------------------------------------

def test_a_sentence_running_across_a_page_break_stays_together():
    assert clean_text(book("The sentence runs on and", "continues here.")) == "The sentence runs on and\ncontinues here."


def test_a_finished_paragraph_before_a_page_break_starts_a_new_paragraph():
    assert clean_text(book("It ends here.", "A new start.")) == "It ends here.\n\nA new start."


def test_empty_pages_are_skipped():
    assert clean_text(book("One.", "", "Two.")) == "One.\n\nTwo."


@pytest.mark.parametrize("text, expected", [
    ("an exam-\nple of it", "an example of it"),
    ("hyphen-\n  ated words", "hyphenated words"),
    ("a state-of-the-art\nsystem", "a state-of-the-art\nsystem"),     # hyphen not at a line end
    ("the year 1990-\nSeptember", "the year 1990-\nSeptember"),       # not after a letter
    ("a well-\nKnown name", "a well-\nKnown name"),                   # next line capitalised
])
def test_hyphenated_line_breaks(text, expected):
    assert clean_text(text) == expected


def test_a_word_split_across_a_page_break_is_joined():
    assert clean_text(book("a long exam-", "ple of this")) == "a long example of this"


# --- citations and footnote marks ----------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("as shown [12].", "as shown."),
    ("several studies [1, 2] agree", "several studies agree"),
    ("see [3-5] and [7–9]", "see and"),
    ("the list [a] and [sic] stay", "the list [a] and [sic] stay"),
    ("an array a[3] index", "an array a index"),
])
def test_bracketed_numeric_citations(text, expected):
    assert clean_text(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("a claim¹ and another²³.", "a claim and another."),
    ("It ended.² Then more.", "It ended. Then more."),
    ("an area of 5 m² and 10³ units", "an area of 5 m² and 10³ units"),
    ("a tiny cm² patch", "a tiny cm² patch"),
])
def test_superscript_footnote_marks(text, expected):
    assert clean_text(text) == expected


# --- abbreviations --------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("fruit, e.g. apples", "fruit, for example apples"),
    ("that is, i.e. the end", "that is, that is the end"),
    ("A vs. B", "A versus B"),
    ("Dr. Smith met Mr. Jones, Mrs. Lee and Ms. Kim with Prof. Gray.",
     "Doctor Smith met Mister Jones, Missus Lee and Ms Kim with Professor Gray."),
    ("see Fig. 3 and Figs. 4", "see Figure 3 and Figures 4"),
    ("apples, pears, etc. and more", "apples, pears, et cetera and more"),
    ("apples, pears, etc. Then it ended.", "apples, pears, et cetera. Then it ended."),
    ("apples, pears, etc.", "apples, pears, et cetera."),
])
def test_english_abbreviations_are_expanded(text, expected):
    assert clean_text(text, "en") == expected


@pytest.mark.parametrize("text", [
    "St. Louis and No. 5",             # ambiguous: left alone
    "He lives on Elm Dr. by the park",  # a street, not a doctor (not followed by a name)
    "the Fig. tree",                    # not a figure reference
    "dr. smith",                        # case-sensitive
])
def test_ambiguous_abbreviations_are_left_alone(text):
    assert clean_text(text) == text


@pytest.mark.parametrize("language", ["es", "fr", "de", "ja"])
def test_other_languages_keep_their_abbreviations(language):
    text = "Dr. Smith, e.g. apples, etc."
    assert clean_text(text, language) == text


def test_language_variants_of_english_count_as_english():
    assert clean_text("e.g. this", "en-gb") == "for example this"
    assert clean_text("e.g. this", None) == "for example this"


def test_other_cleanup_still_applies_in_other_languages():
    assert clean_text("une affirmation [4] ici", "fr") == "une affirmation ici"


# --- whitespace and fallback ----------------------------------------------------------------------

def test_leftover_spacing_is_collapsed():
    assert clean_text("word  [3] , then   more") == "word, then more"


def test_paragraph_structure_survives_for_chunking():
    out = clean_text("First paragraph [1].\n\n\n\nSecond paragraph.")
    assert out == "First paragraph.\n\nSecond paragraph."


def test_if_everything_would_be_removed_the_original_text_is_kept(caplog):
    pages = book("- 1 -", "- 2 -", "- 3 -")
    with caplog.at_level("WARNING"):
        assert clean_text(pages) == "- 1 -\n- 2 -\n- 3 -"
    assert "keeping the original" in caplog.text


def test_reports_how_much_was_removed(caplog):
    with caplog.at_level("INFO"):
        clean_text("A sentence [1].\nPage 2\nAnother.")
    assert "Text cleanup removed" in caplog.text
