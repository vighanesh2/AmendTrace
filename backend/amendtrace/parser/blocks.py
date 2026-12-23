"""Turn SEC exhibit HTML into clean text blocks that remember where they came from."""

import re
from bisect import bisect_right
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser

# Law firms print a document number such as "HOU:3319233.12" at the foot of each page.
DOCUMENT_NUMBER = re.compile(r"(?=\S*\d{5})[A-Z\d][\w:#./\\-]*")
BLOCK_TAGS = {"div", "p", "table", "tr", "td", "th", "li", "ul", "ol", "center", "body"} | {
    f"h{level}" for level in range(1, 7)
}
VOID_TAGS = {"br", "hr", "img", "meta", "link", "input", "col", "wbr"}
SKIPPED_TAGS = {"script", "style", "title"}
POINTS_PER_UNIT = {"pt": 1.0, "px": 0.75, "in": 72.0, "em": 12.0}
# The old Symbol font draws these characters as something else.
SYMBOL_FONT = {"³": "≥", "£": "≤"}
PAGE_NUMBER = re.compile(r"[-–]?\s*(\d{1,4}|[ivxlc]{1,7})\s*[-–]?")


@dataclass(frozen=True)
class Block:
    """One paragraph, or one whole table."""

    text: str
    offsets: tuple[int, ...]  # source position of each character in text
    underlined: tuple[bool, ...]
    margin: float
    indent: float
    is_table: bool
    after_page_break: bool

    @property
    def span(self) -> tuple[int, int]:
        return self.offsets[0], self.offsets[-1] + 1


@dataclass(frozen=True)
class _Char:
    value: str
    offset: int
    underlined: bool


def decode(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def read_blocks(source: str) -> list[Block]:
    reader = _Reader(source)
    reader.feed(source)
    reader.close()
    reader.finish()
    return reader.blocks


class _Reader(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[Block] = []
        self._line_starts = [0] + [match.end() for match in re.finditer("\n", source)]
        self._open: list[tuple[str, dict[str, str]]] = []
        self._chars: list[_Char] = []
        self._layout: dict[str, str] = {}
        self._table: list[_Char] = []
        self._in_body = False
        self._page_break = False

    # HTMLParser callbacks

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self._in_body = True
        if tag in BLOCK_TAGS or tag == "hr":
            self._end_paragraph()
        if tag == "hr":
            self._mark_page_break()
        elif tag == "br":
            self._add(" ")
        if tag not in VOID_TAGS:
            style = dict(attrs).get("style") or ""
            self._open.append((tag, _parse_style(style) | ({"u": "1"} if tag == "u" else {})))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in BLOCK_TAGS:
            self._end_paragraph()
        if tag == "td" or tag == "th":
            self._add_to_table("\t")
        elif tag == "tr":
            self._add_to_table("\n")
        for index in range(len(self._open) - 1, -1, -1):
            if self._open[index][0] == tag:
                del self._open[index:]
                break
        if tag == "table" and not self._in_table():
            self._end_table()

    def handle_data(self, data: str) -> None:
        start = self._position()
        for index, value in enumerate(data):
            self._add(value, start + index)

    def handle_entityref(self, name: str) -> None:
        self._add_reference(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._add_reference(f"&#{name};")

    def finish(self) -> None:
        self._end_paragraph()
        self._end_table()

    # Building blocks

    def _position(self) -> int:
        line, column = self.getpos()
        return self._line_starts[line - 1] + column

    def _in_table(self) -> bool:
        return any(tag == "table" for tag, _ in self._open)

    def _add_reference(self, reference: str) -> None:
        for value in unescape(reference):
            self._add(value)

    def _add(self, value: str, offset: int | None = None) -> None:
        if not self._in_body or any(tag in SKIPPED_TAGS for tag, _ in self._open):
            return
        if not self._chars or all(char.value.isspace() for char in self._chars):
            self._layout = next(
                (style for tag, style in reversed(self._open) if tag in BLOCK_TAGS), {}
            )
        underlined = any(
            "u" in style or "underline" in style.get("text-decoration", "")
            for _, style in self._open
        )
        if value in SYMBOL_FONT and any(
            style.get("font-family", "").strip("'\"") == "symbol" for _, style in self._open
        ):
            value = SYMBOL_FONT[value]
        self._chars.append(_Char(value, self._position() if offset is None else offset, underlined))

    def _add_to_table(self, separator: str) -> None:
        if self._in_table():
            self._table.append(_Char(separator, self._position(), False))

    def _end_paragraph(self) -> None:
        chars = _collapse_spaces(self._chars)
        self._chars = []
        if self._in_table():
            if chars:
                self._table += [*chars, _Char(" ", chars[-1].offset, False)]
        elif chars:
            self._append(chars, is_table=False)

    def _end_table(self) -> None:
        chars = _tidy_table(self._table)
        self._table = []
        self._layout = {}
        if chars:
            self._append(chars, is_table=True)

    def _append(self, chars: list[_Char], is_table: bool) -> None:
        self.blocks.append(
            Block(
                text="".join(char.value for char in chars),
                offsets=tuple(char.offset for char in chars),
                underlined=tuple(char.underlined for char in chars),
                margin=_points(self._layout.get("margin-left", "")),
                indent=_points(self._layout.get("text-indent", "")),
                is_table=is_table,
                after_page_break=self._page_break,
            )
        )
        self._page_break = False

    def _mark_page_break(self) -> None:
        # The page number and document number are the last things printed before a page break.
        for footer in (DOCUMENT_NUMBER, PAGE_NUMBER):
            if not self._page_break and self.blocks and footer.fullmatch(self.blocks[-1].text):
                self._page_break = self.blocks.pop().after_page_break
        self._page_break = True


def _collapse_spaces(chars: list[_Char]) -> list[_Char]:
    result: list[_Char] = []
    for char in chars:
        if char.value.isspace():
            if result and result[-1].value != " ":
                result.append(_Char(" ", char.offset, char.underlined))
        else:
            result.append(char)
    if result and result[-1].value == " ":
        result.pop()
    return result


def _tidy_table(chars: list[_Char]) -> list[_Char]:
    """Join cells with ' | ' and rows with a newline, dropping empty ones."""
    rows: list[list[_Char]] = []
    row: list[_Char] = []
    cell: list[_Char] = []

    def end_cell() -> None:
        content = _collapse_spaces(cell)
        cell.clear()
        if content:
            # Filings often put a closing "%" or ")" in a cell of its own.
            if row and content[0].value not in "%)":
                row.extend(_Char(value, content[0].offset, False) for value in " | ")
            row.extend(content)

    for char in chars:
        if char.value in "\t\n":
            end_cell()
            if char.value == "\n" and row:
                rows.append(row)
                row = []
        else:
            cell.append(char)
    end_cell()
    if row:
        rows.append(row)

    result: list[_Char] = []
    for content in rows:
        if result:
            result.append(_Char("\n", content[0].offset, False))
        result += content
    return result


def _parse_style(style: str) -> dict[str, str]:
    pairs = (part.split(":", 1) for part in style.split(";") if ":" in part)
    return {name.strip().lower(): value.strip().lower() for name, value in pairs}


def _points(value: str) -> float:
    match = re.fullmatch(r"(-?[\d.]+)\s*(pt|px|in|em)", value)
    return float(match[1]) * POINTS_PER_UNIT[match[2]] if match else 0.0


def line_number(source: str, offset: int) -> int:
    starts = [0] + [match.end() for match in re.finditer("\n", source)]
    return bisect_right(starts, offset)
