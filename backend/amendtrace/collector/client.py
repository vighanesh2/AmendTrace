"""HTTP access to the SEC, within its published access rules."""

import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

ALLOWED_HOSTS = {"www.sec.gov", "data.sec.gov"}
MIN_INTERVAL_SECONDS = 0.2  # 5 requests per second; the SEC limit is 10
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
BLOCK_PAGE_MARKER = b"Undeclared Automated Tool"


class CollectorError(Exception):
    """A problem the user can act on."""


def require_sec_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ALLOWED_HOSTS:
        raise CollectorError(f"Not an SEC URL: {url}")
    return url


class SecClient:
    def __init__(
        self,
        user_agent: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if "@" not in user_agent:
            raise CollectorError(
                "Set SEC_USER_AGENT in .env to a name and contact email. The SEC requires it."
            )
        # Redirects stay off so a response can't send us to another host.
        self._http = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=30,
            follow_redirects=False,
            transport=transport,
        )
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None

    def get(self, url: str) -> bytes:
        require_sec_url(url)
        problem = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                self._sleep(2**attempt)
            self._wait_for_turn()
            try:
                response = self._http.get(url)
            except httpx.TransportError as exc:
                problem = type(exc).__name__
                continue
            # The SEC's block page must never be stored as if it were a filing.
            if BLOCK_PAGE_MARKER in response.content:
                raise CollectorError("The SEC refused the request. Check SEC_USER_AGENT in .env.")
            if response.status_code == 200:
                return response.content
            problem = f"HTTP {response.status_code}"
            if response.status_code not in RETRY_STATUSES:
                break
        raise CollectorError(f"Could not download {url}: {problem}")

    def _wait_for_turn(self) -> None:
        if self._last_request is not None:
            remaining = MIN_INTERVAL_SECONDS - (self._clock() - self._last_request)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request = self._clock()
