"""Look up a company's filings and the files inside one filing."""

import json
from dataclasses import dataclass

from .client import CollectorError, SecClient


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    filed: str
    description: str


def _digits(value: str, label: str) -> str:
    cleaned = value.replace("-", "").strip()
    if not (cleaned.isascii() and cleaned.isdigit()):
        raise CollectorError(f"{label} must be a number: {value}")
    return cleaned


def list_filings(client: SecClient, cik: str, form: str | None = None) -> list[Filing]:
    padded = _digits(cik, "CIK").zfill(10)
    base = "https://data.sec.gov/submissions/"
    main = json.loads(client.get(f"{base}CIK{padded}.json"))["filings"]
    # Older filings live in extra files listed beside the recent ones.
    pages = [main["recent"]]
    pages += [json.loads(client.get(base + extra["name"])) for extra in main["files"]]
    filings = [
        Filing(*row)
        for page in pages
        for row in zip(
            page["accessionNumber"],
            page["form"],
            page["filingDate"],
            page["primaryDocDescription"],
            strict=True,
        )
    ]
    return [filing for filing in filings if form is None or filing.form == form]


def list_files(client: SecClient, cik: str, accession: str) -> list[str]:
    folder = (
        "https://www.sec.gov/Archives/edgar/data/"
        f"{int(_digits(cik, 'CIK'))}/{_digits(accession, 'Accession number')}/"
    )
    items = json.loads(client.get(folder + "index.json"))["directory"]["item"]
    return [folder + item["name"] for item in items if item["name"].endswith((".htm", ".txt"))]
