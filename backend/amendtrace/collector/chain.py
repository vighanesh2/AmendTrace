"""A chain is one original agreement plus its amendments, in order."""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .client import CollectorError, SecClient, require_sec_url
from .store import FileStore


@dataclass(frozen=True)
class Document:
    sequence_no: int | None  # 0 is the original agreement; None is the reference
    effective_date: date
    url: str


@dataclass(frozen=True)
class Chain:
    name: str
    cik: str
    documents: tuple[Document, ...]
    reference: Document | None = None  # used to check results, never applied


@dataclass(frozen=True)
class Fetched:
    document: Document
    sha256: str
    downloaded: bool


def load_chain(path: Path) -> Chain:
    try:
        raw = json.loads(path.read_text("utf-8"))
        entries = [raw["original"], *raw["amendments"]]
        documents = tuple(
            Document(number, date.fromisoformat(entry["effective_date"]), entry["url"])
            for number, entry in enumerate(entries)
        )
        reference = None
        if entry := raw.get("reference"):
            reference = Document(None, date.fromisoformat(entry["effective_date"]), entry["url"])
        chain = Chain(raw["name"], str(raw["cik"]), documents, reference)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CollectorError(f"Can't read chain file {path}: {exc!r}") from exc

    every_document = all_documents(chain)
    for document in every_document:
        require_sec_url(document.url)
    if len({document.url for document in every_document}) != len(every_document):
        raise CollectorError("The same URL appears twice in the chain")
    dates = [document.effective_date for document in documents]
    if dates != sorted(dates):
        raise CollectorError("Amendments must be listed in effective date order")
    return chain


def all_documents(chain: Chain) -> tuple[Document, ...]:
    return chain.documents + ((chain.reference,) if chain.reference else ())


def fetch_chain(chain: Chain, client: SecClient, store: FileStore) -> list[Fetched]:
    results = []
    for document in all_documents(chain):
        sha256 = store.find(document.url)
        downloaded = sha256 is None
        if sha256 is None:
            sha256 = store.save(document.url, client.get(document.url))
        results.append(Fetched(document, sha256, downloaded))
    return results
