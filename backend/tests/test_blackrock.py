"""Check the parsed 2011 BlackRock agreement against its raw HTML.

The checks read the HTML with a few regular expressions instead of the parser's own reader,
so a mistake in the reader can't hide itself.
"""

import gzip
import html
import re
from pathlib import Path

import pytest

from amendtrace.parser.blocks import decode
from amendtrace.parser.tree import parse_agreement

FIXTURE = Path(__file__).parent / "fixtures" / "blackrock-2011.htm.gz"


@pytest.fixture(scope="module")
def source():
    return decode(gzip.decompress(FIXTURE.read_bytes()))


@pytest.fixture(scope="module")
def tree(source):
    return parse_agreement(source)


def letters(fragment):
    """Visible characters of an HTML fragment, without spaces."""
    text = html.unescape(re.sub(r"<[^>]*>", "", fragment))
    return re.sub(r"[\s|]+", "", text)


def test_every_section_in_the_contents_page_is_found(tree):
    front = "\n".join(node.text for node in tree.nodes[0].walk())
    contents = {
        number: title.strip().rstrip(".")
        for number, title in re.findall(r"SECTION (\d+\.\d+)\. \| ([^|\n]+)", front)
    }
    sections = {n.label: n.heading.rstrip(".") for n in tree.walk() if n.kind == "section"}
    assert len(contents) == 114
    assert sections == contents


def test_nothing_is_lost_except_page_numbers(source, tree):
    spans = sorted(span for node in tree.walk() for span in node.spans)
    position = source.index("<body")
    skipped = []
    for start, end in spans:
        assert start >= position, "two nodes claim the same text"
        skipped.append(letters(_whole_tags(source[position:start])))
        position = end
    skipped.append(letters(_whole_tags(source[position:])))
    leftovers = [text for text in skipped if text]
    assert leftovers
    assert [text for text in leftovers if not re.fullmatch(r"\d{1,3}|[ivxlc]+", text)] == []


def _whole_tags(fragment):
    # A gap ends mid-reference when the next text starts with one, and starts after "&" likewise.
    return re.sub(r"^#?\w+;", "", fragment)


def test_node_text_matches_the_source(source, tree):
    for node in tree.walk():
        if node.kind in ("front", "back", "article"):
            continue
        original = "".join(letters(_complete(source, start, end)) for start, end in node.spans)
        parsed = letters(html.escape(node.heading + node.text)).replace(".", "")
        assert original.replace(".", "").endswith(parsed), node.path


def _complete(source, start, end):
    # A span that ends on a character reference stops at its "&".
    if source[end - 1] == "&":
        end = source.index(";", end) + 1
    return source[start:end]


def test_only_known_warning(tree):
    assert len(tree.warnings) == 1
    assert "Such financial statements show" in tree.warnings[0]


# Twenty places picked by hand: path, a phrase from the source, and the nodes directly below.
PICKED = [
    ("1.1/def:maturity-date", "earliest to occur of (a) March 10, 2016, (b)", ""),
    ("1.1/def:aggregate-commitment", "Dollars ($3,500,000,000.00).", ""),
    ("1.1/def:affiliate", "Shareholder is subject to a stockholders agreement", ""),
    ("1.1/def:business-day", "means", "a b c d e f"),
    ("1.1/def:applicable-percentage/p1", "III | A | 1.125% | 0.125% | 0.150%", ""),
    ("2.1", "in accordance with the terms of Section 2.4; provided that (a)", ""),
    ("2.2", "", "a b c"),
    ("2.2/b/i", "such failure of any other Revolving Credit Lender to fund", ""),
    ("2.8", "The Credit Facility shall terminate on the Maturity Date.", ""),
    ("4.13/a/i", "any United Kingdom Taxes are required to be deducted", "A B C D"),
    ("4.13/f/vi/p1", "no Borrower shall file any form relating to the HMRC", ""),
    ("4.16", "permitted by Applicable Law:", "a b c d e f g h"),
    ("6.1/i", "in accordance with GAAP. Such financial statements show", ""),
    ("6.1/o", "Each of the Company and each Foreign Borrower represents", "i ii iii iv"),
    ("9.1", "Consolidated Leverage Ratio to be greater than 3.00 to 1.00.", ""),
    ("11.1", "shall constitute an Event of Default", "a b c d e f g h i j k l m"),
    ("11.6", "or otherwise:", "a b p1 p2"),
    ("13.2", "or condition of this Agreement or any of the other", "a b c d e f g h p1 p2"),
    ("13.10/b", "Any Lender may at any time assign to one or more", "i ii iii iv p1"),
    ("14.3", "obligations under this Article XIV exceed or are more burdensome", ""),
]


@pytest.mark.parametrize(("path", "phrase", "children"), PICKED)
def test_picked_section(tree, path, phrase, children):
    node = tree.find(path)
    assert node is not None
    assert phrase in node.text
    assert [child.path.rsplit("/", 1)[1] for child in node.children] == children.split()
