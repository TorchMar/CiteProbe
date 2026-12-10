"""Part B — High-Prestige Author Verification Module (Task 1).

Assigned to DeepSeek. Implements three-level prestige verification:

1. Static fellows snapshot exact match (with anti-homonym affiliation check).
2. High-metric fallback: h_index >= 35 or cited_by_count >= 5000 but not in the
   static snapshot -> recorded objectively as "openalex_metric_only", never
   fabricating a fellowship title from LLM memory.
3. Author-role locking: every non-sole author is forced to
   ``team_phrasing_required=True`` to satisfy restraint red-line R3.

Every accepted notable author produces one ``T4_Prestige_Verification`` trace.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from citeprobe.contracts import (
    AuthorRole,
    CitingAuthorRaw,
    CitingCandidate,
    DecisionTraceEvent,
    NotableAuthor,
    TriggerCode,
)
from citeprobe.infra import RateLimiter
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache

_WS_RE = re.compile(r"\s+")
_S2_LIMITER = RateLimiter(1.1)
_HOMEPAGE_MAX_BYTES = 2 * 1024 * 1024

# Metric thresholds for triggering the "high-metric but not in snapshot" path.
_H_INDEX_THRESHOLD = 35
_CITED_BY_THRESHOLD = 5000


def _norm(name: str) -> str:
    return _WS_RE.sub(" ", name or "").strip().lower()


def _name_key(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name.casefold())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    parts = normalized.replace("-", "").replace(".", " ").split()
    return " ".join(part for i, part in enumerate(parts) if len(part) > 1 or i in (0, len(parts) - 1))


def _name_pattern(name: str) -> str:
    """Match joined/hyphenated names and optional middle initials in prose."""
    parts = name.replace("-", "").replace(".", " ").split()
    kept = [part for index, part in enumerate(parts) if not (0 < index < len(parts) - 1 and len(part) == 1)]
    if not kept:
        return r"(?!)"
    # Latin names can be adjacent to Chinese prose without spaces.
    left = r"(?<![^\W_\u3400-\u9fff])"
    right = r"(?![^\W_\u3400-\u9fff])"
    patterns = []
    for index, part in enumerate(kept):
        patterns.append(r"[-‐‑]?".join(map(re.escape, part)))
        if index < len(kept) - 1:
            patterns.append(r"(?:\.\s*|\s+)" if len(part) == 1 else r"[\s\-‐‑]+")
            if index == len(kept) - 2:
                patterns.append(r"(?:[A-Za-z]\.\s*)*")
        elif len(kept) == len(part) == 1:
            patterns.append(r"\.?")
    return left + "".join(patterns) + right


def _load_snapshot(path: Path) -> dict:
    """Load the static fellows snapshot JSON (small, read directly)."""
    return json.loads(path.read_text(encoding="utf-8"))


def _match_scholar(author: CitingAuthorRaw, scholars: list[dict]) -> dict | None:
    """Match an author against the snapshot, applying the anti-homonym affiliation check.

    When the author's affiliation is empty, a name hit is only trusted if the author
    carries a strong h-index signal; otherwise it is treated as a likely homonym and
    skipped. Trusted empty-affiliation matches are flagged for later review.
    """
    author_name = _norm(author.name)
    normalized_name = _name_key(author.name)
    author_affil = _norm(author.affiliation)
    h_index = author.h_index or 0
    for scholar in scholars:
        names = [scholar.get("name", "")] + list(scholar.get("aliases", []))
        if any(
            _norm(name) == author_name
            or (len(normalized_name.split()) >= 2 and _name_key(name) == normalized_name)
            for name in names
        ):
            keywords = [k.strip().lower() for k in scholar.get("affiliation_keywords", [])]
            needs_review = False
            if keywords:
                if author_affil:
                    # Known affiliation that matches none of the keywords -> homonym.
                    if not any(k in author_affil for k in keywords):
                        continue
                else:
                    # Empty affiliation: only adopt with a strong h-index signal, flagged.
                    if h_index < _H_INDEX_THRESHOLD:
                        continue
                    needs_review = True
            result = dict(scholar)
            if needs_review:
                result["_needs_affiliation_review"] = True
            return result
    return None


def _resolve_role(author: CitingAuthorRaw, total_authors: int) -> AuthorRole:
    """Map raw author position/role-hint to a canonical AuthorRole, honoring R3."""
    if total_authors <= 1:
        return AuthorRole.sole
    role = author.role_hint
    if role in (AuthorRole.first, AuthorRole.last, AuthorRole.corresponding):
        return role
    if author.author_position == 1:
        return AuthorRole.first
    if author.author_position == total_authors:
        return AuthorRole.last
    return AuthorRole.coauthor


def _make_t4_trace(
    candidate: CitingCandidate,
    author: CitingAuthorRaw,
    role: AuthorRole,
    honor_title: str,
    verification_url: str,
) -> DecisionTraceEvent:
    name_slug = _norm(author.name).replace(" ", "_")
    return DecisionTraceEvent(
        trace_id=f"TR-B4-{candidate.citing_work_id}-{name_slug}",
        target_work_id=candidate.target_work_id,
        citing_work_id=candidate.citing_work_id,
        trigger_code=TriggerCode.T4_Prestige_Verification,
        observed_gap=(
            f"施引论文 {candidate.citing_work_id} 的作者 {author.name}"
            f"（顺位 {author.author_position}）达到高声望核验条件"
            f"（h_index={author.h_index}, cited_by_count={author.cited_by_count}）。"
        ),
        action_taken=(
            f"按作者顺位 {role.value} 核验其学术身份与头衔，"
            "并锁定共同作者克制表述约束（team_phrasing_required）。"
        ),
        action_result=f"核验头衔：{honor_title}；核验来源：{verification_url}。",
        conclusion_delta=(
            f"若缺失此身份核验，报告可能将 {author.name} 误写为个人显性评价，"
            "违反共同作者克制边界（R3），或遗漏该团队给出的正向引用证据。"
        ),
    )


def _openalex_author_url(author: CitingAuthorRaw) -> str:
    """Build a valid OpenAlex author URL from Part A's possibly short author ID.

    Part A stores ``openalex_author_id`` as a short identifier like "A5023888391";
    the legacy ``/author/{slug}`` path 404s, so normalize to the canonical
    ``https://openalex.org/{A...}`` form.
    """
    raw = (author.openalex_author_id or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw
    if re.match(r"^A\d+$", raw, re.IGNORECASE):
        return f"https://openalex.org/{raw.upper()}"
    if raw:
        return f"https://openalex.org/{raw}"
    search = _norm(author.name).replace(" ", "+")
    return f"https://openalex.org/authors?search={search}"


def _cached_lookup(cache, namespace, url, fetch):
    key = cache.make_key(url)
    try:
        cached = cache.get(namespace, key)
    except CacheMissInReplayError:
        return {}
    if cached is None:
        try:
            cached = fetch(url)
        except (httpx.HTTPError, ValueError):
            return {}
        cache.set(namespace, key, cached)
    return cached


def _s2_homepage(url: str) -> dict:
    _S2_LIMITER.wait()
    headers = {"x-api-key": key} if (key := os.environ.get("S2_API_KEY")) else {}
    response = httpx.get(url, headers=headers, timeout=10, follow_redirects=False)
    if response.status_code == 404:
        return {}
    if response.status_code != 200:
        response.raise_for_status()
        return {}
    profile = response.json()
    homepage = profile.get("homepage") if isinstance(profile, dict) else None
    return {"homepage": homepage} if isinstance(homepage, str) and homepage else {}


def _academic_host(url: str) -> str:
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
            return ""
        host = parsed.hostname or ""
    except ValueError:
        return ""
    if (host.endswith((".edu", ".org"))
            or re.search(r"\.(?:edu|ac)\.[a-z]{2}$", host)
            or any(host == domain or host.endswith("." + domain) for domain in ("cas.cn", "cae.cn"))):
        return host
    return ""


def _fetch_homepage(url: str) -> dict:
    start_host = _academic_host(url)
    for _ in range(4):
        if not start_host or _academic_host(url) != start_host:
            return {}
        response = httpx.get(url, timeout=10, follow_redirects=False)
        if response.has_redirect_location:
            url = urljoin(url, response.headers["location"])
            continue
        if response.status_code == 404:
            return {}
        if response.status_code != 200:
            response.raise_for_status()
            return {}
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            return {}
        length = response.headers.get("content-length", "").strip()
        if length.isascii() and length.isdecimal() and int(length) > _HOMEPAGE_MAX_BYTES:
            return {}
        if len(response.content) > _HOMEPAGE_MAX_BYTES:
            return {}
        soup = BeautifulSoup(response.text, "html.parser")
        return {"url": url, "text": soup.get_text(" ", strip=True)}
    return {}


def _verify_official_homepage(author: CitingAuthorRaw, cache: SQLiteCache) -> tuple[str, str, str] | None:
    """Read an academic URL supplied by the source or by a known S2 author profile."""
    if (author.h_index or 0) < 45 and (author.cited_by_count or 0) < 8000:
        return None
    match = re.search(r"https://[^\s,;)]+", author.affiliation)
    url = match.group().rstrip(".") if match else ""
    if not url and author.s2_author_id:
        endpoint = "https://api.semanticscholar.org/graph/v1/author/" + quote(author.s2_author_id, safe="") + "?fields=homepage"
        url = _cached_lookup(cache, "s2_author_homepage", endpoint, _s2_homepage).get("homepage", "")
    if not _academic_host(url):
        return None
    cached = _cached_lookup(cache, "official_homepage", url, _fetch_homepage)
    author_pattern = _name_pattern(author.name)
    title = r"(?P<title>\b(?:ACL|IEEE|ACM|AAAI|ISCA)\s+Fellow\b|(?:中国科学院|中国工程院)院士)"
    relationship = r"(?:\s*(?:[,，:：–—]|是|为)\s*|\s+(?:(?:is|was|became)\s+|(?:has been|was) (?:elected|named)\s+))"
    attribution = re.search(
        author_pattern + relationship + r"(?:an?\s+)?" + title,
        cached.get("text", ""), re.IGNORECASE,
    )
    if attribution:
        return cached.get("url", url), attribution.group("title"), attribution.group()
    return None


def verify_notable_authors(
    candidate: CitingCandidate,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
) -> tuple[list[NotableAuthor], list[DecisionTraceEvent]]:
    """Verify high-prestige authors via static fellows snapshot and h-index triggers.

    Must enforce R3 (team_phrasing_required=True for all co-authored papers) and
    record T4 trace events for every accepted notable author.
    """
    snapshot = _load_snapshot(fellows_snapshot_path)
    scholars: list[dict] = snapshot.get("scholars", [])
    total_authors = len(candidate.authors)

    notable: list[NotableAuthor] = []
    traces: list[DecisionTraceEvent] = []

    for author in candidate.authors:
        role = _resolve_role(author, total_authors)
        team_phrasing = role != AuthorRole.sole

        matched = _match_scholar(author, scholars)
        if matched is not None:
            honor = matched.get("honor_title", "领域会士")
            url = matched.get("official_verification_url", "")
            if not url.startswith(("http://", "https://")):
                url = "https://www.aclweb.org/aclwiki/ACL_Fellows"
            snippet = matched.get("verification_note", "Listed in the official fellows directory.")
            if matched.get("_needs_affiliation_review"):
                snippet += "（作者机构字段为空，机构待复核。）"
            notable.append(
                NotableAuthor(
                    name=author.name,
                    author_role=role,
                    affiliation=author.affiliation,
                    honor_title=honor,
                    verification_source_type=matched.get("verification_source_type", "static_fellow_snapshot"),
                    verification_url=url,
                    verification_snippet=snippet,
                    team_phrasing_required=team_phrasing,
                )
            )
            traces.append(_make_t4_trace(candidate, author, role, honor, url))
            continue

        # High-metric but not in static snapshot: record objective metrics only, no fabricated title.
        high_h = author.h_index is not None and author.h_index >= _H_INDEX_THRESHOLD
        high_cite = (
            author.cited_by_count is not None and author.cited_by_count >= _CITED_BY_THRESHOLD
        )
        if high_h or high_cite:
            homepage = _verify_official_homepage(author, cache)
            if homepage:
                url, honor, snippet = homepage
                notable.append(NotableAuthor(name=author.name, author_role=role, affiliation=author.affiliation,
                    honor_title=honor, verification_source_type="official_homepage", verification_url=url,
                    verification_snippet=snippet, team_phrasing_required=team_phrasing))
                traces.append(_make_t4_trace(candidate, author, role, honor, url))
                continue
            honor = "高指标活跃学者（未命中本地会士快照）"
            if not author.openalex_author_id and author.s2_author_id:
                url = "https://www.semanticscholar.org/author/" + quote(author.s2_author_id, safe="")
                source_label = "Semantic Scholar "
            else:
                url = _openalex_author_url(author)
                source_label = "OpenAlex " if author.openalex_author_id else ""
            notable.append(
                NotableAuthor(
                    name=author.name,
                    author_role=role,
                    affiliation=author.affiliation,
                    honor_title=honor,
                    verification_source_type="openalex_metric_only",
                    verification_url=url,
                    verification_snippet=(
                        f"{source_label}h_index={author.h_index}, cited_by_count={author.cited_by_count}"
                    ),
                    team_phrasing_required=team_phrasing,
                )
            )
            traces.append(_make_t4_trace(candidate, author, role, honor, url))

    return notable, traces
