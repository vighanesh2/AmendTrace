"""Read one instruction with the grammar. Anything it doesn't fully understand is refused."""

import re
from dataclasses import dataclass, replace
from pathlib import Path

from lark import Lark, LarkError, Token, Transformer

from ..engine.operations import OpType
from ..parser.numbering import ROMAN_NUMBERS
from ..parser.tree import definition_path
from .instructions import Instruction, Paragraph

PARSER = Lark(
    (Path(__file__).parent / "amendment.lark").read_text("utf-8"), parser="earley", lexer="dynamic"
)
# Phrases that never change what an instruction does.
FILLER = re.compile(
    r"\(but not [^()]*(?:\([^()]*\)[^()]*)*\)|"  # "(but not deleting subsections (a) through (h))"
    r"(?<!\()\b(?:the|an?)\b(?!\))|\b(?:hereby|contained therein|thereof|therein|thereto|thereunder|in (?:its|their) entirety|contained in"
    r"(?= the definition)|(?:of|to|in) the (?:Existing |Original )?(?:Credit|Loan) Agreement)\b",
    re.IGNORECASE,
)
ALPHABETICAL = re.compile(
    r",? ?\bin (?:the |their |its )?(?:respective )?(?:appropriate |proper |correct )*"
    r"alphabetical (?:order|sequence)(?: therein)?",
    re.IGNORECASE,
)
# These parts of an agreement are outside the section tree.
OUTSIDE_TREE = re.compile(
    r"\b(?:Schedules?|Exhibits?|Annex(?:es)?|cover page|table of contents|signature pages?)\b",
    re.IGNORECASE,
)
QUOTED = re.compile(r"“([^“”]*(?:“[^“”]*”[^“”]*)*)”")
TERM = re.compile(r"“\s*([^”]+?)\s*,?”")


@dataclass(frozen=True)
class Edit:
    """An edit as the amendment describes it, before looking at the agreement."""

    op_type: OpType
    target_path: str
    part: str = ""
    old_text: str = ""
    new_text: str = ""
    new_headings: tuple[str, ...] = ()


class NotUnderstood(Exception):
    """The grammar can't read this instruction, so it must go to the LLM or a person."""


def read_edits(instruction: Instruction) -> tuple[Edit, ...]:
    if OUTSIDE_TREE.search(QUOTED.sub("", instruction.text)):
        raise NotUnderstood("It changes a schedule, exhibit, cover page or other attachment")
    context = _context_target(instruction.context)
    text, quotes, body = _prepare(instruction)
    try:
        parsed = PARSER.parse(text)
    except LarkError as problem:
        raise NotUnderstood("The grammar doesn't cover this wording") from problem
    reader = _Reader(quotes, body, context)
    edits = reader.transform(parsed)
    if body and not reader.body_used:
        raise NotUnderstood("The new wording after the instruction would be ignored")
    return tuple(edits)


def _prepare(instruction: Instruction) -> tuple[str, list[str], tuple[Paragraph, ...]]:
    text = _strip_opening(instruction.text)
    body = instruction.body
    # "... the following: “New text.”" on one line is the same as new wording below.
    inline = re.search(r"(?:following[^“”:]*|therefor|place|follows):\s*(“.*”)[.,]?\s*$", text)
    if inline and not body:
        body = (Paragraph(inline[1], ()),)
        text = text[: inline.start(1)].rstrip()

    quotes: list[str] = []

    def hide(match: re.Match[str]) -> str:
        quotes.append(match[1].strip())
        return f" Q{len(quotes) - 1} "

    text = QUOTED.sub(hide, text)
    text = ALPHABETICAL.sub(" $ORDER ", text)
    text = " ".join(FILLER.sub(" ", text).split())
    return re.sub(r" ([:.,])", r"\1", text), quotes, body


def _strip_opening(text: str) -> str:
    """Drop numbering and a heading: "3. Amendment to Section 2.01(b). The first ..."."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"^(?:Section\s+)?\d{1,2}\.(?!\d)\s*|^\([A-Za-z]{1,4}\)\s*", "", text)
        text = re.sub(
            r"^Amendments? to (?:Section|Article|the definition)[^.]*(?:\.\d+[^.]*)?\.\s+(?=\S)",
            "",
            text,
        )
    return text


def _context_target(context: str) -> str:
    match = re.search(r"Section\s+(\d+\.\d+(?:\(\w+\))*)", context)
    return _section_path(match[1]) if match else ""


def _section_path(number: str) -> str:
    return "/".join(re.findall(r"\d+\.\d+|(?<=\()\w+(?=\))", number))


@dataclass(frozen=True)
class _Target:
    paths: tuple[str, ...]
    part: str = ""

    @property
    def path(self) -> str:
        if len(self.paths) != 1:
            raise NotUnderstood("The instruction names several places at once")
        return self.paths[0]


@dataclass(frozen=True)
class _Words:
    text: str
    everywhere: bool = False


class _Reader(Transformer[Token, list[Edit]]):
    def __init__(self, quotes: list[str], body: tuple[Paragraph, ...], context: str) -> None:
        super().__init__(visit_tokens=False)
        self.quoted = quotes
        self.body = body
        self.context = context
        self.body_used = False

    # Lark wraps errors raised inside a rule, so let ours through unchanged.
    def _call_userfunc(self, tree, new_children=None):  # type: ignore[no-untyped-def]
        function = getattr(self, tree.data, None)
        children = new_children if new_children is not None else tree.children
        return function(children) if function else self.__default__(tree.data, children, tree.meta)

    # Places

    def section(self, items):
        return _Target((_section_path(str(items[0])),))

    def article(self, items):
        return _Target((f"article-{str(items[0]).lower()}",))

    def same(self, _):
        return _Target(())

    def definition(self, items):
        terms = [self._quote(item).rstrip(",") for item in items[0].children]
        parent = _section_path(str(items[1])) if len(items) > 1 else self.context
        return _Target(tuple(definition_path(parent, term).lstrip("/") for term in terms))

    def ordinal_part(self, items):
        ordinal = str(items[0]).lower().replace("final", "last")
        return f"{str(items[1]).lower()}:{ordinal}"

    def table_part(self, _):
        return "table"

    def clause_part(self, items):
        return "clause:" + "/".join(re.findall(r"\w+", str(items[0])))

    def implied_target(self, items):
        return self.target([*items, _Target(())])

    def target(self, items):
        *parts, base = items
        if not parts:
            return base
        clauses = [part.removeprefix("clause:") for part in parts if part.startswith("clause:")]
        others = [part for part in parts if not part.startswith("clause:")]
        if len(others) > 1 or (others and clauses):
            raise NotUnderstood("The place is described in too many steps")
        if others:
            return replace(base, part=others[0])
        return replace(base, part="clause:" + "/".join(reversed(clauses)))

    # Wording

    def content(self, items):
        quoted = [item for item in items if item.type == "QUOTE"]
        if quoted:
            # "with “New Name.”" ends the sentence inside the quotation marks.
            return re.sub(r"(?<=\w)[.,]$", "", self._quote(quoted[0])), ()
        return self._body()

    def swap_tail(self, items):
        contents = [item for item in items if isinstance(item, tuple)]
        return contents[0] if contents else self._body()

    def words(self, items):
        return _Words(self._quote(items[0]), len(items) > 1)

    def listed_definitions(self, _):
        return "definitions"

    def period(self, items):
        target = items[0]
        return replace(target, part=target.part or "end"), _Words(".")

    def whole(self, items):
        return items[0]

    def place(self, items):
        return items[0]

    # Actions. Each returns a function that takes the target of the sentence.

    def swap(self, items):
        thing, new_text, headings = items[0], *items[-1]
        where = items[1] if len(items) == 3 else None

        def build(outer: _Target) -> list[Edit]:
            if thing == "definitions":
                return self._replace_definitions(self._place(outer, where), None)
            if isinstance(thing, tuple):
                if where:
                    raise NotUnderstood("The place is described twice")
                target, words = thing
                return [self._words_edit(self._inside(outer, target), words, new_text)]
            if isinstance(thing, _Words):
                return [self._words_edit(self._scope(outer, where), thing, new_text)]
            target = self._inside(self._place(outer, where), thing)
            is_definition = "def:" in target.paths[0] and not target.part
            if is_definition and (len(target.paths) > 1 or self.body_used):
                return self._replace_definitions(target, target.paths)
            if target.part:
                return [_part_edit(target, new_text, headings)]
            return [Edit(OpType.REPLACE_NODE, target.path, "", "", new_text, headings)]

        return build

    def delete(self, items):
        thing = items[0]
        where = items[1] if len(items) > 1 else None

        def build(outer: _Target) -> list[Edit]:
            if isinstance(thing, _Words):
                return [self._words_edit(self._scope(outer, where), thing, "")]
            if not isinstance(thing, _Target):
                raise NotUnderstood("It doesn't say clearly what to delete")
            target = self._inside(self._place(outer, where), thing)
            if target.part:
                return [_part_edit(target, "", ())]
            return [Edit(OpType.DELETE_NODE, path) for path in target.paths]

        return build

    def add_definitions(self, items):
        named = [
            item
            for tree in items[0].children
            if hasattr(tree, "children")
            for item in tree.children
        ]

        def build(outer: _Target) -> list[Edit]:
            found = self._body_definitions()
            terms = {self._quote(item).rstrip(",") for item in named}
            if terms and terms != set(found):
                raise NotUnderstood("The named definitions don't match the new wording")
            if outer.part or "def:" in outer.path:
                raise NotUnderstood("A definition can only be added to a section")
            return [
                Edit(OpType.ADD_DEFINITION, outer.path, "", "", text) for text in found.values()
            ]

        return build

    def new_node(self, items):
        return "after", next((item for item in items if isinstance(item, _Target)), None)

    def new_node_at_end(self, items):
        return "end", next(item for item in items if isinstance(item, _Target))

    def add_node(self, items):
        where, named = items[0]

        def build(outer: _Target) -> list[Edit]:
            target = self._inside(outer, named) if named else outer
            if where == "after" and named is not None:
                if target.part.startswith("clause:"):
                    path = f"{target.path}/{target.part.removeprefix('clause:')}"
                elif target.part:
                    raise NotUnderstood("A new section can't follow part of a sentence")
                else:
                    path = target.path
                text, headings = self._body()
                return [Edit(OpType.INSERT_AFTER, path, "", "", text, headings)]
            if target.part:
                raise NotUnderstood("A new section can't follow part of a sentence")
            return [
                Edit(OpType.INSERT_AFTER, target.path, "end", "", text)
                for text in self._body_clauses()
            ]

        return build

    def after_target(self, items):
        return "after", items[0], None

    def after_words(self, items):
        return "", items[1] if len(items) > 1 else None, _Words(self._quote(items[0]))

    def before_words(self, items):
        return "before", items[1] if len(items) > 1 else None, _Words(self._quote(items[0]))

    def at_end(self, items):
        return "end", items[0], None

    def insert(self, items):
        where, named, words = next(item for item in items if _is_position(item))
        content = next((item for item in items if not _is_position(item) and item != ":"), None)
        if isinstance(content, Token):
            content = None
        new_text = content[0] if content else self._body()[0]

        def build(outer: _Target) -> list[Edit]:
            if words is not None:
                scope = self._scope(outer, named)
                return [Edit(OpType.INSERT_TEXT, scope.path, where, words.text, new_text)]
            target = self._inside(outer, named)
            if where == "after" and not target.part:
                raise NotUnderstood("It adds text after a whole section")
            return [Edit(OpType.INSERT_TEXT, target.path, target.part, "", new_text)]

        return build

    def restate(self, items):
        thing = items[0]
        new_text, headings = self._body()

        def build(outer: _Target) -> list[Edit]:
            if not isinstance(thing, _Target):
                raise NotUnderstood("It doesn't say clearly what to restate")
            return self._restated(self._inside(outer, thing), new_text, headings)

        return build

    def retarget(self, items):
        target, action = items
        return lambda outer: action(self._inside(outer, target))

    def actions(self, items):
        return [item for item in items if callable(item)]

    # Sentences

    def amend(self, items):
        target, actions = items[0], items[-1]
        return [edit for action in actions for edit in action(target)]

    def item(self, items):
        if not self.context:
            raise NotUnderstood("It doesn't say which section it changes")
        return [edit for action in items[0] for edit in action(_Target((self.context,)))]

    def passive(self, items):
        target = items[0]
        if len(items) == 1:
            if target.part:
                return [_part_edit(target, "", ())]
            return [Edit(OpType.DELETE_NODE, path) for path in target.paths]
        return self._restated(target, *items[1])

    def passive_replace(self, items):
        return self._restated(items[0], *items[1])

    def passive_restate(self, items):
        return self._restated(items[0], *self._body())

    def start(self, items):
        edits = items[0]
        if not edits:
            raise NotUnderstood("No edit was found")
        return edits

    # Helpers

    def _quote(self, token: Token) -> str:
        return self.quoted[int(str(token)[1:])]

    def _inside(self, outer: _Target, inner: _Target) -> _Target:
        """Combine "Section 1.1 is amended by ..." with the place named after "by"."""
        if not inner.paths:  # "such section"
            if inner.part and outer.part and inner.part != outer.part:
                raise NotUnderstood("The place is described in too many steps")
            return replace(outer, part=inner.part or outer.part)
        if outer.paths and all("def:" in path and "/def:" not in path for path in inner.paths):
            return replace(inner, paths=tuple(f"{outer.path}/{path}" for path in inner.paths))
        if outer.paths and not outer.paths[0].startswith("article-"):
            section = outer.paths[0].split("/")[0]
            if any(path.split("/")[0] != section for path in inner.paths):
                raise NotUnderstood("It names two different sections")
        return inner

    def _place(self, outer: _Target, where: _Target | None) -> _Target:
        """The place named by "in ...", as in "the table in the definition of X"."""
        return self._inside(outer, where) if where else outer

    def _scope(self, outer: _Target, where: _Target | None) -> _Target:
        # The quoted words must be unique in the whole section, which is stricter than
        # searching only the sentence the instruction mentions.
        return _Target(self._inside(outer, where).paths if where else outer.paths)

    def _words_edit(self, target: _Target, words: _Words, new_text: str) -> Edit:
        part = "all" if words.everywhere else target.part
        return Edit(OpType.REPLACE_TEXT, target.path, part, words.text, new_text)

    def _restated(self, target: _Target, new_text: str, headings: tuple[str, ...]) -> list[Edit]:
        if target.part:
            return [_part_edit(target, new_text, headings)]
        if "def:" in target.paths[0]:
            return self._replace_definitions(target, target.paths)
        return [Edit(OpType.REPLACE_NODE, target.path, "", "", new_text, headings)]

    def _replace_definitions(self, outer: _Target, paths: tuple[str, ...] | None) -> list[Edit]:
        found = self._body_definitions()
        parent = outer.path if paths is None else paths[0].partition("/def:")[0]
        if paths is not None and paths[0].startswith("def:"):
            parent = ""
        new = {definition_path(parent, term).lstrip("/"): text for term, text in found.items()}
        if paths is not None and set(paths) != set(new):
            raise NotUnderstood("The named definitions don't match the new wording")
        return [Edit(OpType.REPLACE_NODE, path, "", "", text) for path, text in new.items()]

    def _body(self) -> tuple[str, tuple[str, ...]]:
        if not self.body:
            raise NotUnderstood("The new wording is missing")
        self.body_used = True
        text = clean_wording("\n".join(paragraph.text for paragraph in self.body))
        return text, tuple(heading for part in self.body for heading in part.headings)

    def _body_definitions(self) -> dict[str, str]:
        """Split the new wording into definitions, keyed by term."""
        if not self.body:
            raise NotUnderstood("The new definitions are missing")
        self.body_used = True
        groups: list[list[str]] = []
        for paragraph in self.body:
            if re.match(r"(?:\([A-Z]\)\s*)?[“‘]\s*[“‘]?[^”’]+[”’]", paragraph.text):
                groups.append([re.sub(r"^\([A-Z]\)\s*(?=[“‘])", "", paragraph.text)])
            elif groups:
                groups[-1].append(paragraph.text)
            else:
                raise NotUnderstood("The new wording doesn't start with a definition")
        result = {}
        for group in groups:
            text = clean_wording("\n".join(group))
            match = TERM.match(text)
            if match is None or match[1] in result:
                raise NotUnderstood("A new definition has no clear term")
            result[match[1]] = text
        return result

    def _body_clauses(self) -> list[str]:
        if not self.body:
            raise NotUnderstood("The new clauses are missing")
        self.body_used = True
        labels = [re.match(r"“?\s*\((\w+)\)", paragraph.text) for paragraph in self.body]
        if not all(labels):
            raise NotUnderstood("The new wording isn't a list of clauses")
        style = labels[0][1] in ROMAN_NUMBERS  # type: ignore[index]
        if any(label[1] in ROMAN_NUMBERS and not style for label in labels[1:]):  # type: ignore[index]
            raise NotUnderstood("The new clauses have clauses of their own")
        whole = clean_wording("\n".join(paragraph.text for paragraph in self.body))
        return whole.split("\n")


def _is_position(item: object) -> bool:
    return isinstance(item, tuple) and len(item) == 3


def _part_edit(target: _Target, new_text: str, headings: tuple[str, ...]) -> Edit:
    if target.part.startswith("clause:") and new_text:
        path = f"{target.path}/{target.part.removeprefix('clause:')}"
        return Edit(OpType.REPLACE_NODE, path, "", "", new_text, headings)
    return Edit(OpType.REPLACE_TEXT, target.path, target.part, "", new_text)


def clean_wording(text: str) -> str:
    """Remove the amendment's own quotation marks and turn ‘Term’ back into “Term”."""
    text = text.strip()
    text = re.sub(r"(?<=”)[.,;]$", "", text)
    if text.startswith("“"):
        depth = 0
        closes = len(text)
        for index, char in enumerate(text):
            depth += {"“": 1, "”": -1}.get(char, 0)
            if depth == 0:
                closes = index
                break
        if closes >= len(text) - 1:  # the first mark wraps the whole text
            text = text[1:].strip()
    if text.count("”") > text.count("“") and text.endswith("”"):
        text = text[:-1].strip()
    return re.sub(r"^‘\s*([^’]+?)\s*’", r"“\1”", text)
