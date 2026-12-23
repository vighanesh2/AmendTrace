import pytest
from hypothesis import given
from hypothesis import strategies as st

from amendtrace.engine.apply import apply
from amendtrace.engine.operations import MatchMode, Operation, OpType, Reason
from amendtrace.parser.tree import parse_agreement


def line(text):
    return f'<div style="TEXT-INDENT: 36pt">{text}</div>'


SOURCE = "".join(
    line(text)
    for text in (
        "ARTICLE I",
        "TERMS",
        "SECTION 1.1. <u>Definitions</u>. Terms:",
        "“Agent” means the Bank.",
        "“Limit” means $50,000,000.",
        "SECTION 1.2. <u>Loans</u>. The Lender lends. The Lenders agree.",
        "(a) up to $50,000,000,000; and",
        "(b) to the Lender of record.",
        "SECTION 1.3. <u>Fees</u>. None (or less).",
    )
)
TREE = parse_agreement(f"<html><body>{SOURCE}</body></html>")


def op(op_type, target_path, **fields):
    return Operation("a1-1", OpType(op_type), target_path, source_quote="", **fields)


def run(operation):
    result = apply(TREE, (operation,))
    assert result.failed == (), result.failed
    return result.tree


def reason(operation):
    result = apply(TREE, (operation,))
    assert result.applied == ()
    assert result.tree == TREE
    return result.failed[0].reason


def paths(tree):
    return [node.path for node in tree.walk()]


def test_replace_text():
    tree = run(op("REPLACE_TEXT", "1.1/def:limit", old_text="$50,000,000", new_text="$75,000,000"))
    assert tree.find("1.1/def:limit").text == "“Limit” means $75,000,000."
    assert tree.find("1.1/def:limit").changed_by == ("a1-1",)
    assert TREE.find("1.1/def:limit").text == "“Limit” means $50,000,000."


def test_replace_text_searches_below_the_target():
    tree = run(op("REPLACE_TEXT", "1.2", old_text="of record", new_text="at closing"))
    assert tree.find("1.2/b").text == "to the Lender at closing."
    assert tree.find("1.2").changed_by == ()


def test_deleting_words_leaves_one_space():
    tree = run(op("REPLACE_TEXT", "1.2/b", old_text="the"))
    assert tree.find("1.2/b").text == "to Lender of record."


def test_amount_is_not_found_inside_a_larger_amount():
    # Section 1.2 has $50,000,000,000, which only looks like $50,000,000.
    operation = op("REPLACE_TEXT", "1.2", old_text="$50,000,000", new_text="$1")
    assert reason(operation) is Reason.TEXT_NOT_FOUND


def test_repeated_text_needs_permission():
    fields = {"old_text": "Lender", "new_text": "Bank"}
    assert reason(op("REPLACE_TEXT", "1.2", **fields)) is Reason.TEXT_NOT_UNIQUE


def test_replace_all_stops_at_longer_words():
    # "Lenders" would be left behind, so a person should decide.
    fields = {"old_text": "Lender", "new_text": "Bank", "match_mode": MatchMode.ALL}
    assert reason(op("REPLACE_TEXT", "1.2", **fields)) is Reason.TEXT_NOT_UNIQUE


def test_replace_all():
    fields = {"old_text": "to", "new_text": "for", "match_mode": MatchMode.ALL}
    tree = run(op("REPLACE_TEXT", "1.2", **fields))
    assert tree.find("1.2/a").text == "up for $50,000,000,000; and"
    assert tree.find("1.2/b").text == "for the Lender of record."


@pytest.mark.parametrize(
    ("target", "old_text", "expected"),
    [
        ("1.3", "", "None (or less). More."),
        ("1.3", "(or less)", "None (or less) More."),
    ],
)
def test_insert_text(target, old_text, expected):
    tree = run(op("INSERT_TEXT", target, old_text=old_text, new_text="More."))
    assert tree.find(target).text == expected


def test_insert_at_the_end_of_a_section_with_a_list():
    tree = run(op("INSERT_TEXT", "1.2", new_text="That is all."))
    assert [child.path for child in tree.find("1.2").children] == ["1.2/a", "1.2/b", "1.2/p1"]


def test_replace_node_keeps_ids():
    text = "SECTION 1.2. Loans. New terms:\n(a) one; and\n(b) two; and\n(c) three."
    tree = run(op("REPLACE_NODE", "1.2", new_text=text, new_headings=("Loans",)))
    section = tree.find("1.2")
    assert (section.heading, section.text) == ("Loans", "New terms:")
    assert section.node_id == TREE.find("1.2").node_id
    assert tree.find("1.2/b").node_id == TREE.find("1.2/b").node_id
    assert tree.find("1.2/c").node_id == "a1-1-4"


def test_insert_section():
    text = "SECTION 1.4. New.\n(a) one;\n\t(i) nested;\n(b) two."
    tree = run(op("INSERT_AFTER", "1.3", new_text=text))
    assert paths(tree)[-5:] == ["1.3", "1.4", "1.4/a", "1.4/a/i", "1.4/b"]


def test_add_definition_in_alphabetical_order():
    tree = run(op("ADD_DEFINITION", "1.1", new_text="“Bank” means the bank."))
    labels = [node.label for node in tree.find("1.1").children]
    assert labels == ["Agent", "Bank", "Limit"]


def test_delete_node_keeps_other_labels():
    tree = run(op("DELETE_NODE", "1.2/a"))
    assert [child.path for child in tree.find("1.2").children] == ["1.2/b"]


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (op("DELETE_NODE", "9.9"), Reason.TARGET_MISSING),
        (op("REPLACE_TEXT", "1.3", new_text="x"), Reason.TEXT_NOT_FOUND),
        (op("INSERT_AFTER", "1.1", new_text="SECTION 1.3. Again."), Reason.ALREADY_EXISTS),
        (op("ADD_DEFINITION", "1.1", new_text="“Agent” means me."), Reason.ALREADY_EXISTS),
        (op("REPLACE_NODE", "1.3", new_text="SECTION 1.4. Wrong."), Reason.INVALID_TEXT),
        (op("REPLACE_NODE", "1.3", new_text="No number."), Reason.INVALID_TEXT),
        (op("REPLACE_NODE", "1.3", new_text="SECTION 1.3. A\n(d) lost."), Reason.INVALID_TEXT),
        (op("INSERT_TEXT", "1.3", new_text=""), Reason.INVALID_TEXT),
    ],
)
def test_failures_have_reasons_and_change_nothing(operation, expected):
    assert reason(operation) is expected


def test_one_failure_does_not_stop_the_rest():
    result = apply(TREE, (op("DELETE_NODE", "9.9"), op("DELETE_NODE", "1.3")))
    assert len(result.applied) == len(result.failed) == 1
    assert result.tree.find("1.3") is None


def test_no_operations_change_nothing():
    assert apply(TREE, ()).tree is TREE


words = st.text(alphabet="abc LenderAgent.,()$0", max_size=12)
operations = st.builds(
    Operation,
    op_id=st.just("a1-1"),
    op_type=st.sampled_from(OpType),
    target_path=st.sampled_from([*paths(TREE), "9.9"]),
    source_quote=st.just(""),
    old_text=st.one_of(words, st.sampled_from(["Lender", "to", "$50,000,000", "means"])),
    new_text=st.one_of(
        words, st.sampled_from(["(a) new;", "SECTION 1.4. New.", "“Bank” means a bank."])
    ),
    match_mode=st.sampled_from(MatchMode),
)


@given(operations)
def test_only_the_target_and_its_parents_can_change(operation):
    result = apply(TREE, (operation,))
    assert result == apply(TREE, (operation,))
    if result.failed:
        assert result.tree is TREE
        return
    target = TREE.find(operation.target_path)
    inside = {node.node_id for node in target.walk()}
    parents = {n.node_id for n in TREE.walk() if any(c.node_id == target.node_id for c in n.walk())}
    after = {node.node_id: node for node in result.tree.walk()}
    for node in TREE.walk():
        if node.node_id not in inside | parents:
            assert after[node.node_id] is node
