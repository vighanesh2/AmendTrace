import hashlib
import json

import httpx
import pytest

from amendtrace.collector.chain import fetch_chain, load_chain
from amendtrace.collector.client import CollectorError, SecClient
from amendtrace.collector.filings import list_files, list_filings
from amendtrace.collector.store import FileStore

BASE = "https://www.sec.gov/Archives/edgar/data/1/"


class FakeSec:
    """Serves queued or fixed responses and records every request."""

    def __init__(self, pages):
        self.pages = pages
        self.requests = []
        self.sleeps = []

    def client(self):
        return SecClient(
            "Test test@example.com",
            transport=httpx.MockTransport(self._handle),
            sleep=self.sleeps.append,
            clock=lambda: 0.0,
        )

    def _handle(self, request):
        self.requests.append(request)
        page = self.pages[str(request.url)]
        if isinstance(page, list):
            page = page.pop(0)
        return page if isinstance(page, httpx.Response) else httpx.Response(200, content=page)


def write_chain(tmp_path, amendments=None):
    if amendments is None:
        amendments = [
            {"url": f"{BASE}a{n}.htm", "effective_date": f"202{n}-01-01"} for n in (1, 2, 3)
        ]
    path = tmp_path / "chain.json"
    original = {"url": f"{BASE}original.htm", "effective_date": "2020-01-01"}
    chain = {"name": "Test", "cik": "1", "original": original, "amendments": amendments}
    path.write_text(json.dumps(chain))
    return path


@pytest.fixture
def sec():
    names = ("original", "a1", "a2", "a3")
    return FakeSec({f"{BASE}{name}.htm": name.encode() for name in names})


def test_second_run_downloads_nothing(tmp_path, sec):
    chain = load_chain(write_chain(tmp_path))
    first = fetch_chain(chain, sec.client(), FileStore(tmp_path / "data"))
    second = fetch_chain(chain, sec.client(), FileStore(tmp_path / "data"))

    assert [item.downloaded for item in first] == [True] * 4
    assert [item.downloaded for item in second] == [False] * 4
    assert [item.sha256 for item in first] == [item.sha256 for item in second]
    assert first[0].sha256 == hashlib.sha256(b"original").hexdigest()
    assert len(sec.requests) == 4
    assert sec.requests[0].headers["User-Agent"] == "Test test@example.com"


def test_reference_is_downloaded_but_not_part_of_the_chain(tmp_path, sec):
    path = write_chain(tmp_path)
    raw = json.loads(path.read_text())
    raw["reference"] = {"url": f"{BASE}ref.htm", "effective_date": "2024-01-01"}
    path.write_text(json.dumps(raw))
    sec.pages[f"{BASE}ref.htm"] = b"ref"

    chain = load_chain(path)
    results = fetch_chain(chain, sec.client(), FileStore(tmp_path / "data"))

    assert len(chain.documents) == 4
    assert [item.document.sequence_no for item in results] == [0, 1, 2, 3, None]


def test_damaged_file_is_downloaded_again(tmp_path, sec):
    chain = load_chain(write_chain(tmp_path))
    store = FileStore(tmp_path / "data")
    first = fetch_chain(chain, sec.client(), store)
    store.path_for(first[1].sha256).write_bytes(b"damaged")

    second = fetch_chain(chain, sec.client(), store)

    assert [item.downloaded for item in second] == [False, True, False, False]
    assert store.path_for(first[1].sha256).read_bytes() == b"a1"


def test_requests_are_spaced_out(tmp_path, sec):
    fetch_chain(load_chain(write_chain(tmp_path)), sec.client(), FileStore(tmp_path / "data"))
    assert sec.sleeps == [0.2] * 3


def test_retries_when_the_sec_is_busy():
    url = f"{BASE}x.htm"
    sec = FakeSec({url: [httpx.Response(503), httpx.Response(200, content=b"ok")]})
    assert sec.client().get(url) == b"ok"


def test_missing_page_is_not_retried():
    url = f"{BASE}x.htm"
    sec = FakeSec({url: httpx.Response(404)})
    with pytest.raises(CollectorError, match="HTTP 404"):
        sec.client().get(url)
    assert len(sec.requests) == 1


@pytest.mark.parametrize("status", [200, 403])
def test_block_page_is_never_stored(tmp_path, status):
    page = httpx.Response(status, content=b"Request Originates from an Undeclared Automated Tool")
    sec = FakeSec({f"{BASE}original.htm": page})
    store = FileStore(tmp_path / "data")
    with pytest.raises(CollectorError, match="refused"):
        fetch_chain(load_chain(write_chain(tmp_path)), sec.client(), store)
    assert store.find(f"{BASE}original.htm") is None


@pytest.mark.parametrize(
    "url",
    [
        "http://www.sec.gov/a",
        "https://example.com/a",
        "https://www.sec.gov.example.com/a",
        "https://www.sec.gov@example.com/a",
    ],
)
def test_only_sec_urls_are_allowed(tmp_path, url):
    path = write_chain(tmp_path, [{"url": url, "effective_date": "2021-01-01"}])
    with pytest.raises(CollectorError, match="Not an SEC URL"):
        load_chain(path)


def test_amendments_must_be_in_date_order(tmp_path):
    path = write_chain(
        tmp_path,
        [
            {"url": f"{BASE}a2.htm", "effective_date": "2022-01-01"},
            {"url": f"{BASE}a1.htm", "effective_date": "2021-01-01"},
        ],
    )
    with pytest.raises(CollectorError, match="date order"):
        load_chain(path)


def test_contact_is_required():
    with pytest.raises(CollectorError, match="SEC_USER_AGENT"):
        SecClient("")


def test_filings_include_older_pages():
    def page(accession, form):
        return {
            "accessionNumber": [accession],
            "form": [form],
            "filingDate": ["2020-01-01"],
            "primaryDocDescription": [""],
        }

    base = "https://data.sec.gov/submissions/"
    main = {"filings": {"recent": page("new", "8-K"), "files": [{"name": "old.json"}]}}
    sec = FakeSec(
        {
            f"{base}CIK0000000001.json": json.dumps(main).encode(),
            f"{base}old.json": json.dumps(page("old", "10-K")).encode(),
        }
    )
    assert [f.accession for f in list_filings(sec.client(), "1")] == ["new", "old"]
    assert [f.accession for f in list_filings(sec.client(), "1", "10-K")] == ["old"]


def test_files_lists_documents_only():
    index = {"directory": {"item": [{"name": "ex101.htm"}, {"name": "logo.jpg"}]}}
    sec = FakeSec({f"{BASE}000000000120000001/index.json": json.dumps(index).encode()})
    assert list_files(sec.client(), "1", "0000000001-20-000001") == [
        f"{BASE}000000000120000001/ex101.htm"
    ]
