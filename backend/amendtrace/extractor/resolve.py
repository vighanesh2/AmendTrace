"""Turn an edit as the amendment describes it into an operation on a particular agreement.

"The first sentence" and "clause (i)" only mean something next to the agreement's text. This
finds them there. If the place isn't clear, it says so and the edit goes to review.
"""

import re
from dataclasses import dataclass

from ..engine.apply import apply
from ..engine.operations import MatchMode, Operation, OpType, Reason
from ..parser.numbering import readings
from ..parser.tree import Node, Tree
from .grammar import Edit, NotUnderstood, read_edits
from .instructions import read_instructions

# A full stop, then a capital. "No. 1", "Inc. and" and "U.S. Dollars" are not sentence ends.
SENTENCE_END = re.compile(r"(?<!\bNo)(?<!\bInc)(?<!\b[A-Z])\.(?=\s+[“(]?[A-Z])")


@dataclass(frozen=True)
class Review:
    """Something a person must decide."""

    instruction: str
    reason: Reason
    detail: str


@dataclass(frozen=True)
class Extraction:
    tree: Tree  # the agreement after every accepted operation
    accepted: tuple[Operation, ...]
    review: tuple[Review, ...]


class Unresolved(Exception):
    def __init__(self, reason: Reason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def apply_amendment(source: str, tree: Tree, number: int) -> Extraction:
    """Read an amendment and apply every edit that is certain."""
    accepted: list[Operation] = []
    review: list[Review] = []
    for instruction in read_instructions(source):
        # An instruction is applied completely or not at all.
        changed, operations = tree, []
        try:
            for edit in read_edits(instruction):
                op_id = f"a{number}-{len(accepted) + len(operations) + 1}"
                operation = resolve(edit, changed, op_id, instruction.text)
                result = apply(changed, (operation,))
                if result.failed:
                    raise Unresolved(result.failed[0].reason, result.failed[0].detail)
                changed = result.tree
                operations.append(operation)
        except NotUnderstood as problem:
            review.append(Review(instruction.text, Reason.UNSUPPORTED, str(problem)))
        except Unresolved as problem:
            review.append(Review(instruction.text, problem.reason, problem.detail))
        else:
            tree = changed
            accepted += operations
    return Extraction(tree, tuple(accepted), tuple(review))


def resolve(edit: Edit, tree: Tree, op_id: str, source_quote: str) -> Operation:
    def operation(op_type: OpType, target: Node, old_text: str, new_text: str) -> Operation:
        return Operation(
            op_id=op_id,
            op_type=op_type,
            target_path=target.path,
            source_quote=source_quote,
            old_text=old_text,
            new_text=new_text,
            new_headings=edit.new_headings,
            match_mode=MatchMode.ALL if edit.part == "all" else MatchMode.ONE,
        )

    target, part = _find(tree, edit)
    if part in ("", "all"):
        return operation(edit.op_type, target, edit.old_text, edit.new_text)
    if part == "before":
        return operation(
            OpType.REPLACE_TEXT, target, edit.old_text, f"{edit.new_text} {edit.old_text}"
        )
    if part == "table":
        tables = [child for child in target.children if child.kind == "table"]
        if len(tables) != 1:
            raise Unresolved(Reason.TARGET_MISSING, f"{target.path} has {len(tables)} tables")
        return operation(OpType.REPLACE_NODE, tables[0], "", edit.new_text)
    if part == "end" and edit.op_type is OpType.INSERT_AFTER:
        siblings = [child for child in target.children if child.kind in ("section", "clause")]
        if not siblings:
            raise Unresolved(Reason.TARGET_MISSING, f"{target.path} has nothing to follow")
        return operation(OpType.INSERT_AFTER, siblings[-1], "", edit.new_text)

    passage = _passage(target, part)
    if edit.op_type is OpType.INSERT_TEXT and not edit.old_text:
        return operation(OpType.INSERT_TEXT, target, passage, edit.new_text)
    if not edit.old_text:
        return operation(OpType.REPLACE_TEXT, target, passage, edit.new_text)
    # Only the end of the passage changes, for example its closing full stop.
    if not passage.endswith(edit.old_text):
        raise Unresolved(Reason.TEXT_NOT_FOUND, f"{part} doesn't end with {edit.old_text!r}")
    changed = passage.removesuffix(edit.old_text) + edit.new_text
    return operation(OpType.REPLACE_TEXT, target, passage, changed)


def _find(tree: Tree, edit: Edit) -> tuple[Node, str]:
    path = edit.target_path
    if path.startswith("def:"):
        matches = [node for node in tree.walk() if node.path.endswith(f"/{path}")]
        if len(matches) != 1:
            raise Unresolved(Reason.TARGET_MISSING, f"{len(matches)} definitions match {path}")
        return matches[0], edit.part
    node = tree.find(path)
    if node is not None:
        return node, edit.part
    # "Section 3.1(a)(i)" may be written inside the text of 3.1(a), without its own node.
    if not edit.part and edit.op_type in (OpType.REPLACE_NODE, OpType.DELETE_NODE):
        parent, _, label = path.rpartition("/")
        node = tree.find(parent)
        if node is not None and not label.startswith("def:"):
            return node, f"clause:{label}"
    raise Unresolved(Reason.TARGET_MISSING, f"There is no {path}")


def _passage(node: Node, part: str) -> str:
    kind, _, name = part.partition(":")
    if kind == "sentence":
        sentences = _sentences(node.text)
        index = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4, "last": -1}[name]
        if name == "last" and node.children:
            raise Unresolved(Reason.UNSUPPORTED, "The last sentence may be below a list")
        if index >= len(sentences):
            raise Unresolved(Reason.TEXT_NOT_FOUND, f"There is no {name} sentence")
        return sentences[index]
    if part == "end":
        if node.children:
            raise Unresolved(Reason.UNSUPPORTED, "The end of this section is below a list")
        return node.text
    if kind == "clause" and "/" not in name:
        return _inline_clause(node.text, name)
    raise Unresolved(Reason.UNSUPPORTED, f"Finding {part} isn't supported yet")


def _sentences(text: str) -> list[str]:
    ends = [match.end() for match in SENTENCE_END.finditer(text)]
    return [text[start:end].strip() for start, end in zip([0, *ends], [*ends, len(text)])]


def _inline_clause(text: str, label: str) -> str:
    """The words of "(ii) ..." in running text, up to the next label or the full stop."""

    def marks(name: str) -> list[int]:
        # Skip cross-references such as "Section 3.1(a)(ii)" and "clause (ii)".
        pattern = rf"(?<![\w)])(?<!clause )(?<!clauses )(?<!paragraph )\({name}\) "
        return [match.start() for match in re.finditer(pattern, text)]

    starts = marks(label)
    if len(starts) != 1:
        raise Unresolved(Reason.TEXT_NOT_UNIQUE, f"({label}) appears {len(starts)} times")
    rest = text[starts[0] :]
    following = [
        match.start()
        for match in re.finditer(r"(?<![\w)])\((\w+)\) ", rest)
        if any(
            readings(match[1]).get(style) == number + 1 for style, number in readings(label).items()
        )
    ]
    if following:
        return re.sub(r"\s*\b(?:and|or)$", "", rest[: following[0]].strip())
    if len(_sentences(rest)) != 1:
        raise Unresolved(Reason.UNSUPPORTED, f"It isn't clear where ({label}) ends")
    return rest.rstrip(".")
