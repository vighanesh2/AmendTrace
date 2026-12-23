"""Small cases for each parsing rule."""

import pytest

from amendtrace.parser.numbering import readings
from amendtrace.parser.tree import parse_agreement


def line(text, margin=0, indent=36):
    return f'<div style="MARGIN-LEFT: {margin}pt; TEXT-INDENT: {indent}pt">{text}</div>\n'


def parse(*lines):
    return parse_agreement("<html><body>" + "".join(lines) + "</body></html>")


def paths(tree, section):
    return [node.path for node in tree.find(section).walk()][1:]


PAGE_BREAK = "<div>12</div><hr>"


def test_heading_is_split_from_text():
    tree = parse(line("SECTION 2.1.&#160;&#160;<u>Loans; Etc.</u>.  The Lender agrees."))
    section = tree.find("2.1")
    assert (section.heading, section.text) == ("Loans; Etc.", "The Lender agrees.")


def test_underlined_word_without_full_stop_is_not_a_heading():
    tree = parse(line("SECTION 2.1. Loans"), line("(a) <u>provided</u> that it is so."))
    assert tree.find("2.1/a").heading == ""
    assert tree.find("2.1/a").text == "provided that it is so."


def test_contents_page_is_not_the_agreement():
    contents = "<table><tr><td>SECTION 1.1.</td><td>Terms</td><td>4</td></tr></table>"
    for toc in (contents, line("SECTION 1.1. Terms 4") + line("SECTION 1.2. More 5")):
        tree = parse(toc, line("SECTION 1.1. Real terms."), line("SECTION 1.2. Real more."))
        assert [n.text for n in tree.walk() if n.kind == "section"] == ["Real terms.", "Real more."]


def test_letter_i_and_roman_i_are_told_apart():
    items = [line(f"({letter}) x;") for letter in "abcdefgh"]
    tree = parse(
        line("SECTION 1.1. A"),
        *items,
        line("(i) nested;", margin=36),
        line("(ii) nested;", margin=36),
        line("(i) ninth;"),
        line("(j) tenth."),
    )
    assert paths(tree, "1.1")[-5:] == ["1.1/h", "1.1/h/i", "1.1/h/ii", "1.1/i", "1.1/j"]


def test_sentence_split_by_a_page_is_joined():
    tree = parse(
        line("SECTION 1.1. Subject to"),
        PAGE_BREAK,
        line("Article II and the rest.", indent=0),
        line("SECTION 1.2. Next."),
    )
    section = tree.find("1.1")
    assert section.text == "Subject to Article II and the rest."
    assert len(section.spans) == 2


def test_unclear_page_break_is_reported():
    tree = parse(line("SECTION 1.1. One."), PAGE_BREAK, line("Two.", indent=0))
    assert tree.find("1.1").text == "One. Two."
    assert "Unclear page break" in tree.warnings[0]


def test_text_after_a_list_belongs_to_the_parent_and_the_list_can_go_on():
    tree = parse(
        line("SECTION 1.1. If:"),
        line("(a) one;"),
        line("then all apply.", indent=0),
        line("(b) two."),
    )
    assert paths(tree, "1.1") == ["1.1/a", "1.1/p1", "1.1/b"]


def test_clause_out_of_order_is_reported_and_kept():
    tree = parse(line("SECTION 1.1. A"), line("(a) one;"), line("(d) four."))
    assert "does not follow the numbering" in tree.warnings[0]
    assert tree.find("1.1/a/p1").text == "(d) four."


def test_definitions_are_nodes_with_their_own_clauses():
    tree = parse(
        line("SECTION 1.1. <u>Definitions</u>. Terms:"),
        line("“<u>Moody’s</u>” means Moody’s Investors Service."),
        line("“<u>Business Day</u>” means:"),
        line("(a) a weekday; and"),
        line("(b) not a holiday."),
        line("For all purposes hereof, London time applies."),
    )
    assert paths(tree, "1.1") == [
        "1.1/def:moodys",
        "1.1/def:business-day",
        "1.1/def:business-day/a",
        "1.1/def:business-day/b",
        "1.1/def:business-day/p1",
    ]


def test_table_keeps_its_rows():
    table = "<table><tr><td>I</td><td>0.75%</td></tr><tr><td>II</td><td>1%</td></tr></table>"
    tree = parse(line("SECTION 1.1. Rates:"), table)
    assert tree.find("1.1/p1").text == "I | 0.75%\nII | 1%"


def test_table_percent_sign_and_symbol_font():
    row = (
        '<tr><td><font style="font-family:Symbol">&#179;</font> AA-</td><td>0.6</td><td>%</td></tr>'
    )
    tree = parse(line("SECTION 1.1. Rates:"), f"<table>{row}</table>")
    assert tree.find("1.1/p1").text == "≥ AA- | 0.6%"


def test_words_split_across_tags_stay_whole():
    tree = parse(line("SECTION 1.1. Com<font>mit</font>ment &amp; Fee"))
    assert tree.find("1.1").text == "Commitment & Fee"


def test_document_without_sections_is_an_error():
    with pytest.raises(ValueError, match="No numbered sections"):
        parse(line("Hello"))


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("i", {"lower": 9, "roman": 1}),
        ("iv", {"roman": 4}),
        ("C", {"upper": 3}),
        ("bb", {"lower": 28}),
        ("12", {"digit": 12}),
        ("the", {}),
    ],
)
def test_label_readings(label, expected):
    assert readings(label) == expected
