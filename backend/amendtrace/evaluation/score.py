"""Score the extractor against hand-made labels."""

import gzip
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..extractor.grammar import NotUnderstood, read_edits
from ..extractor.instructions import read_instructions
from ..parser.blocks import decode

Key = tuple[str, str, str, str, str]


@dataclass(frozen=True)
class Score:
    correct: int
    accepted: int
    expected: int
    wrong: tuple[tuple[str, Key], ...]
    missed: tuple[tuple[str, Key], ...]
    refused: tuple[tuple[str, str, str], ...]  # document, instruction, reason
    overlooked: tuple[tuple[str, str], ...]  # labelled, but neither applied nor sent to review

    @property
    def precision(self) -> float:
        return self.correct / self.accepted if self.accepted else 0.0

    @property
    def recall(self) -> float:
        return self.correct / self.expected if self.expected else 0.0


def score(cases_path: Path, documents: Path) -> Score:
    cases = json.loads(cases_path.read_text("utf-8"))["cases"]
    wrong, missed, refused, overlooked = [], [], [], []
    correct = accepted = expected = 0
    for name in dict.fromkeys(case["document"] for case in cases):
        want = Counter(
            edit_key(edit)
            for case in cases
            if case["document"] == name
            for edit in case["expected"]
            if edit["op_type"] != "UNSUPPORTED"
        )
        got: Counter[Key] = Counter()
        source = decode(gzip.decompress((documents / f"{name}.htm.gz").read_bytes()))
        found = read_instructions(source)
        seen = [_plain(instruction.text) for instruction in found]
        for case in cases:
            words = _plain(case["instruction"])
            if case["document"] == name and not any(words in s or s in words for s in seen):
                overlooked.append((name, case["instruction"]))
        for instruction in found:
            try:
                edits = read_edits(instruction)
            except NotUnderstood as reason:
                refused.append((name, instruction.text, str(reason)))
                continue
            got.update(edit_key(vars(edit)) for edit in edits)
        correct += (want & got).total()
        accepted += got.total()
        expected += want.total()
        wrong += [(name, key) for key in (got - want).elements()]
        missed += [(name, key) for key in (want - got).elements()]
    return Score(
        correct=correct,
        accepted=accepted,
        expected=expected,
        wrong=tuple(wrong),
        missed=tuple(missed),
        refused=tuple(refused),
        overlooked=tuple(overlooked),
    )


def edit_key(edit: dict[str, Any]) -> Key:
    """What must match: the edit, its place and its exact words.

    Spacing and quotation mark style are ignored. "Clause (i) of Section 3.1(a)" and
    "Section 3.1(a)(i)" are the same place.
    """
    op_type, path, part = str(edit["op_type"]), edit["target_path"], edit["part"]
    if part.startswith("clause:") and op_type in ("REPLACE_TEXT", "REPLACE_NODE"):
        path, part = f"{path}/{part.removeprefix('clause:')}", ""
        if not edit["old_text"]:
            op_type = "REPLACE_NODE"
    return op_type, path, part, _plain(edit["old_text"]), _plain(edit["new_text"])


def _plain(text: str) -> str:
    return re.sub(r"[\s|“”‘’\"']", "", text)
