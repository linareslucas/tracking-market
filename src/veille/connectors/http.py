"""Shared HTTP client with identifiable user agent, timeouts and retries with backoff."""

import time
from typing import Any

import httpx

from veille.config import get_settings
from veille.logging import get_logger

log = get_logger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpClient:
    def __init__(
        self,
        *,
        min_interval_s: float = 0.0,
        max_retries: int | None = None,
        transport: httpx.BaseTransport | None = None,
        retry_base_delay_s: float = 2.0,
    ):
        s = get_settings()
        self.retry_base_delay_s = retry_base_delay_s
        self.client = httpx.Client(
            transport=transport,
            timeout=s.http_timeout_s,
            headers={"User-Agent": s.http_user_agent},
            follow_redirects=True,
        )
        self.max_retries = s.http_max_retries if max_retries is None else max_retries
        self.min_interval_s = min_interval_s
        self._last_request = 0.0

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        delay = self.retry_base_delay_s
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval_s - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            try:
                response = self.client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                if attempt == self.max_retries:
                    raise
                log.warning("http.retry", url=url, error=str(exc), attempt=attempt + 1)
            else:
                if response.status_code not in RETRY_STATUS or attempt == self.max_retries:
                    response.raise_for_status()
                    return response
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, float(retry_after))
                log.warning("http.retry", url=url, status=response.status_code, attempt=attempt + 1)
            time.sleep(delay)
            delay = min(delay * 2, 120)
        raise RuntimeError("unreachable")

    def json(self, method: str, url: str, **kwargs: Any) -> Any:
        """Request and decode JSON, retrying when the body is truncated or invalid (a proxy or
        server cutting a 200 response mid-transfer)."""
        delay = self.retry_base_delay_s
        for attempt in range(self.max_retries + 1):
            response = self.request(method, url, **kwargs)
            try:
                return response.json()
            except ValueError as exc:
                if attempt == self.max_retries:
                    raise
                log.warning("http.invalid_json", url=url, error=str(exc)[:200], attempt=attempt + 1)
                time.sleep(delay)
                delay = min(delay * 2, 120)
        raise RuntimeError("unreachable")

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self.json("GET", url, **kwargs)

    def post_json(self, url: str, **kwargs: Any) -> Any:
        return self.json("POST", url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def close(self) -> None:
        self.client.close()
