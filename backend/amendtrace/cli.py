"""Command line entry point."""

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .collector.chain import fetch_chain, load_chain
from .collector.client import CollectorError, SecClient
from .collector.filings import list_files, list_filings
from .collector.store import FileStore
from .parser.blocks import decode, line_number
from .parser.tree import Node, parse_agreement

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

    args = parser.parse_args()
    load_dotenv(REPO_ROOT / ".env")
    try:
        if args.command == "tree":
            return print_tree(args.chain, args.path)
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


def print_tree(chain_path: Path, path: str | None) -> int:
    original = load_chain(chain_path).documents[0]
    store = FileStore(REPO_ROOT / "data")
    sha256 = store.find(original.url)
    if sha256 is None:
        raise CollectorError("Not downloaded yet. Run the fetch command first.")
    source = decode(store.path_for(sha256).read_bytes())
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
