"""The typed edits an amendment can make."""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any


class OpType(StrEnum):
    REPLACE_TEXT = "REPLACE_TEXT"  # swap old_text for new_text, or delete it
    INSERT_TEXT = "INSERT_TEXT"  # add new_text after old_text, or at the end
    REPLACE_NODE = "REPLACE_NODE"  # rewrite a whole section, definition, clause or table
    INSERT_AFTER = "INSERT_AFTER"  # add a new section or clause after the target
    ADD_DEFINITION = "ADD_DEFINITION"  # add a definition in alphabetical order
    DELETE_NODE = "DELETE_NODE"


class MatchMode(StrEnum):
    ONE = "one"
    ALL = "all"  # only when the amendment says "each place it appears"


class Reason(StrEnum):
    TARGET_MISSING = "TARGET_MISSING"
    TEXT_NOT_FOUND = "TEXT_NOT_FOUND"
    TEXT_NOT_UNIQUE = "TEXT_NOT_UNIQUE"
    ALREADY_EXISTS = "ALREADY_EXISTS"
    UNSUPPORTED = "UNSUPPORTED"  # the instruction can't be read with certainty
    INVALID_TEXT = "INVALID_TEXT"  # new_text can't become the node the operation asks for


@dataclass(frozen=True)
class Operation:
    op_id: str
    op_type: OpType
    target_path: str
    source_quote: str
    old_text: str = ""
    new_text: str = ""
    new_headings: tuple[str, ...] = ()
    match_mode: MatchMode = MatchMode.ONE

    @classmethod
    def from_dict(cls, op_id: str, raw: dict[str, Any]) -> "Operation":
        return cls(
            op_id=op_id,
            op_type=OpType(raw["op_type"]),
            target_path=raw["target_path"],
            source_quote=raw["source_quote"],
            old_text=raw.get("old_text", ""),
            new_text=raw.get("new_text", ""),
            new_headings=tuple(raw.get("new_headings", ())),
            match_mode=MatchMode(raw.get("match_mode", "one")),
        )


def load_operations(path: Path) -> dict[int, tuple[Operation, ...]]:
    """Read hand-written operations, grouped by amendment number."""
    raw = json.loads(path.read_text("utf-8"))
    return {
        int(number): tuple(
            Operation.from_dict(f"a{number}-{ordinal}", entry)
            for ordinal, entry in enumerate(entries, start=1)
        )
        for number, entries in raw["amendments"].items()
    }
