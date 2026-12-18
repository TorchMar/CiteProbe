"""Cache and throttle the public HTTP sources used by Part A."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import socket
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.request import getproxies, proxy_bypass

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
    "github": RateLimiter(0.4),
    "huggingface": RateLimiter(0.3),
}
_RETRYABLE = {0, 429, 500, 502, 503, 504}
_SERVICE_HOSTS = {
    "s2": {"api.semanticscholar.org"},
    "openalex": {"api.openalex.org"},
    "dblp": {"dblp.org", "sparql.dblp.org"},
    "github": {"api.github.com"},
    "huggingface": {"huggingface.co"},
}
_ECOSYSTEM_TOKENS = {"github": "GITHUB_TOKEN", "huggingface": "HF_TOKEN"}
_PUBLIC_SOURCES = {"arxiv", "public"}
_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "ar5iv.labs.arxiv.org", "ar5iv.org", "export.arxiv.org"}
_REDIRECTS = {301, 302, 303, 307, 308}
_BODY_LIMIT = 32 * 1024 * 1024
_DATA_LIMIT = 16 * 1024 * 1024
_SENSITIVE_QUERY = {
    "api-key",
    "apikey",
    "key",
    "token",
    "access-token",
    "auth",
    "authorization",
    "signature",
    "sig",
    "credential",
    "session",
    "sessionid",
    "password",
}
_NAT64 = tuple(map(ipaddress.ip_network, ("64:ff9b::/96", "64:ff9b:1::/48")))


def _http_url(value: str) -> httpx.URL | None:
    if not isinstance(value, str) or len(value) > 8192 or "\\" in value:
        return None
    try:
        url = httpx.URL(value)
    except (ValueError, httpx.InvalidURL):
        return None
    if url.scheme in {"http", "https"} and url.host and not url.userinfo:
        return url
    return None


def _is_public_ip(address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and (
        address.ipv4_mapped or address.sixtofour or address.teredo or any(address in net for net in _NAT64)
    ):
        return False
    return address.is_global and not (address.is_multicast or address.is_reserved)


def _public_host(host: str) -> bool:
    try:
        return _is_public_ip(ipaddress.ip_address(host))
    except ValueError:
        host = host.rstrip(".").lower()
        return "." in host and not host.endswith((".localhost", ".local", ".internal", ".home.arpa"))


def safe_source_url(value: str, *, reject_signed: bool = False) -> str:
    """Keep clickable public provenance without credentials or signed queries."""
    if (url := _http_url(value)) is None or not _public_host(url.host):
        return ""
    keys = {key.lower().replace("_", "-") for key in url.params}
    if keys & _SENSITIVE_QUERY or any(key.startswith(("x-amz-", "x-goog-")) for key in keys):
        if reject_signed:
            return ""
        url = url.copy_with(query=None)
    return str(url.copy_with(fragment=None))


def _public_destination(url: httpx.URL) -> httpx.URL | None:
    port = 443 if url.scheme == "https" else 80
    if url.port not in {None, port} or not _public_host(url.host):
        return None
    try:
        addresses = {
            ipaddress.ip_address(info[4][0])
            for info in socket.getaddrinfo(url.raw_host.decode("ascii"), port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError):
        return None
    if not addresses or not all(map(_is_public_ip, addresses)):
        return None
    address = min(addresses, key=lambda ip: (ip.version, int(ip)))
    return url.copy_with(host=str(address))


def _proxy_for(url: httpx.URL) -> str | None:
    if proxy_bypass(url.host):
        return None
    proxies = getproxies()
    return (proxies.get(url.scheme) or proxies.get("all") or "").strip() or None


def _document_client(url: httpx.URL, proxy: str | None = None) -> httpx.Client:
    if proxy is None:
        proxy = _proxy_for(url)
    return httpx.Client(proxy=proxy, trust_env=False)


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


def nonpublic_repository(record: dict) -> bool:
    return record.get("private") is True or record.get("visibility") in ("private", "internal")


def _public_ecosystem_download(result: Download, token: str) -> Download:
    if not result.ok:
        return result
    if token and token.encode() in result.body:
        return Download("", 0)
    try:
        data = json.loads(result.body)
    except (ValueError, UnicodeError, RecursionError):
        return result
    if isinstance(data, dict) and nonpublic_repository(data):
        return Download(result.url, result.status, result.content_type, b'{"private":true}')
    if isinstance(data, list):
        public = [row for row in data if not isinstance(row, dict) or not nonpublic_repository(row)]
        if len(public) != len(data):
            return Download(result.url, result.status, result.content_type, json.dumps(public).encode())
    return result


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

    def _request(
        self,
        source: str,
        url: str,
        params: dict | None,
        *,
        json_body: dict | None = None,
        pdf: bytes | None = None,
    ) -> Download:
        parsed = _http_url(url)
        if parsed is None or not self._allowed_origin(source, parsed):
            return Download("", 0)
        query = dict(params or {})
        request_key = {"url": url, "params": query}
        namespace = f"part_a_http_{source}"
        if source in _PUBLIC_SOURCES:
            namespace += "_v2"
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
        retryable = (
            _RETRYABLE | {401, 403} if source in {"s2", "openalex", "github", "huggingface"} else _RETRYABLE
        )
        if cached is not None:
            if cached["status"] not in retryable:
                return Download(
                    cached["url"], cached["status"], cached["content_type"], base64.b64decode(cached["body"])
                )
            if self.cache.replay_only:
                if self._budget_denied(budget_namespace, key):
                    raise FetchError(budget_error)
                return Download(
                    cached["url"], cached["status"], cached["content_type"], base64.b64decode(cached["body"])
                )

        headers = {"User-Agent": "CiteProbe/1.0 (SJTU CS4314 academic citation analysis)"}
        if parsed.host == "sparql.dblp.org":
            headers["Accept"] = "application/sparql-results+json"
        if source == "grobid" and pdf is not None:
            headers["Accept"] = "application/xml"
        if source == "s2" and (api_key := os.environ.get("S2_API_KEY")):
            headers["x-api-key"] = api_key
        if source == "openalex" and (api_key := os.environ.get("OPENALEX_API_KEY")):
            query["api_key"] = api_key
        ecosystem_token = ""
        if source in _ECOSYSTEM_TOKENS:
            if source == "github":
                headers["Accept"] = "application/vnd.github+json"
            ecosystem_token = os.environ.get(_ECOSYSTEM_TOKENS[source], "").strip()
            if ecosystem_token:
                headers["Authorization"] = f"Bearer {ecosystem_token}"

        attempts = 4 if source == "s2" else 1
        options = {"headers": headers, "timeout": 25 if source == "grobid" else 12, "follow_redirects": False}
        method = "POST" if json_body is not None or pdf is not None else "GET"
        if json_body is not None:
            options["json"] = json_body
        if pdf is not None:
            options["files"] = {"input": ("paper.pdf", pdf, "application/pdf")}
        request_url = parsed.copy_merge_params(query) if query else parsed
        for attempt in range(attempts):
            try:
                result, delay = self._exchange(source, method, request_url, options)
            except FetchError:
                # Cache hits spend no budget. Replay needs the actual denied key.
                self.cache.set(budget_namespace, key, True)
                raise
            if result.status != 429 or attempt == attempts - 1:
                break
            time.sleep(
                max(
                    2**attempt,
                    min(30, int(delay)) if delay.isascii() and delay.isdecimal() and len(delay) <= 6 else 0,
                )
            )

        if source in _ECOSYSTEM_TOKENS:
            result = _public_ecosystem_download(result, ecosystem_token)
        self.cache.set(
            namespace,
            key,
            {
                "url": result.url,
                "status": result.status,
                "content_type": result.content_type,
                "body": base64.b64encode(result.body).decode("ascii"),
            },
        )
        if result.status in retryable and self._budget_denied(budget_namespace, key):
            self.cache.set(budget_namespace, key, False)
        return result

    @staticmethod
    def _allowed_origin(source: str, url: httpx.URL) -> bool:
        if source in _SERVICE_HOSTS:
            return url.scheme == "https" and url.port in {None, 443} and url.host in _SERVICE_HOSTS[source]
        return source == "grobid" or (source in _PUBLIC_SOURCES and _public_host(url.host))

    def _exchange(self, source: str, method: str, url: httpx.URL, options: dict) -> tuple[Download, str]:
        for _ in range(6):
            if self.remaining <= 0:
                raise FetchError("Part A HTTP request budget exhausted")
            public = source in _PUBLIC_SOURCES
            self.remaining -= 1
            limiter = "arxiv" if public and url.host.rstrip(".") in _ARXIV_HOSTS else source
            _LIMITERS[limiter].wait()
            final_url = safe_source_url(str(url)) if public else ""
            try:
                destination = url
                proxy = None
                headers = options["headers"]
                extensions = None
                if public:
                    proxy = _proxy_for(url)
                    if proxy:
                        port = 443 if url.scheme == "https" else 80
                        if url.port not in {None, port} or not _public_host(url.host):
                            break
                    else:
                        destination = _public_destination(url)
                        if destination is None:
                            break
                        host = url.raw_host.decode("ascii")
                        headers = {**headers, "Host": f"[{host}]" if ":" in host else host}
                        extensions = {"sni_hostname": host}
                client = (
                    _document_client(url, proxy) if public else httpx.Client(trust_env=source != "grobid")
                )
                with (
                    client,
                    client.stream(
                        method, destination, **{**options, "headers": headers}, extensions=extensions
                    ) as response,
                ):
                    status = response.status_code
                    location = response.headers.get("location")
                    if status in _REDIRECTS and location and method == "GET" and source != "grobid":
                        if len(location) > 8192 or "\\" in location:
                            break
                        following = _http_url(str(url.join(location)))
                        if (
                            following is None
                            or not self._allowed_origin(source, following)
                            or (
                                not public
                                and (
                                    url.host != following.host
                                    or url.scheme == "https"
                                    and following.scheme != "https"
                                )
                            )
                        ):
                            break
                        url = following
                        continue
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    limit = (
                        _BODY_LIMIT
                        if public and content_type in {"application/pdf", "application/x-pdf"}
                        else _DATA_LIMIT
                    )
                    body = self._read_body(response, limit) if status == 200 else b""
                    if body is None:
                        break
                    return Download(final_url, status, content_type, body), response.headers.get(
                        "retry-after", ""
                    )
            except (httpx.RequestError, httpx.InvalidURL, ValueError, ImportError, RuntimeError):
                break
        return Download("", 0), ""

    @staticmethod
    def _read_body(response: httpx.Response, limit: int) -> bytes | None:
        encoding = response.headers.get("content-encoding", "").strip().lower()
        length = response.headers.get("content-length", "")
        if (
            encoding in {"", "identity"}
            and length.isascii()
            and length.isdecimal()
            and (len(length) > 9 or int(length) > limit)
        ):
            return None
        deadline = time.monotonic() + 45
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(body) + len(chunk) > limit or time.monotonic() > deadline:
                return None
            body.extend(chunk)
        return bytes(body)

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

    def json_list(self, source: str, url: str, params: dict | None = None) -> list:
        data = self._decode_json(source, url, self.get(source, url, params))
        if not isinstance(data, list):
            raise FetchError(f"{source} did not return a JSON array")
        return data

    @staticmethod
    def _decode_json(source: str, url: str, response: Download):
        if not response.ok:
            status = f"HTTP {response.status}" if response.status else "connection failed"
            parsed = _http_url(url)
            raise FetchError(f"{source} {parsed.path if parsed else ''}: {status}", status=response.status)
        try:
            return json.loads(response.body)
        except (ValueError, UnicodeError, RecursionError) as exc:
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
