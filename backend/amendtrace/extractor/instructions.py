"""Split an amendment into instructions and the quoted text that belongs to each."""

import re
from dataclasses import dataclass

from ..parser.blocks import Block, read_blocks

# Words that show a sentence changes the agreement.
EDITS = re.compile(
    r"\b(?:(?:is|are|shall be|be)\s+(?:hereby\s+)?(?:further\s+)?"
    r"(?:amended|deleted|replaced|restated|modified|supplemented|increased|added|inserted)"
    r"|(?:deleting|adding|inserting|replacing|amending|restating|revising|substituting))\b",
    re.IGNORECASE,
)
SUBJECT = re.compile(
    r"\b(?:Sections?|definitions?|Articles?|Exhibits?|Schedules?|Annex(?:es)?|cover page"
    r"|table of contents|(?:Credit|Loan|Guaranty) Agreement|Commitments?)\b"
)
ITEM = re.compile(r"(?:Section\s+)?(?:\d{1,2}(?:\.\d{1,2})?\.|\([a-z]{1,4}\)|\([A-Z]\))\s*")
# The first part after the amendments. Nothing below it changes the agreement's text.
AFTER_AMENDMENTS = re.compile(
    r"(?:SECTION\s+|Section\s+)?\d{1,2}\.\s*(?:Conditions?|Effective|Representations?|Limited|"
    r"Ratif|Reaffirm|Acknowledg|Costs|Expenses|Miscellaneous|Governing|Counterparts|Entire|"
    r"Commitment Adj|Consent|No Other|Continuing|Reference)",
    re.IGNORECASE,
)
WAITS_FOR_TEXT = re.compile(
    r"(?::|\bfollowing(?: in its place)?|\btherefor|\bas follows)[.:]?\s*$", re.IGNORECASE
)
NEW_INSTRUCTION = re.compile(
    r"(?:\(\w+\)|\d+\.)\s*(?:The \w+ \w+ (?:of|to) )?(?:Section|Article|Exhibit|Schedule|The Credit)"
    r"[^“]{0,90}\b(?:is|are)\s+(?:hereby\s+)?(?:further\s+)?(?:amended|deleted|replaced)\b"
)
LEAD_IN = re.compile(r"\bamended (?:by|as follows)\s*:\s*$|\bas follows:\s*$", re.IGNORECASE)
QUOTES = {"“": 1, "”": -1}


@dataclass(frozen=True)
class Paragraph:
    text: str
    headings: tuple[str, ...]  # underlined openings, such as "Issuance Fee"
    is_table: bool = False


@dataclass(frozen=True)
class Instruction:
    text: str
    body: tuple[Paragraph, ...]  # the new wording that follows the instruction
    context: str = ""  # "Section 1.1 is amended by:" when this is one of its items


def read_instructions(source: str) -> list[Instruction]:
    return _group(_paragraphs(read_blocks(source)))


def _paragraphs(blocks: list[Block]) -> list[Paragraph]:
    result: list[Paragraph] = []
    for block in blocks:
        previous = result[-1] if result else None
        if (
            previous
            and block.after_page_break
            and not block.is_table
            and not previous.is_table
            and not re.search(r"[.:;,”][”]?$|; (?:and|or)$", previous.text)
        ):
            joined = f"{previous.text} {block.text}"
            result[-1] = Paragraph(joined, previous.headings)
        else:
            result.append(Paragraph(block.text, _headings(block), block.is_table))
    return result


def _headings(block: Block) -> tuple[str, ...]:
    """The underlined run at the start, after any quotation mark and number."""
    if block.is_table:
        return ()
    match = re.match(r"“?\s*(?:SECTION\s+[\d.]+|\(\w+\))?\.?\s*", block.text)
    start = end = match.end() if match else 0
    while end < len(block.text) and block.underlined[end]:
        end += 1
    heading = block.text[start:end].strip().rstrip(".")
    return (heading,) if heading and block.text[end - 1 : end + 1].find(".") >= 0 else ()


def _group(paragraphs: list[Paragraph]) -> list[Instruction]:
    result: list[Instruction] = []
    context = ""
    waiting = False  # the last instruction ends in a way that promises new wording
    depth = 0  # quotation marks still open in that wording
    body: list[Paragraph] = []

    follower: Paragraph | None = None  # the paragraph right after the last instruction
    for index, paragraph in enumerate(paragraphs):
        text = paragraph.text
        if result and not depth and AFTER_AMENDMENTS.match(text) and not _is_edit(text):
            break
        if result:
            quoted = re.match(r"(?:\([A-Za-z]\)\s*)?[“‘]", text) is not None
            opens = quoted and (waiting or bool(body) or paragraph is follower)
            starts_edit = _is_edit(text) and not opens
            # Some filings never close a quotation mark, so a clear new instruction ends it.
            unclosed = bool(NEW_INSTRUCTION.match(text))
            if not unclosed and (depth or opens or (waiting and not body and not starts_edit)):
                body.append(paragraph)
                depth = max(0, depth + _quote_balance(text))
                result[-1] = Instruction(result[-1].text, tuple(body), result[-1].context)
                continue
        waiting, body, depth = False, [], 0
        # Every item under "Section 1.1 is amended by:" counts, even in unfamiliar wording.
        # Missing an instruction silently is worse than sending an extra one to review.
        listed = bool(context and re.match(r"\((?:[ivx]+|[A-Z])\)", text))
        if not _is_edit(text) and not listed:
            continue
        if LEAD_IN.search(text) and not re.search(
            r"\b(?:deleting|replacing|restated)\b", text, re.IGNORECASE
        ):
            context = text
            continue
        if not re.match(r"\((?:[ivx]+|[A-Z])\)", text):
            context = ""
        result.append(Instruction(text, (), context))
        waiting = bool(WAITS_FOR_TEXT.search(text))
        follower = paragraphs[index + 1] if index + 1 < len(paragraphs) else None
    return result


def _is_edit(text: str) -> bool:
    if re.match(r"(?:WHEREAS|NOW,? THEREFORE|THIS )", text):
        return False
    outside = re.sub(r"“[^”]*”", "", text)
    return bool(EDITS.search(outside) and (SUBJECT.search(outside) or ITEM.match(text)))


def _quote_balance(text: str) -> int:
    return sum(QUOTES.get(char, 0) for char in text)
