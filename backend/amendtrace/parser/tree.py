"""Build the section tree of an agreement."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from .blocks import Block, read_blocks
from .numbering import Style, readings

# Headings are in capitals. "Section 2.1" at the start of a line is a cross-reference.
ARTICLE = re.compile(r"ARTICLE\s+([IVXLC]+|\d+)\b[.:]?\s*")
SECTION = re.compile(r"SECTION\s+(\d+\.\d+)\b\.?\s*")
CLAUSE = re.compile(r"\(([A-Za-z]{1,5}|\d{1,2})\)\s*")
DEFINITION = re.compile(r"“\s*([^”]+?)\s*”")
END_OF_BODY = re.compile(r"\[?signature pages?\b|IN WITNESS WHEREOF", re.IGNORECASE)


@dataclass(frozen=True)
class Node:
    node_id: str
    path: str
    kind: str  # front, article, section, definition, clause, paragraph, table, back
    label: str
    heading: str
    text: str
    spans: tuple[tuple[int, int], ...]  # source positions, split where a page break was
    children: tuple["Node", ...] = ()

    def walk(self) -> Iterator["Node"]:
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass(frozen=True)
class Tree:
    nodes: tuple[Node, ...]
    warnings: tuple[str, ...]

    def walk(self) -> Iterator[Node]:
        for node in self.nodes:
            yield from node.walk()

    def find(self, path: str) -> Node | None:
        return next((node for node in self.walk() if node.path == path), None)


@dataclass
class _Draft:
    kind: str
    label: str
    path: str
    text: str = ""
    heading: str = ""
    margin: float = 0.0  # in points
    readings: dict[Style, int] = field(default_factory=dict)
    spans: list[tuple[int, int]] = field(default_factory=list)
    children: list["_Draft"] = field(default_factory=list)

    def freeze(self) -> Node:
        start = self.spans[0][0] if self.spans else 0
        return Node(
            node_id=f"d0-{start}",
            path=self.path,
            kind=self.kind,
            label=self.label,
            heading=self.heading,
            text=self.text,
            spans=tuple(self.spans),
            children=tuple(child.freeze() for child in self.children),
        )


def parse_agreement(source: str) -> Tree:
    return _Builder().build(read_blocks(source))


class _Builder:
    def __init__(self) -> None:
        self.roots: list[_Draft] = []
        self.open: list[_Draft] = []  # from the current article or section down
        self.current: _Draft | None = None  # where unnumbered text goes
        self.last: _Draft | None = None  # where a page-broken sentence would continue
        self.warnings: list[str] = []
        self.in_definitions = False

    def build(self, blocks: list[Block]) -> Tree:
        start, end = _body_range(blocks)
        self._add_plain("front", blocks[:start])
        for block in blocks[start:end]:
            self._add(block)
        self._add_plain("back", blocks[end:])
        self._check_paths()
        return Tree(tuple(root.freeze() for root in self.roots), tuple(self.warnings))

    def _add_plain(self, name: str, blocks: list[Block]) -> None:
        if not blocks:
            return
        root = _Draft(kind=name, label="", path=name)
        self.roots.append(root)
        self.open = [root]
        for block in blocks:
            self._add_child(root, "table" if block.is_table else "paragraph", block)

    def _add(self, block: Block) -> None:
        if block.is_table:
            assert self.current is not None
            self._add_child(self.current, "table", block)
        elif match := ARTICLE.match(block.text):
            self._add_article(block, match)
        elif match := SECTION.match(block.text):
            self._add_section(block, match)
        elif self._continues_sentence(block):
            self._extend_last(block)
        elif (
            self.open[-1].kind == "article"
            and not self.open[-1].heading
            and block.text == block.text.upper()
        ):
            article = self.open[-1]
            article.heading = block.text
            article.spans.append(block.span)
        elif self.in_definitions and (match := DEFINITION.match(block.text)):
            self._add_definition(block, match)
        elif match := CLAUSE.match(block.text):
            self._add_clause(block, match)
        else:
            self._add_paragraph(block)

    def _add_article(self, block: Block, match: re.Match[str]) -> None:
        article = _Draft("article", match[1], f"article-{match[1].lower()}")
        article.heading = block.text[match.end() :]
        article.spans.append(block.span)
        self.roots.append(article)
        self.open = [article]
        self.current = article
        self.last = None
        self.in_definitions = False

    def _add_section(self, block: Block, match: re.Match[str]) -> None:
        section = _Draft("section", match[1], match[1])
        self._fill(section, block, match.end())
        if self.open and self.open[0].kind == "article":
            self.open[0].children.append(section)
            self.open = [self.open[0], section]
        else:
            self.roots.append(section)
            self.open = [section]
        self.current = section
        self.in_definitions = section.heading.lower() == "definitions"

    def _add_definition(self, block: Block, match: re.Match[str]) -> None:
        while self.open[-1].kind != "section":
            self.open.pop()
        slug = re.sub(r"[^a-z0-9]+", "-", match[1].lower().replace("’", "")).strip("-")
        definition = _Draft("definition", match[1], f"{self.open[-1].path}/def:{slug}")
        definition.text = block.text
        definition.margin = block.margin
        definition.spans.append(block.span)
        self._attach(definition)

    def _add_clause(self, block: Block, match: re.Match[str]) -> None:
        label = match[1]
        options = readings(label)
        place = self._place_clause(options, block.margin)
        if place is None:
            self.warnings.append(f"({label}) does not follow the numbering: {block.text[:70]!r}")
            self._add_paragraph(block)
            return
        depth, style = place
        del self.open[depth:]
        clause = _Draft("clause", label, f"{self.open[-1].path}/{label}")
        clause.readings = {style: options[style]}
        self._fill(clause, block, match.end())
        self._attach(clause)

    def _place_clause(self, options: dict[Style, int], margin: float) -> tuple[int, Style] | None:
        """Pick the list this label belongs to: numbering first, then indentation."""
        places: list[tuple[int, Style]] = []
        for depth, node in enumerate(self.open):
            for style, number in options.items():
                if node.readings.get(style) == number - 1:
                    places.append((depth, style))
        used = {style for node in self.open for style in node.readings}
        for style, number in options.items():
            if number == 1 and style not in used:
                places.append((len(self.open), style))
        if len(places) <= 1:
            return places[0] if places else None

        def misfit(place: tuple[int, Style]) -> tuple[float, int]:
            depth, _ = place
            continues = depth < len(self.open)
            expected = self.open[depth if continues else -1].margin
            if continues:
                return abs(margin - expected), 0
            # A new list is normally indented further than its parent.
            return (0.0 if margin > expected else 1.0), 1

        return min(places, key=misfit)

    def _add_paragraph(self, block: Block) -> None:
        # The list stays open: "(a) ...", a closing sentence, then "(b) ..." is common.
        self._add_child(self._paragraph_parent(block), "paragraph", block)

    def _paragraph_parent(self, block: Block) -> _Draft:
        assert self.current is not None
        if self.current.kind == "clause":
            # Unnumbered text after a definition's list applies to the whole definition.
            for node in self.open:
                if node.kind == "definition" and node.margin == block.margin:
                    return node
        if self.current.kind != "clause" or block.indent != 0 or self.last is not self.current:
            return self.current
        # Flush-left text right after a list item closes the list, so it belongs higher up.
        depth = next(i for i, node in enumerate(self.open) if node is self.current)
        parent = self.open[depth - 1]
        if block.text[0].islower():
            return parent
        while depth > 1 and self.open[depth - 1].margin > block.margin:
            depth -= 1
        return self.open[depth - 1]

    def _add_child(self, parent: _Draft, kind: str, block: Block) -> None:
        number = 1 + sum(child.kind in ("paragraph", "table") for child in parent.children)
        child = _Draft(kind, "", f"{parent.path}/p{number}", block.text)
        child.margin = block.margin
        child.spans.append(block.span)
        parent.children.append(child)
        self.current = parent
        self.last = child

    def _attach(self, draft: _Draft) -> None:
        self.open[-1].children.append(draft)
        self.open.append(draft)
        self.current = draft
        self.last = draft

    def _fill(self, draft: _Draft, block: Block, start: int) -> None:
        end = start
        while end < len(block.text) and block.underlined[end]:
            end += 1
        # An underlined opening is a heading only if a full stop closes it.
        rest = block.text[end:]
        if end > start and rest.lstrip().startswith("."):
            draft.heading = block.text[start:end].strip()
            draft.text = rest.lstrip()[1:].strip()
        elif end > start and block.text[start:end].rstrip().endswith("."):
            draft.heading = block.text[start:end].strip().rstrip(".")
            draft.text = rest.strip()
        else:
            draft.text = block.text[start:]
        draft.margin = block.margin
        draft.spans.append(block.span)
        self.last = draft

    def _continues_sentence(self, block: Block) -> bool:
        if not block.after_page_break or block.indent != 0 or self.last is None:
            return False
        if self.last.kind == "table":
            return False
        ending = self.last.text.rstrip("”)")[-1:]
        if ending not in (".", ";", ":"):
            return True
        if block.margin != self.last.margin:
            return False
        joined = ending == "."
        decision = "Joined to the text before it" if joined else "Kept separate"
        self.warnings.append(f"Unclear page break. {decision}: {block.text[:70]!r}")
        return joined

    def _extend_last(self, block: Block) -> None:
        assert self.last is not None
        self.last.text = f"{self.last.text} {block.text}".strip()
        self.last.spans.append(block.span)

    def _check_paths(self) -> None:
        seen: set[str] = set()
        stack = list(self.roots)
        while stack:
            draft = stack.pop()
            if draft.path in seen:
                raise ValueError(f"Two nodes share the path {draft.path}")
            seen.add(draft.path)
            stack += draft.children


def _body_range(blocks: list[Block]) -> tuple[int, int]:
    """Skip the cover and contents page, and stop at the signatures."""
    sections = [
        index
        for index, block in enumerate(blocks)
        if not block.is_table and SECTION.match(block.text)
    ]
    if not sections:
        raise ValueError("No numbered sections found")
    first_number = SECTION.match(blocks[sections[0]].text)[1]  # type: ignore[index]
    # A contents page made of plain paragraphs repeats the first section number.
    start = [i for i in sections if SECTION.match(blocks[i].text)[1] == first_number][-1]  # type: ignore[index]
    for index in range(start - 1, max(start - 4, -1), -1):
        if ARTICLE.match(blocks[index].text) and not blocks[index].is_table:
            start = index
            break
    end = next(
        (i for i in range(sections[-1], len(blocks)) if END_OF_BODY.match(blocks[i].text)),
        len(blocks),
    )
    return start, end
