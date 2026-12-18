"""Read public citing-paper versions and preserve the evidence for version fallback."""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

from citeprobe._legacy_baseline import FROZEN_FIRST_SURNAMES
from citeprobe.contracts import (
    CandidatePoolResult,
    CitationAnchorSlice,
    CitingCandidate,
    DecisionTraceEvent,
    DocParagraph,
    ParsedCitationDoc,
    ParsedCorpusResult,
    RepresentativeWork,
    ScholarConfig,
    TriggerCode,
    VersionReadInfo,
    WorkSelectionResult,
)
from citeprobe.discovery._identity import (
    arxiv_id,
    citation_surname,
    doi_id,
    is_preprint_location,
    normalized_text,
    short_oa,
    surname,
    token_overlap,
)
from citeprobe.infra import SQLiteCache
from citeprobe.infra._http import OA, Download, FetchError, PublicHTTP, http_for, safe_source_url
from citeprobe.retrieval._text import parse_arxiv_html, parse_grobid_tei, parse_pdf

_ATOM = "{http://www.w3.org/2005/Atom}"
_QUERY_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "using",
        "with",
        "via",
        "toward",
        "towards",
    ]
)


def _acl_pdf(doi: str) -> str:
    match = re.fullmatch(r"10\.18653/v1/([a-z0-9]+(?:[.-][a-z0-9]+)*)", doi, re.IGNORECASE)
    if not match:
        return ""
    identifier = match[1]
    if re.fullmatch(r"[a-z]\d\d-\d+", identifier):
        identifier = identifier.upper()
    return f"https://aclanthology.org/{identifier}.pdf"


def _public_pdf(response: Download) -> bool:
    return (
        response.ok
        and response.content_type in {"application/pdf", "application/x-pdf"}
        and b"%PDF-" in response.body[:1024]
    )


def _candidate_matches(candidate: CitingCandidate, title: str, author: str) -> bool:
    first = next((a.name for a in candidate.authors if a.author_position == 1), "")
    last_name = surname(first)
    return bool(
        last_name and last_name == surname(author) and token_overlap(candidate.canonical_title, title) >= 0.85
    )


def _openalex_copies(candidate: CitingCandidate, http: PublicHTTP):
    ids = [
        short_oa(version.url, "W") for version in candidate.merged_versions if version.source == "openalex"
    ]
    ids = list(dict.fromkeys(key for key in ids if key))
    bibliographic_id = doi_id(candidate.doi)
    queries = [(f"{OA}/works/{key}", None) for key in ids]
    if not queries and bibliographic_id:
        queries.append((f"{OA}/works/https://doi.org/{quote(bibliographic_id, safe='/')}", None))
    queries.append((f"{OA}/works", {"search": candidate.canonical_title, "per-page": 3}))
    for url, params in queries:
        try:
            result = http.json("openalex", url, params)
        except FetchError:
            continue
        rows = result.get("results", []) if params else [result]
        valid = []
        for row in rows:
            row_doi = doi_id(row.get("doi") or (row.get("ids") or {}).get("doi"))
            if (
                bibliographic_id
                and row_doi
                and not arxiv_id(bibliographic_id)
                and not arxiv_id(row_doi)
                and row_doi != bibliographic_id
            ):
                continue
            authors = row.get("authorships") or []
            author = (authors[0].get("author") or {}).get("display_name") or "" if authors else ""
            title = row.get("title") or row.get("display_name") or ""
            if _candidate_matches(candidate, title, author):
                valid.append(row)
        copies = []
        for row in valid:
            locations = [
                row.get("best_oa_location") or {},
                row.get("primary_location") or {},
                *(row.get("locations") or []),
            ]
            for location in locations:
                if not location.get("is_oa"):
                    continue
                landing = location.get("landing_page_url") or ""
                pdf = location.get("pdf_url") or ""
                landing = landing if safe_source_url(landing) else ""
                pdf = pdf if safe_source_url(pdf) else ""
                identifier = arxiv_id(landing, versioned=True) or arxiv_id(pdf, versioned=True)
                if pdf or landing:
                    copies.append((is_preprint_location(location), identifier, pdf or landing))
        yield from sorted(dict.fromkeys(copies), key=lambda copy: copy[0])


def _arxiv_copies(candidate: CitingCandidate, http: PublicHTTP):
    title = candidate.canonical_title.replace('"', " ")
    yield from _arxiv_matches(candidate, http, f'ti:"{title}"', 3)
    first = next((a.name for a in candidate.authors if a.author_position == 1), "")
    last_name = surname(first)
    keywords = list(
        dict.fromkeys(
            word for word in normalized_text(title).split() if word not in _QUERY_STOP and len(word) > 2
        )
    )[:4]
    if last_name and keywords:
        query = " AND ".join([f"au:{last_name}", *(f"all:{word}" for word in keywords)])
        yield from _arxiv_matches(candidate, http, query, 5)


def _arxiv_matches(candidate: CitingCandidate, http: PublicHTTP, query: str, limit: int):
    response = http.get(
        "arxiv",
        "https://export.arxiv.org/api/query",
        {
            "search_query": query,
            "max_results": limit,
        },
    )
    if not response.ok:
        return
    try:
        feed = ElementTree.fromstring(response.body)
    except (ElementTree.ParseError, LookupError, ValueError):
        return
    for entry in feed.findall(f"{_ATOM}entry"):
        first = entry.findtext(f"{_ATOM}author/{_ATOM}name", "")
        title = entry.findtext(f"{_ATOM}title", "")
        identifier = arxiv_id(entry.findtext(f"{_ATOM}id", ""), versioned=True)
        if identifier and _candidate_matches(candidate, title, first):
            yield identifier, f"https://arxiv.org/pdf/{identifier}.pdf", "arXiv 公开预印本"


def _grobid_endpoint(http: PublicHTTP) -> str:
    base = os.getenv("GROBID_URL", "").strip().rstrip("/")
    if not base:
        return ""
    try:
        health = http.get("grobid", f"{base}/api/isalive")
    except FetchError:
        return ""
    return f"{base}/api/processFulltextDocument" if health.ok else ""


class _ReadCandidate:
    def __init__(
        self,
        candidate: CitingCandidate,
        work: RepresentativeWork,
        http: PublicHTTP,
        default_surname: str,
        grobid_endpoint: str = "",
        *,
        legacy_frozen: bool = False,
        legacy_pdf_headings: bool = False,
    ):
        self.legacy_frozen = legacy_frozen
        self.legacy_pdf_headings = legacy_pdf_headings
        self.candidate = candidate
        self.work = work
        self.http = http
        self.target_surname = default_surname
        self.grobid_endpoint = grobid_endpoint
        self.attempts: dict[str, str] = {}
        doi = doi_id(candidate.doi)
        self.doi_url = f"https://doi.org/{quote(doi, safe='/')}" if doi and not arxiv_id(doi) else ""
        self.acl_pdf = _acl_pdf(doi)
        self.formal_first = bool(self.doi_url and not self.acl_pdf)
        self.arxiv_redirects: dict[str, str] = {}
        self.deferred_pdfs: dict[str, Download] = {}
        self.known_preprints = {
            identifier
            for value in (
                candidate.arxiv_id,
                candidate.doi,
                candidate.open_access_pdf_url,
                *(v.arxiv_id or v.url for v in candidate.merged_versions),
            )
            if (identifier := arxiv_id(value))
        }

    def _obtain(self, url: str) -> Download | None:
        if not safe_source_url(url) or url in self.attempts:
            return None
        host = urlsplit(url).hostname or ""
        source = (
            "arxiv"
            if host in {"arxiv.org", "www.arxiv.org", "ar5iv.labs.arxiv.org", "ar5iv.org", "export.arxiv.org"}
            else "public"
        )
        try:
            response = self.http.get(source, url)
        except FetchError as exc:
            self.attempts[url] = str(exc)
            return None
        if response.status == 0:
            self.attempts[url] = "连接失败"
        elif response.ok:
            self.attempts[url] = response.content_type or "未知内容类型"
        else:
            self.attempts[url] = f"HTTP {response.status}"
        return response

    def _document(
        self,
        body: tuple[list[DocParagraph], list[CitationAnchorSlice]],
        response: Download,
        tier: str,
        engine: str,
        label: str,
    ) -> ParsedCitationDoc | None:
        paragraphs, slices = body
        if not paragraphs:
            return None
        return ParsedCitationDoc(
            citing_work_id=self.candidate.citing_work_id,
            target_work_id=self.work.work_id,
            has_fulltext=True,
            paragraphs=paragraphs,
            initial_slices=slices,
            version_read=VersionReadInfo(
                source_tier=tier, parser_engine=engine, read_url=response.url, version_label=label
            ),
        )

    def html(self, identifier: str, tier: str) -> ParsedCitationDoc | None:
        for domain in ("arxiv.org", "ar5iv.labs.arxiv.org"):
            url = f"https://{domain}/html/{identifier}"
            response = self._obtain(url)
            if response and response.ok and response.content_type in {"text/html", "application/xhtml+xml"}:
                parsed_url = urlsplit(response.url)
                path = parsed_url.path.lower()
                if not path.startswith(("/html/", "/papers/")):
                    self.attempts[url] += "，重定向至非正文页面"
                    continue
                identity_url = (
                    parsed_url._replace(path="/html/" + path[len("/papers/") :]).geturl()
                    if path.startswith("/papers/")
                    else response.url
                )
                if arxiv_id(identity_url) != arxiv_id(identifier):
                    self.attempts[url] += "，最终地址未核验为同一 arXiv 论文"
                    continue
                version_match = re.search(
                    rb'id="watermark[^"]*"[^>]*>\s*arXiv:([^\s<]+)',
                    response.body[:100_000],
                    re.IGNORECASE,
                )
                reported = (
                    arxiv_id(version_match[1].decode("ascii", "ignore"), versioned=True)
                    if version_match
                    else ""
                )
                if version_match and arxiv_id(reported) != arxiv_id(identifier):
                    self.attempts[url] += "，正文标识与 arXiv 论文编号不一致"
                    continue
                version = reported or arxiv_id(identity_url, versioned=True) or identifier
                doc = self._document(
                    parse_arxiv_html(
                        response.body,
                        self.work,
                        self.candidate.citing_work_id,
                        self.target_surname,
                        legacy_frozen=self.legacy_frozen,
                    ),
                    response,
                    tier,
                    "arxiv_html",
                    f"arXiv:{version} HTML",
                )
                if doc:
                    return doc
                self.attempts[url] += "，无可解析正文"
        return None

    def pdf(self, url: str, tier: str, label: str, identifier: str = "") -> ParsedCitationDoc | None:
        response = self.deferred_pdfs.pop(url, None) or self._obtain(url)
        if not response:
            return None
        actual_arxiv = arxiv_id(response.url, versioned=True)
        requested_arxiv = arxiv_id(url)
        expected_arxiv = requested_arxiv or arxiv_id(identifier)
        verified = {expected_arxiv} if expected_arxiv else self.known_preprints
        if (requested_arxiv and arxiv_id(actual_arxiv) != requested_arxiv) or (
            actual_arxiv and arxiv_id(actual_arxiv) not in verified
        ):
            self.attempts[url] += "，最终 arXiv 地址与已核验标识不符"
            return None
        if self.formal_first and tier == "L2_acl_pdf" and actual_arxiv:
            self.arxiv_redirects[url] = actual_arxiv
            self.attempts[url] = f"指向 arXiv:{actual_arxiv} 预印本"
            if _public_pdf(response):
                self.deferred_pdfs[url] = response
            return None
        if _public_pdf(response):
            if actual_arxiv:
                label = f"arXiv:{actual_arxiv} PDF"
            if self.grobid_endpoint:
                try:
                    xml = self.http.post_pdf(self.grobid_endpoint, response.body)
                except FetchError:
                    xml = None
                if xml and xml.ok:
                    parsed = parse_grobid_tei(
                        xml.body,
                        self.work,
                        self.candidate.citing_work_id,
                        self.target_surname,
                        legacy_frozen=self.legacy_frozen,
                    )
                    if doc := self._document(parsed, response, tier, "grobid", label):
                        return doc
            parsed = parse_pdf(
                response.body,
                self.work,
                self.candidate.citing_work_id,
                self.target_surname,
                legacy_frozen=self.legacy_frozen,
                legacy_pdf_headings=self.legacy_pdf_headings,
            )
            doc = self._document(parsed, response, tier, "pymupdf", label)
            if doc:
                return doc
            self.attempts[url] += "，无可解析正文"
        return None

    def _fallback(
        self, identifier: str, url: str, label: str, evidence: str, failure: str
    ) -> tuple[ParsedCitationDoc, DecisionTraceEvent] | None:
        tier = "L3_preprint_fallback"
        doc = self.html(identifier, tier) if identifier else None
        if doc is None:
            if identifier and url not in self.deferred_pdfs:
                doc = self.pdf(f"https://arxiv.org/pdf/{identifier}.pdf", tier, label, identifier)
            if doc is None:
                doc = self.pdf(url, tier, label, identifier)
        if doc is None:
            return None
        doc.fallback_notes = (
            f"正式版探测结果：{failure}。读取 {doc.version_read.read_url}。"
            "正文证据与结论限定于该公开替代版本。"
        )
        return doc, DecisionTraceEvent(
            trace_id=f"TR-{self.candidate.citing_work_id}-T3",
            target_work_id=self.work.work_id,
            citing_work_id=self.candidate.citing_work_id,
            trigger_code=TriggerCode.T3_Preprint_Fallback,
            observed_gap=f"直接来源未取得正式版正文。{failure}。",
            action_taken=evidence,
            action_result=f"成功解析 {doc.version_read.read_url}，得到 "
            f"{len(doc.paragraphs)} 段正文和 {len(doc.initial_slices)} 条初始引文切片。",
            conclusion_delta="正式版的引用用途仍无法核实，后续判断应明确限定于读取的公开替代版本。",
        )

    def run(self) -> tuple[ParsedCitationDoc, DecisionTraceEvent | None]:
        candidate = self.candidate
        identifier = arxiv_id(candidate.arxiv_id, versioned=True) or arxiv_id(candidate.doi, versioned=True)
        if identifier and not self.formal_first and (doc := self.html(identifier, "L1_arxiv_html")):
            return doc, None

        associated = {
            v.url: v.arxiv_id
            for v in candidate.merged_versions
            if v.url and v.source.startswith("openalex_preprint")
        }
        urls = [v.url for v in candidate.merged_versions if v.source == "openalex_location_pdf"]
        urls.extend((candidate.open_access_pdf_url, self.acl_pdf))
        urls.extend(v.url for v in candidate.merged_versions if v.source.endswith("_pdf"))
        if identifier and not self.formal_first:
            urls.append(f"https://arxiv.org/pdf/{identifier}.pdf")
        urls.append(self.doi_url)
        for url in dict.fromkeys(urls):
            if self.formal_first and (url in associated or arxiv_id(url)):
                associated[url] = arxiv_id(url, versioned=True) or associated.get(url, "")
                continue
            if not self.formal_first and url in associated:
                continue
            label = "ACL Anthology 开放正式版 PDF" if "aclanthology.org/" in url else "开放 PDF"
            if doc := self.pdf(url, "L2_acl_pdf", label):
                return doc, None

        formal = self.doi_url or next((url for url in urls if safe_source_url(url)), "")
        failure = (
            f"{safe_source_url(formal)}（{self.attempts.get(formal, '未获正文')}）"
            if formal
            else "未取得正式版链接"
        )
        associated = {**self.arxiv_redirects, **associated}
        if identifier:
            associated.setdefault(f"https://arxiv.org/pdf/{identifier}.pdf", identifier)
        for url, preprint_id in associated.items():
            if result := self._fallback(
                preprint_id,
                url,
                "已关联的公开预印本或作者稿",
                "读取文献索引或正式链接已关联的公开预印本或作者稿。",
                failure,
            ):
                return result

        validation = "核对题目词汇重叠度至少 0.85 且第一作者姓氏一致。"
        for preprint, preprint_id, url in _openalex_copies(candidate, self.http):
            if preprint:
                if result := self._fallback(
                    preprint_id,
                    url,
                    "OpenAlex 公开预印本或作者稿",
                    f"检索 OpenAlex 公开替代版本，{validation}",
                    failure,
                ):
                    return result
            else:
                if doc := self.pdf(url, "L2_acl_pdf", "OpenAlex 开放 PDF"):
                    return doc, None
                if redirected := self.arxiv_redirects.get(url):
                    if result := self._fallback(
                        redirected,
                        url,
                        "OpenAlex 关联的 arXiv 预印本",
                        f"检索 OpenAlex 开放版本，{validation}",
                        failure,
                    ):
                        return result
        try:
            for preprint_id, url, label in _arxiv_copies(candidate, self.http):
                if result := self._fallback(preprint_id, url, label, f"检索 arXiv，{validation}", failure):
                    return result
        except FetchError:
            pass

        notes = "已依次尝试公开通道未获全文"
        public_attempts = [
            f"{safe_url}（{status}）"
            for url, status in self.attempts.items()
            if (safe_url := safe_source_url(url))
        ]
        if public_attempts:
            notes += "。尝试结果：" + "；".join(public_attempts)
        return ParsedCitationDoc(
            citing_work_id=candidate.citing_work_id,
            target_work_id=self.work.work_id,
            has_fulltext=False,
            version_read=VersionReadInfo(
                source_tier="L4_none",
                parser_engine="none",
                read_url=safe_source_url(self.doi_url),
                version_label="无合法公开全文",
            ),
            fallback_notes=notes,
        ), None


def run_part_a_m3(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    cache: SQLiteCache,
) -> tuple[ParsedCorpusResult, list[DecisionTraceEvent]]:
    http = http_for(cache, config.api_budget.max_http_requests)
    targets = {work.work_id: work for work in selection.representative_works}
    # In legacy Stage-2 frozen replay, omit resource-only slice fallback to preserve frozen slice cache keys.
    if config.legacy_frozen_replay:
        targets = {key: work.model_copy(update={"resource_anchors": []}) for key, work in targets.items()}
    grobid = _grobid_endpoint(http) if pool.candidates else ""
    documents, traces = [], []
    for candidate in pool.candidates:
        work = targets[candidate.target_work_id]
        legacy_surname = (
            FROZEN_FIRST_SURNAMES.get(doi_id(work.doi), "") if config.legacy_frozen_replay else ""
        )
        first_surname = (
            citation_surname(work.first_author_surname)
            or legacy_surname
            or citation_surname(config.scholar_name_en)
        )
        doc, trace = _ReadCandidate(
            candidate,
            work,
            http,
            first_surname,
            grobid,
            legacy_frozen=config.legacy_frozen_replay,
            legacy_pdf_headings=config.legacy_frozen_replay or bool(config.pinned_works),
        ).run()
        documents.append(doc)
        if trace:
            traces.append(trace)
    return ParsedCorpusResult(documents=documents), traces
