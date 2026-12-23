"""Compare our result with a marked copy of the agreement filed by the parties."""

import re
from dataclasses import dataclass

from ..parser.tree import Node, Tree, parse_agreement

# This filing marks inserted words with a double underline and deleted words with a strike.
INSERTED = re.compile(r"<font[^>]*\b1pt double\b[^>]*>", re.IGNORECASE)
FONT_TAG = re.compile(r"<(/?)font\b[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class Difference:
    path: str
    ours: str | None
    theirs: str | None


def text_before_changes(source: str) -> Tree:
    """The agreement as it stood before the marked changes: keep struck words, drop inserted."""
    return parse_agreement(_drop_inserted(source))


def _drop_inserted(source: str) -> str:
    kept = []
    position = 0
    while match := INSERTED.search(source, position):
        kept.append(source[position : match.start()])
        # Inserted text can hold more font tags, so find the one that closes it.
        depth = 1
        position = match.end()
        while depth:
            tag = FONT_TAG.search(source, position)
            if tag is None:
                raise ValueError("A font tag is never closed")
            depth += -1 if tag[1] else 1
            position = tag.end()
    kept.append(source[position:])
    return "".join(kept)


def compare(ours: Tree, theirs: Tree) -> list[Difference]:
    left, right = _texts(ours), _texts(theirs)
    paths = list(left) + [path for path in right if path not in left]
    return [
        Difference(path, left.get(path), right.get(path))
        for path in paths
        if left.get(path) != right.get(path)
    ]


def _texts(tree: Tree) -> dict[str, str]:
    """The words of each section and each definition.

    Whole sections are compared because a page break can split the same words into different
    paragraphs. The cover, contents page and signatures are not terms, so they are left out.
    """
    texts: dict[str, list[str]] = {}

    def visit(node: Node, unit: str) -> None:
        if node.kind in ("article", "section", "definition"):
            unit = node.path
        label = f"({node.label})" if node.kind == "clause" else ""
        heading = f"{node.heading}." if node.heading else ""
        words = f"{label} {heading} {node.text}".split()
        texts.setdefault(unit, []).extend(words)
        for child in node.children:
            visit(child, unit)

    for root in tree.nodes:
        if root.kind not in ("front", "back"):
            visit(root, root.path)
    return {unit: " ".join(words) for unit, words in texts.items()}
