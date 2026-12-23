"""Apply the real amendments and check the result against the parties' own marked copy."""

import gzip
from dataclasses import replace
from pathlib import Path

import pytest

from amendtrace.engine.apply import apply
from amendtrace.engine.operations import Reason, load_operations
from amendtrace.evaluation.marked_copy import compare, text_before_changes
from amendtrace.parser.blocks import decode
from amendtrace.parser.tree import parse_agreement

FIXTURES = Path(__file__).parent / "fixtures"
OPERATIONS = Path(__file__).parents[2] / "eval" / "blackrock" / "operations.json"
MATURITY = "1.1/def:maturity-date"


def read(name):
    return decode(gzip.decompress((FIXTURES / name).read_bytes()))


@pytest.fixture(scope="module")
def operations():
    return load_operations(OPERATIONS)


@pytest.fixture(scope="module")
def versions(operations):
    trees = [parse_agreement(read("blackrock-2011.htm.gz"))]
    for number in (1, 2, 3):
        result = apply(trees[-1], operations[number])
        assert result.failed == ()
        trees.append(result.tree)
    return trees


def test_maturity_date_moves_with_each_amendment(versions):
    dates = ["March 10, 2016", "March 30, 2017", "March 28, 2018", "March 28, 2019"]
    for tree, date in zip(versions, dates, strict=True):
        assert f"(a) {date}" in tree.find(MATURITY).text
    assert versions[3].find(MATURITY).changed_by == ("a1-3", "a2-1", "a3-7")


def test_result_matches_the_marked_copy(versions):
    expected = text_before_changes(read("blackrock-2015-marked.htm.gz"))
    counts = [len(compare(tree, expected)) for tree in versions]
    assert counts[0] > counts[1] > counts[3]

    # Both remaining differences were checked by hand. See the README.
    left = {difference.path: difference for difference in compare(versions[3], expected)}
    assert set(left) == {"1.1/def:applicable-percentage", "13.1"}
    rates = left["1.1/def:applicable-percentage"]
    assert rates.ours.replace("≥ AA-", "> AA-") == rates.theirs
    notices = left["13.1"]
    assert notices.ours.replace(": , General Counsel", ": _____________") == notices.theirs


def test_wrong_name_in_amendment_1_goes_to_review(versions, operations):
    # The amendment says "Commitments", but the agreement defines only "Commitment".
    literal = replace(operations[1][1], target_path="1.1/def:commitments")
    result = apply(versions[0], (literal,))
    assert result.failed[0].reason is Reason.TARGET_MISSING


def test_untouched_sections_are_shared_between_versions(versions):
    assert versions[3].find("9.1") is versions[0].find("9.1")
