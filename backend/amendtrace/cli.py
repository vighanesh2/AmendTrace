"""Command line entry point."""

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .collector.chain import Document, fetch_chain, load_chain
from .collector.client import CollectorError, SecClient
from .collector.filings import list_files, list_filings
from .collector.store import FileStore
from .engine.apply import apply
from .engine.operations import load_operations
from .evaluation.marked_copy import compare, text_before_changes
from .evaluation.score import score
from .extractor.resolve import apply_amendment
from .parser.blocks import decode, line_number
from .parser.tree import Node, Tree, parse_agreement

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(prog="amendtrace")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch", help="download an agreement and its amendments")
    fetch.add_argument("chain", type=Path)

    filings = commands.add_parser("filings", help="list a company's filings")
    filings.add_argument("cik")
    filings.add_argument("--form", help="for example 8-K")

    files = commands.add_parser("files", help="list the documents in one filing")
    files.add_argument("cik")
    files.add_argument("accession")

    tree = commands.add_parser("tree", help="print the section tree of a downloaded agreement")
    tree.add_argument("chain", type=Path)
    tree.add_argument("path", nargs="?", help="show one section in full, for example 2.2/b")

    history = commands.add_parser("history", help="show how one section changed over time")
    history.add_argument("chain", type=Path)
    history.add_argument("path", help="for example 1.1/def:maturity-date")

    check = commands.add_parser("check", help="compare our result with the filed reference copy")
    check.add_argument("chain", type=Path)
    check.add_argument("--hand", action="store_true", help="use the hand-written operations")

    extract = commands.add_parser("extract", help="read the amendments and list every edit")
    extract.add_argument("chain", type=Path)

    grade = commands.add_parser("score", help="score the extractor against hand-made labels")
    grade.add_argument("split", choices=("dev", "test"))

    args = parser.parse_args()
    load_dotenv(REPO_ROOT / ".env")
    try:
        if args.command == "tree":
            return print_tree(args.chain, args.path)
        if args.command == "history":
            return print_history(args.chain, args.path)
        if args.command == "check":
            return print_check(args.chain, args.hand)
        if args.command == "extract":
            return print_extraction(args.chain)
        if args.command == "score":
            return print_score(args.split)
        client = SecClient(os.environ.get("SEC_USER_AGENT", ""))
        if args.command == "fetch":
            results = fetch_chain(load_chain(args.chain), client, FileStore(REPO_ROOT / "data"))
            for item in results:
                state = "downloaded" if item.downloaded else "unchanged"
                document = item.document
                label = "ref" if document.sequence_no is None else document.sequence_no
                print(f"{label:<3}  {document.effective_date}  {item.sha256[:12]}  {state}")
            print(f"{sum(item.downloaded for item in results)} new files")
        elif args.command == "filings":
            for filing in list_filings(client, args.cik, args.form):
                print(f"{filing.filed}  {filing.form:10}  {filing.accession}  {filing.description}")
        else:
            print("\n".join(list_files(client, args.cik, args.accession)))
    except CollectorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def read_document(document: Document) -> str:
    store = FileStore(REPO_ROOT / "data")
    sha256 = store.find(document.url)
    if sha256 is None:
        raise CollectorError("Not downloaded yet. Run the fetch command first.")
    return decode(store.path_for(sha256).read_bytes())


def build_versions(chain_path: Path) -> list[Tree]:
    """Read and apply each amendment. Version 0 is the original."""
    chain = load_chain(chain_path)
    versions = [parse_agreement(read_document(chain.documents[0]))]
    for number, document in enumerate(chain.documents[1:], start=1):
        result = apply_amendment(read_document(document), versions[-1], number)
        for item in result.review:
            print(f"review: amendment {number} {item.reason}: {item.detail}", file=sys.stderr)
        versions.append(result.tree)
    return versions


def build_versions_by_hand(chain_path: Path) -> list[Tree]:
    """The same, from operations a person wrote. This tests the engine on its own."""
    chain = load_chain(chain_path)
    operations = load_operations(REPO_ROOT / "eval" / chain_path.stem / "operations.json")
    versions = [parse_agreement(read_document(chain.documents[0]))]
    for document in chain.documents[1:]:
        assert document.sequence_no is not None
        result = apply(versions[-1], operations.get(document.sequence_no, ()))
        for failure in result.failed:
            operation = failure.operation
            print(f"review: {operation.op_id} {failure.reason}: {failure.detail}", file=sys.stderr)
        versions.append(result.tree)
    return versions


def print_history(chain_path: Path, path: str) -> int:
    chain = load_chain(chain_path)
    previous: str | None = None
    found = False
    for document, tree in zip(chain.documents, build_versions(chain_path), strict=True):
        node = tree.find(path)
        text = "\n".join(part.text for part in node.walk() if part.text) if node else None
        if text != previous:
            name = f"Amendment {document.sequence_no}" if document.sequence_no else "Original"
            print(f"{document.effective_date}  {name}\n{text or '(not in the agreement)'}\n")
        previous = text
        found = found or node is not None
    if not found:
        raise CollectorError(f"No section at {path}")
    return 0


def print_extraction(chain_path: Path) -> int:
    chain = load_chain(chain_path)
    tree = parse_agreement(read_document(chain.documents[0]))
    for number, document in enumerate(chain.documents[1:], start=1):
        result = apply_amendment(read_document(document), tree, number)
        tree = result.tree
        print(f"Amendment {number}: {len(result.accepted)} edits, {len(result.review)} to review")
        for operation in result.accepted:
            print(f"  {operation.op_id:<6} {operation.op_type:<15} {operation.target_path}")
        for item in result.review:
            print(f"  review {item.reason}: {item.detail}\n         {item.instruction[:110]}")
    return 0


def print_score(split: str) -> int:
    result = score(REPO_ROOT / "eval" / "cases" / f"{split}.json", REPO_ROOT / "eval" / "documents")
    print(f"precision  {result.precision:.0%}  ({result.correct} of {result.accepted} accepted)")
    print(f"recall     {result.recall:.0%}  ({result.correct} of {result.expected} labelled)")
    print(f"refused    {len(result.refused)} instructions, sent to review")
    print(f"overlooked {len(result.overlooked)} instructions, not even sent to review")
    if split == "test":
        print("Details are hidden so the rules can't be fitted to the test documents.")
        return 0
    for document, instruction in result.overlooked:
        print(f"overlooked  {document}  {instruction[:100]}")
    for document, key in result.wrong:
        print(f"wrong   {document}  {' '.join(key[:3])}")
    for document, key in result.missed:
        print(f"missed  {document}  {' '.join(key[:3])}")
    return 0


def print_check(chain_path: Path, by_hand: bool) -> int:
    reference = load_chain(chain_path).reference
    if reference is None:
        raise CollectorError("This chain has no reference copy")
    expected = text_before_changes(read_document(reference))
    build = build_versions_by_hand if by_hand else build_versions
    for number, tree in enumerate(build(chain_path)):
        differences = compare(tree, expected)
        print(f"after amendment {number}: {len(differences)} sections or definitions differ")
    for difference in differences:
        print(f"\n{difference.path}\n  ours:   {difference.ours}\n  theirs: {difference.theirs}")
    return 0


def print_tree(chain_path: Path, path: str | None) -> int:
    source = read_document(load_chain(chain_path).documents[0])
    tree = parse_agreement(source)

    if path is not None:
        node = tree.find(path)
        if node is None:
            raise CollectorError(f"No section at {path}")
        print(f"{node.path}  (source line {line_number(source, node.spans[0][0])})\n")
        for part in node.walk():
            title = f"{part.heading}. " if part.heading else ""
            print(f"[{part.path}] {title}{part.text}\n")
        return 0

    def show(node: Node, depth: int) -> None:
        summary = node.heading or node.text.replace("\n", " / ")
        print(f"{'  ' * depth}{node.path}  {summary[:70]}")
        for child in node.children:
            show(child, depth + 1)

    for root in tree.nodes:
        if root.kind in ("front", "back"):
            print(f"{root.path}  ({len(root.children)} blocks, not sections)")
        else:
            show(root, 0)
    for warning in tree.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
