"""A small client for the city's data portal. Standard library only."""
from __future__ import annotations

import copy
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

HOST = "data.cityofnewyork.us"
MAX_ROWS = 1000                     # per request; `pages` walks further
MAX_BYTES = 32 * 1024 * 1024
_RETRY = {429, 500, 502, 503, 504}


class OpenDataError(RuntimeError):
    """The portal could not be reached, refused the query, or sent something unreadable."""


class _SameHost(urllib.request.HTTPRedirectHandler):
    """urllib resends every header after a redirect, so following one off-host would hand over the app token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        to = urllib.parse.urlsplit(newurl)
        if to.scheme != "https" or to.hostname != HOST:
            raise OpenDataError("the portal redirected to another host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def quote(value: Any) -> str:
    """A SoQL text literal. Everything a caller supplies goes through here."""
    return "'" + str(value).replace("'", "''") + "'"


class Client:
    """`Client(app_token=...)`, or set SOCRATA_APP_TOKEN. No token is needed; a free one raises the rate limit."""

    def __init__(self, app_token: str | None = None, timeout: float = 20, retries: int = 2, cache_seconds: float = 300,
                 transport: Callable[[str, dict[str, str], float], bytes] | None = None):
        self.app_token = app_token or os.environ.get("SOCRATA_APP_TOKEN") or None
        self.timeout, self.retries, self.cache_seconds = timeout, retries, cache_seconds
        self._transport = transport or self._http
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    @staticmethod
    def _http(url: str, headers: dict[str, str], timeout: float) -> bytes:
        opener = urllib.request.build_opener(_SameHost)
        with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise OpenDataError("the reply was too large; ask for fewer rows or columns")
        return body

    def query(self, dataset: str, where: str | None = None, select: str | None = None, order: str | None = None,
              limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """Rows from any dataset on the portal, by its id (`64uk-42ks`). `where` is SoQL: wrap values in `quote`."""
        if not re.fullmatch(r"[a-z0-9]{4}-[a-z0-9]{4}", dataset):
            raise ValueError("a dataset id looks like 64uk-42ks")
        if not 1 <= limit <= MAX_ROWS or offset < 0:
            raise ValueError(f"limit must be 1 to {MAX_ROWS} and offset 0 or more")
        params: dict[str, Any] = {"$limit": limit}
        params |= {k: v for k, v in (("$where", where), ("$select", select), ("$order", order),
                                     ("$offset", offset)) if v}
        url = f"https://{HOST}/resource/{dataset}.json?{urllib.parse.urlencode(params)}"
        hit = self._cache.get(url)
        if hit and time.monotonic() - hit[0] < self.cache_seconds:
            return copy.deepcopy(hit[1])
        rows = self._get(url)
        if self.cache_seconds > 0:
            if len(self._cache) >= 256:
                self._cache.pop(next(iter(self._cache)))
            self._cache[url] = (time.monotonic(), rows)
        return copy.deepcopy(rows)      # outlines are nested, so a shallow copy would let a caller edit the cache

    def pages(self, dataset: str, order: str, page: int = MAX_ROWS, **kw: Any) -> Iterator[dict[str, Any]]:
        """Every matching row. `order` is required: without it the portal may repeat or skip rows between pages."""
        offset = 0
        while True:
            rows = self.query(dataset, order=order, limit=page, offset=offset, **kw)
            yield from rows
            if len(rows) < page:
                return
            offset += page

    def _get(self, url: str) -> list[dict]:
        headers = {"Accept": "application/json", "User-Agent": "massing-nyc-open-data"}
        if self.app_token:
            headers["X-App-Token"] = self.app_token
        for attempt in range(self.retries + 1):
            try:
                rows = json.loads(self._transport(url, headers, self.timeout).decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if e.code not in _RETRY or attempt == self.retries:
                    raise OpenDataError(f"the portal answered {e.code}: {_reason(e)}") from e
            except (OSError, ValueError, http.client.HTTPException) as e:      # the last is a reply cut off midway
                if attempt == self.retries:
                    raise OpenDataError(f"the portal could not be read: {e}") from e
            time.sleep(0.5 * 2 ** attempt)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise OpenDataError("the portal sent an unexpected reply")
        return rows


def _reason(e: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(e.read(4096).decode("utf-8")).get("message") or e.reason)[:300]
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return str(e.reason)
