import pytest

from amendtrace.engine.operations import Reason
from amendtrace.extractor.grammar import NotUnderstood, clean_wording, read_edits
from amendtrace.extractor.instructions import Instruction, Paragraph, read_instructions
from amendtrace.extractor.resolve import apply_amendment
from amendtrace.parser.tree import parse_agreement


def page(*lines):
    return "<html><body>" + "".join(f"<div>{line}</div>" for line in lines) + "</body></html>"


def read(text, *body, context=""):
    edits = read_edits(Instruction(text, tuple(Paragraph(line, ()) for line in body), context))
    return [(e.op_type, e.target_path, e.part, e.old_text, e.new_text) for e in edits]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            (
                "(a) Section 2.01(b) of the Credit Agreement is hereby amended by replacing "
                "“$50,000,000” with “$75,000,000”."
            ),
            ("REPLACE_TEXT", "2.01/b", "", "$50,000,000", "$75,000,000"),
        ),
        (
            (
                "Section 4.1 is hereby amended by deleting the phrase “Old Rate” in the first "
                "sentence of such section and replacing it with “New Rate.”"
            ),
            ("REPLACE_TEXT", "4.1", "", "Old Rate", "New Rate"),
        ),
        (
            "Section 4.1 is amended by deleting the reference to “Amy Smith” therein.",
            ("REPLACE_TEXT", "4.1", "", "Amy Smith", ""),
        ),
        (
            "Section 4.1 is amended by adding “or more” immediately after the phrase “one”.",
            ("INSERT_TEXT", "4.1", "", "one", "or more"),
        ),
        (
            "Section 1.1 is amended by deleting the definition of “Old Rate.”",
            ("DELETE_NODE", "1.1/def:old-rate", "", "", ""),
        ),
        (
            "Section 4.1 is amended by replacing “A” with “B” in each place it appears.",
            None,  # the place comes after the new words, which the grammar doesn't cover
        ),
    ],
)
def test_one_line_instructions(text, expected):
    if expected is None:
        with pytest.raises(NotUnderstood):
            read(text)
    else:
        assert read(text) == [expected]


@pytest.mark.parametrize(
    ("text", "body", "expected"),
    [
        (
            (
                "Section 9.1 is hereby amended by deleting such Section in its entirety and "
                "replacing it with the following:"
            ),
            "“SECTION 9.1 New.”",
            ("REPLACE_NODE", "9.1", "", "", "SECTION 9.1 New."),
        ),
        (
            (
                "Section 3.2 is amended by deleting the first sentence thereof (but not deleting "
                "subsections (a) through (h)) and replacing it with the following:"
            ),
            "“New sentence.”",
            ("REPLACE_TEXT", "3.2", "sentence:first", "", "New sentence."),
        ),
        (
            (
                "The first sentence of Section 2.01(b) of the Credit Agreement is hereby deleted and "
                "the following is substituted therefor:"
            ),
            "“New sentence.”",
            ("REPLACE_TEXT", "2.01/b", "sentence:first", "", "New sentence."),
        ),
        (
            (
                "Article II is hereby amended by adding the following new Section 2.10 immediately "
                "after the end of Section 2.9:"
            ),
            "“SECTION 2.10 New.”",
            ("INSERT_AFTER", "2.9", "", "", "SECTION 2.10 New."),
        ),
        (
            (
                "Section 1.1 is amended by adding the following new definition in appropriate "
                "alphabetical order:"
            ),
            "“‘Bank’ means the “big” bank.”",
            ("ADD_DEFINITION", "1.1", "", "", "“Bank” means the “big” bank."),
        ),
    ],
)
def test_instructions_with_new_wording_below(text, body, expected):
    assert read(text, body) == [expected]


def test_item_uses_the_section_named_above_it():
    edits = read(
        "(i) deleting the table in the definition of “Rate” and replacing it with the following:",
        "I | 1%",
        context="(a) Section 1.1 of the Credit Agreement is hereby amended by:",
    )
    assert edits == [("REPLACE_TEXT", "1.1/def:rate", "table", "", "I | 1%")]


@pytest.mark.parametrize(
    ("text", "body"),
    [
        ("Section 4.1 is amended to make it fairer.", ()),
        ("Schedule 1.1 is hereby deleted in its entirety and replaced with Schedule A.", ()),
        # The heading and the new wording name different terms.
        (
            (
                "Section 1.1 is amended by deleting the definition of “Agent” and replacing it with "
                "the following:"
            ),
            ("“Bank” means a bank.",),
        ),
        # The new wording is missing.
        ("Section 4.1 is amended by deleting it and replacing it with the following:", ()),
        # The new wording would be ignored.
        ("Section 4.1 is amended by deleting “x”.", ("“Something else.”",)),
        ("Section 4.1 is amended by deleting “x” in Section 5.1.", ()),
        ("(i) deleting “x”.", ()),
    ],
)
def test_unclear_instructions_are_refused(text, body):
    with pytest.raises(NotUnderstood):
        read(text, *body)


def test_instructions_are_split_from_new_wording():
    found = read_instructions(
        page(
            "THIS AMENDMENT is made to the Credit Agreement, as amended by Amendment No. 1.",
            "(a) Section 1.1 of the Credit Agreement is hereby amended by:",
            "(i) replacing the following definitions:",
            "“‘Bank’ means a bank.",
            "‘Loan’ means a loan.”",
            "(ii) something in unfamiliar words.",
            "For the avoidance of doubt, nothing else changes.",
            "(b) Section 2.1 of the Credit Agreement is hereby deleted.",
            "3. Conditions. The Agent must receive the following:",
            "(a) a copy of the Credit Agreement as it is amended today.",
        )
    )
    assert [item.text[:4] for item in found] == ["(i) ", "(ii)", "(b) "]
    assert len(found[0].body) == 2
    assert found[1].context.startswith("(a) Section 1.1")
    assert found[2].context == ""


def test_unclosed_quote_ends_at_the_next_instruction():
    found = read_instructions(
        page(
            "(a) Section 1.1 of the Credit Agreement is hereby amended by adding the following:",
            "“This quotation is never closed.",
            "(b) Section 2.1 of the Credit Agreement is hereby deleted.",
        )
    )
    assert len(found) == 2


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("“‘Bank’ means a bank.”", "“Bank” means a bank."),
        ("““Bank” means the “big” bank.”", "“Bank” means the “big” bank."),
        ("“Bank” means a bank.", "“Bank” means a bank."),
        ("“(i) one,”.", "(i) one,"),
    ],
)
def test_clean_wording(raw, clean):
    assert clean_wording(raw) == clean


AGREEMENT = parse_agreement(
    page(
        "SECTION 1.1. Rules. First rule of Bank No. 1 Ltd. Second rule.",
        "SECTION 1.2. Uses. The Lender may (i) lend, (ii) hold as in clause (i) above, and "
        "(iii) sell.",
        "SECTION 1.3. Ends. Text (i) one. More (i) two.",
    )
)


def amend(*lines):
    return apply_amendment(page(*lines), AGREEMENT, 1)


def test_sentence_is_found_in_the_agreement():
    result = amend(
        "(a) Section 1.1 is amended by deleting the last sentence thereof and replacing it with "
        "the following:",
        "“Last rule.”",
    )
    assert result.tree.find("1.1").text.endswith("First rule of Bank No. 1 Ltd. Last rule.")


def test_clause_inside_a_sentence():
    result = amend(
        "(a) Section 1.2 is amended by deleting clause (ii) thereof and replacing it with the "
        "following:",
        "“(ii) keep,”",
    )
    assert "(i) lend, (ii) keep, and (iii) sell." in result.tree.find("1.2").text


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("(a) Section 7.7 is amended by deleting “x”.", Reason.TARGET_MISSING),
        ("(a) Section 1.1 is amended by deleting “x”.", Reason.TEXT_NOT_FOUND),
        ("(a) Section 1.1 is amended by deleting “rule”.", Reason.TEXT_NOT_UNIQUE),
        ("(a) Section 1.3 is amended by deleting clause (i) thereof.", Reason.TEXT_NOT_UNIQUE),
        ("(a) Section 1.1 is amended in spirit.", Reason.UNSUPPORTED),
    ],
)
def test_uncertain_edits_go_to_review(line, reason):
    result = amend(line)
    assert [item.reason for item in result.review] == [reason]
    assert result.tree is AGREEMENT


def test_instruction_is_applied_completely_or_not_at_all():
    result = amend("(a) Section 1.2 is amended by deleting “lend” and deleting “missing”.")
    assert result.tree is AGREEMENT
    assert len(result.review) == 1
