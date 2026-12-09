"""Cache and throttle the public HTTP sources used by Part A."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from citeprobe.infra import CacheMissInReplayError, RateLimiter, SQLiteCache

S2 = "https://api.semanticscholar.org/graph/v1"
OA = "https://api.openalex.org"
_LIMITERS = {
    "s2": RateLimiter(1.1),
    "openalex": RateLimiter(0.2),
    "dblp": RateLimiter(0.6),
    "arxiv": RateLimiter(3.0),
    "public": RateLimiter(0.3),
    "grobid": RateLimiter(0.3),
}
_RETRYABLE = {0, 429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    """A source did not supply usable public data."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Download:
    url: str
    status: int
    content_type: str = ""
    body: bytes = b""

    @property
    def ok(self) -> bool:
        return self.status == 200


class PublicHTTP:
    def __init__(self, cache: SQLiteCache, budget: int):
        self.cache = cache
        self.budget = budget
        self.remaining = budget

    def get(self, source: str, url: str, params: dict | None = None) -> Download:
        return self._request(source, url, params)

    def post_json(self, source: str, url: str, params: dict, payload: dict) -> dict | list:
        """Send a JSON request using a cache key independent of dict key order."""
        response = self._request(source, url, params, json_body=payload)
        data = self._decode_json(source, url, response)
        if not isinstance(data, (dict, list)):
            raise FetchError(f"{source} did not return a JSON object or array")
        return data

    def post_pdf(self, url: str, pdf: bytes) -> Download:
        return self._request("grobid", url, None, pdf=pdf)

    def _request(self, source: str, url: str, params: dict | None,
                 *, json_body: dict | None = None, pdf: bytes | None = None) -> Download:
        if urlsplit(url).scheme not in {"https", "http"} or not urlsplit(url).hostname:
            return Download(url, 0)
        query = dict(params or {})
        request_key = {"url": url, "params": query}
        namespace = f"part_a_http_{source}"
        if json_body is not None or pdf is not None:
            namespace += "_post"
        if json_body is not None:
            request_key["json"] = json_body
        if pdf is not None:
            request_key["pdf_sha256"] = hashlib.sha256(pdf).hexdigest()
        key = self.cache.make_key(request_key)
        budget_namespace = f"{namespace}_budget_{self.budget}"
        budget_error = "Part A HTTP request budget exhausted"
        try:
            cached = self.cache.get(namespace, key)
        except CacheMissInReplayError:
            if self.remaining <= 0 or self._budget_denied(budget_namespace, key):
                raise FetchError(budget_error) from None
            raise
        retryable = _RETRYABLE | {401, 403} if source in {"s2", "openalex"} else _RETRYABLE
        if cached is not None:
            if cached["status"] not in retryable:
                return Download(cached["url"], cached["status"], cached["content_type"],
                                base64.b64decode(cached["body"]))
            if self.cache.replay_only:
                if self._budget_denied(budget_namespace, key):
                    raise FetchError(budget_error)
                return Download(cached["url"], cached["status"], cached["content_type"],
                                base64.b64decode(cached["body"]))

        headers = {"User-Agent": "CiteProbe/1.0 (SJTU CS4314 academic citation analysis)"}
        if source == "grobid" and pdf is not None:
            headers["Accept"] = "application/xml"
        if source == "s2" and (api_key := os.environ.get("S2_API_KEY")):
            headers["x-api-key"] = api_key
        if source == "openalex" and (api_key := os.environ.get("OPENALEX_API_KEY")):
            query["api_key"] = api_key

        attempts = 4 if source == "s2" else 1
        options = {"params": query, "headers": headers, "timeout": 25 if source == "grobid" else 12,
                   "follow_redirects": source != "grobid"}
        for attempt in range(attempts):
            if self.remaining <= 0:
                # Cache hits spend no budget. Record the denied requests so replay
                # can reproduce them without guessing which earlier hits used HTTP.
                self.cache.set(budget_namespace, key, True)
                raise FetchError(budget_error)
            self.remaining -= 1
            _LIMITERS[source].wait()
            try:
                if json_body is not None:
                    response = httpx.post(url, json=json_body, **options)
                elif pdf is not None:
                    response = httpx.post(url, files={"input": ("paper.pdf", pdf, "application/pdf")}, **options)
                else:
                    response = httpx.get(url, **options)
            except (httpx.RequestError, httpx.InvalidURL):
                result = Download(url, 0)
                break

            # Only paper download redirects are needed for provenance. API query
            # strings can contain credentials and are never cached as URLs.
            final_url = url if source in {"s2", "openalex"} else str(response.url)
            result = Download(final_url, response.status_code,
                              response.headers.get("content-type", "").split(";")[0].lower(),
                              response.content if response.status_code == 200 else b"")
            if response.status_code != 429 or attempt == attempts - 1:
                break
            delay = response.headers.get("retry-after", "")
            time.sleep(max(2 ** attempt, min(30, int(delay)) if delay.isdecimal() else 0))

        self.cache.set(namespace, key, {
            "url": result.url, "status": result.status, "content_type": result.content_type,
            "body": base64.b64encode(result.body).decode("ascii"),
        })
        if result.status in retryable and self._budget_denied(budget_namespace, key):
            self.cache.set(budget_namespace, key, False)
        return result

    def _budget_denied(self, namespace: str, key: str) -> bool:
        try:
            return self.cache.get(namespace, key) is True
        except CacheMissInReplayError:
            return False

    def json(self, source: str, url: str, params: dict | None = None) -> dict:
        data = self._decode_json(source, url, self.get(source, url, params))
        if not isinstance(data, dict):
            raise FetchError(f"{source} did not return a JSON object")
        return data

    @staticmethod
    def _decode_json(source: str, url: str, response: Download):
        if not response.ok:
            status = f"HTTP {response.status}" if response.status else "connection failed"
            raise FetchError(f"{source} {urlsplit(url).path}: {status}", status=response.status)
        try:
            return json.loads(response.body)
        except (ValueError, UnicodeError) as exc:
            raise FetchError(f"{source} returned invalid JSON") from exc


_current: ContextVar[PublicHTTP | None] = ContextVar("part_a_http", default=None)


@contextmanager
def http_run(cache: SQLiteCache, budget: int):
    token = _current.set(PublicHTTP(cache, budget))
    try:
        yield
    finally:
        _current.reset(token)


def http_for(cache: SQLiteCache, budget: int) -> PublicHTTP:
    current = _current.get()
    return current if current is not None and current.cache is cache else PublicHTTP(cache, budget)
