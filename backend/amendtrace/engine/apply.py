"""Apply operations to a section tree.

This is a pure function: no network, no database, and the input tree is never changed.
Only edited nodes and their parents are copied, so earlier versions stay readable.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..parser.tree import Node, Tree, parse_fragment
from .operations import MatchMode, Operation, OpType, Reason

Nodes = tuple[Node, ...]


@dataclass(frozen=True)
class Failure:
    operation: Operation
    reason: Reason
    detail: str


@dataclass(frozen=True)
class Result:
    tree: Tree
    applied: tuple[Operation, ...]
    failed: tuple[Failure, ...]


class _Rejected(Exception):
    def __init__(self, reason: Reason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def apply(tree: Tree, operations: tuple[Operation, ...]) -> Result:
    """Apply each operation in order. One that can't be applied is reported, never guessed."""
    applied: list[Operation] = []
    failed: list[Failure] = []
    for operation in operations:
        try:
            tree = _HANDLERS[operation.op_type](tree, operation)
            applied.append(operation)
        except _Rejected as problem:
            failed.append(Failure(operation, problem.reason, problem.detail))
    return Result(tree, tuple(applied), tuple(failed))


def _replace_text(tree: Tree, operation: Operation) -> Tree:
    new_text = _squeeze(operation.new_text)

    def edit(match: re.Match[str]) -> str:
        return new_text

    return _edit_matches(tree, operation, edit)


def _insert_text(tree: Tree, operation: Operation) -> Tree:
    new_text = _squeeze(operation.new_text)
    if not new_text:
        raise _Rejected(Reason.INVALID_TEXT, "There is no text to insert")
    if operation.old_text:

        def insert(match: re.Match[str]) -> str:
            # Inserting a full sentence before a full stop must not leave two of them.
            ends_twice = new_text.endswith(".") and match.string.startswith(".", match.end())
            return _join(match[0], new_text[:-1] if ends_twice else new_text)

        return _edit_matches(tree, operation, insert)

    target = _target(tree, operation)
    if not target.children:
        return _swap(tree, target, (_edited(target, operation, _join(target.text, new_text)),))
    # The section ends with a list, so its closing text is a paragraph of its own.
    number = 1 + sum(child.kind in ("paragraph", "table") for child in target.children)
    closing = Node(
        node_id=operation.op_id,
        path=f"{target.path}/p{number}",
        kind="paragraph",
        label="",
        heading="",
        text=new_text,
        spans=(),
        changed_by=(operation.op_id,),
    )
    return _swap(tree, target, (replace(target, children=(*target.children, closing)),))


def _replace_node(tree: Tree, operation: Operation) -> Tree:
    target = _target(tree, operation)
    changed_by = (*target.changed_by, operation.op_id)
    if target.kind in ("paragraph", "table"):
        text = operation.new_text.strip()
        if not text:
            raise _Rejected(Reason.INVALID_TEXT, "The new text is empty")
        return _swap(tree, target, (replace(target, text=text, spans=(), changed_by=changed_by),))
    if target.kind not in ("section", "definition", "clause"):
        raise _Rejected(Reason.INVALID_TEXT, f"A whole {target.kind} can't be replaced")

    new = _parse_new(operation, _parent_path(target))
    if new.path != target.path:
        raise _Rejected(Reason.INVALID_TEXT, f"The new text is for {new.path}, not {target.path}")
    # A clause that survives the rewrite keeps its id and its history.
    known = {node.path: node for node in target.walk()}
    return _swap(tree, target, (_stamp(new, operation, known),))


def _insert_after(tree: Tree, operation: Operation) -> Tree:
    target = _target(tree, operation)
    new = _parse_new(operation, _parent_path(target))
    if new.kind != target.kind:
        raise _Rejected(Reason.INVALID_TEXT, f"A {new.kind} can't follow a {target.kind}")
    _require_new(tree, new)
    return _swap(tree, target, (target, _stamp(new, operation, {})))


def _add_definition(tree: Tree, operation: Operation) -> Tree:
    section = _target(tree, operation)
    new = _parse_new(operation, section.path)
    if new.kind != "definition":
        raise _Rejected(Reason.INVALID_TEXT, "The new text is not a definition")
    _require_new(tree, new)
    position = next(
        (
            index
            for index, child in enumerate(section.children)
            if child.kind == "definition" and _sort_key(child.label) > _sort_key(new.label)
        ),
        len(section.children),
    )
    children = list(section.children)
    children.insert(position, _stamp(new, operation, {}))
    return _swap(tree, section, (replace(section, children=tuple(children)),))


def _delete_node(tree: Tree, operation: Operation) -> Tree:
    # Later labels stay as they are. An amendment that renumbers says so itself.
    return _swap(tree, _target(tree, operation), ())


_HANDLERS: dict[OpType, Callable[[Tree, Operation], Tree]] = {
    OpType.REPLACE_TEXT: _replace_text,
    OpType.INSERT_TEXT: _insert_text,
    OpType.REPLACE_NODE: _replace_node,
    OpType.INSERT_AFTER: _insert_after,
    OpType.ADD_DEFINITION: _add_definition,
    OpType.DELETE_NODE: _delete_node,
}


def _target(tree: Tree, operation: Operation) -> Node:
    node = tree.find(operation.target_path)
    if node is None:
        raise _Rejected(Reason.TARGET_MISSING, f"There is no {operation.target_path}")
    return node


def _edit_matches(tree: Tree, operation: Operation, edit: Callable[[re.Match[str]], str]) -> Tree:
    """Edit old_text in the target or anything below it."""
    target = _target(tree, operation)
    old_text = _squeeze(operation.old_text)
    if not old_text:
        raise _Rejected(Reason.TEXT_NOT_FOUND, "The operation doesn't say which text to change")
    whole, loose = _patterns(old_text)
    hits = {node.node_id: len(whole.findall(node.text)) for node in target.walk()}
    count = sum(hits.values())
    if count == 0:
        raise _Rejected(Reason.TEXT_NOT_FOUND, f"{old_text!r} is not in {target.path}")
    if operation.match_mode is MatchMode.ONE and count > 1:
        raise _Rejected(Reason.TEXT_NOT_UNIQUE, f"{old_text!r} appears {count} times")
    if operation.match_mode is MatchMode.ALL:
        inside = sum(len(loose.findall(node.text)) for node in target.walk()) - count
        if inside:
            raise _Rejected(
                Reason.TEXT_NOT_UNIQUE, f"{old_text!r} is also part of {inside} longer words"
            )

    for node in target.walk():
        if hits[node.node_id]:
            # Deleting a word leaves the spaces on both sides of it.
            text = re.sub(r" {2,}", " ", whole.sub(edit, node.text)).strip()
            tree = _swap(tree, node, (_edited(node, operation, text),))
    return tree


def _patterns(old_text: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Match old_text as whole words, so $50,000 is not found inside $50,000,000."""
    loose = re.escape(old_text)
    before = r"(?<![A-Za-z0-9])(?<!\d[.,])" if old_text[0].isalnum() else ""
    after = r"(?![A-Za-z0-9])(?![.,]\d)" if old_text[-1].isalnum() else ""
    return re.compile(before + loose + after), re.compile(loose)


def _parse_new(operation: Operation, parent_path: str) -> Node:
    try:
        return parse_fragment(operation.new_text, operation.new_headings, parent_path)
    except ValueError as problem:
        raise _Rejected(Reason.INVALID_TEXT, str(problem)) from problem


def _require_new(tree: Tree, node: Node) -> None:
    if tree.find(node.path) is not None:
        raise _Rejected(Reason.ALREADY_EXISTS, f"{node.path} already exists")


def _stamp(node: Node, operation: Operation, known: dict[str, Node]) -> Node:
    """Give new nodes permanent ids and record the operation that wrote them."""
    counter = 0

    def visit(current: Node) -> Node:
        nonlocal counter
        counter += 1
        earlier = known.get(current.path)
        return replace(
            current,
            node_id=earlier.node_id if earlier else f"{operation.op_id}-{counter}",
            spans=(),
            changed_by=(*(earlier.changed_by if earlier else ()), operation.op_id),
            children=tuple(visit(child) for child in current.children),
        )

    return visit(node)


def _edited(node: Node, operation: Operation, text: str) -> Node:
    return replace(node, text=text, changed_by=(*node.changed_by, operation.op_id))


def _swap(tree: Tree, target: Node, new: Nodes) -> Tree:
    """Put new nodes where the target was, copying only the target's parents."""

    def visit(nodes: Nodes) -> Nodes:
        for index, node in enumerate(nodes):
            if node.node_id == target.node_id:
                return (*nodes[:index], *new, *nodes[index + 1 :])
            children = visit(node.children)
            if children is not node.children:
                return (*nodes[:index], replace(node, children=children), *nodes[index + 1 :])
        return nodes

    return replace(tree, nodes=visit(tree.nodes))


def _parent_path(node: Node) -> str:
    return node.path.rpartition("/")[0]


def _sort_key(term: str) -> str:
    return re.sub(r"[^a-z0-9]", "", term.lower())


def _squeeze(text: str) -> str:
    return " ".join(text.split())


def _join(before: str, after: str) -> str:
    return before + after if after[0] in ",.;:)" else f"{before} {after}"
