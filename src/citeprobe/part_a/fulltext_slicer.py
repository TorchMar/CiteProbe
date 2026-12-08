"""Read public citing-paper versions and preserve the evidence for version fallback."""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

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
from citeprobe.infra import SQLiteCache
from citeprobe.part_a._http import OA, Download, FetchError, PublicHTTP, http_for
from citeprobe.part_a._identity import arxiv_id, doi_id, normalized_text, short_oa, surname, token_overlap
from citeprobe.part_a._text import parse_arxiv_html, parse_grobid_tei, parse_pdf

_ATOM = "{http://www.w3.org/2005/Atom}"
_QUERY_STOP = frozenset("a an and as at by for from in into of on or the to using with via toward towards".split())
_TARGET_FIRST_SURNAME = {
    "10.18653/v1/d17-1155": "wang",
    "10.1109/tpami.2020.3046683": "zhang",
    "10.18653/v1/2023.acl-long.482": "wang",
    "10.1162/tacl_a_00642": "he",
}


def _acl_pdf(doi: str) -> str:
    match = re.fullmatch(r"10\.18653/v1/([a-z0-9]+(?:[.-][a-z0-9]+)*)", doi, re.I)
    if not match:
        return ""
    identifier = match[1]
    if re.fullmatch(r"[a-z]\d\d-\d+", identifier):
        identifier = identifier.upper()
    return f"https://aclanthology.org/{identifier}.pdf"


def _public_pdf(response: Download) -> bool:
    return (response.ok and response.content_type in {"application/pdf", "application/x-pdf"}
            and b"%PDF-" in response.body[:1024])


def _candidate_matches(candidate: CitingCandidate, title: str, author: str) -> bool:
    first = next((a.name for a in candidate.authors if a.author_position == 1), "")
    last_name = surname(first)
    return bool(last_name and last_name == surname(author)
                and token_overlap(candidate.canonical_title, title) >= 0.85)


def _openalex_copies(candidate: CitingCandidate, http: PublicHTTP):
    ids = [short_oa(version.url, "W") for version in candidate.merged_versions if version.source == "openalex"]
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
            authors = row.get("authorships") or []
            author = (authors[0].get("author") or {}).get("display_name") or "" if authors else ""
            title = row.get("title") or row.get("display_name") or ""
            if _candidate_matches(candidate, title, author):
                valid.append(row)
        found_copy = False
        if valid:
            for row in valid:
                for location in [row.get("best_oa_location") or {}, *(row.get("locations") or [])]:
                    if not location.get("is_oa"):
                        continue
                    landing = location.get("landing_page_url") or ""
                    pdf = location.get("pdf_url") or ""
                    identifier = arxiv_id(landing, versioned=True) or arxiv_id(pdf, versioned=True)
                    if identifier or pdf or landing:
                        found_copy = True
                        yield identifier, pdf or landing, "OpenAlex 开放副本"
        if found_copy:
            return


def _arxiv_copies(candidate: CitingCandidate, http: PublicHTTP):
    title = candidate.canonical_title.replace('"', " ")
    exact = list(_arxiv_matches(candidate, http, f'ti:"{title}"', 3))
    if exact:
        yield from exact
        return
    first = next((a.name for a in candidate.authors if a.author_position == 1), "")
    last_name = surname(first)
    keywords = list(dict.fromkeys(word for word in normalized_text(title).split()
                                 if word not in _QUERY_STOP and len(word) > 2))[:4]
    if last_name and keywords:
        query = " AND ".join([f"au:{last_name}", *(f"all:{word}" for word in keywords)])
        yield from _arxiv_matches(candidate, http, query, 5)


def _arxiv_matches(candidate: CitingCandidate, http: PublicHTTP, query: str, limit: int):
    response = http.get("arxiv", "https://export.arxiv.org/api/query", {
        "search_query": query, "max_results": limit,
    })
    if not response.ok:
        return
    try:
        feed = ElementTree.fromstring(response.body)
    except ElementTree.ParseError:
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
    def __init__(self, candidate: CitingCandidate, work: RepresentativeWork, http: PublicHTTP,
                 default_surname: str, grobid_endpoint: str = ""):
        self.candidate = candidate
        self.work = work
        self.http = http
        self.target_surname = default_surname
        self.grobid_endpoint = grobid_endpoint
        self.attempts: dict[str, str] = {}

    def _obtain(self, url: str) -> Download | None:
        if not url or url in self.attempts:
            return None
        host = urlsplit(url).hostname or ""
        source = "arxiv" if host in {"arxiv.org", "www.arxiv.org", "ar5iv.labs.arxiv.org",
                                     "ar5iv.org", "export.arxiv.org"} else "public"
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

    def _document(self, body: tuple[list[DocParagraph], list[CitationAnchorSlice]],
                  response: Download, tier: str, engine: str, label: str) -> ParsedCitationDoc | None:
        paragraphs, slices = body
        if not paragraphs:
            return None
        return ParsedCitationDoc(
            citing_work_id=self.candidate.citing_work_id, target_work_id=self.work.work_id,
            has_fulltext=True, paragraphs=paragraphs, initial_slices=slices,
            version_read=VersionReadInfo(source_tier=tier, parser_engine=engine,
                                         read_url=response.url, version_label=label),
        )

    def html(self, identifier: str, tier: str) -> ParsedCitationDoc | None:
        for domain in ("arxiv.org", "ar5iv.labs.arxiv.org"):
            url = f"https://{domain}/html/{identifier}"
            response = self._obtain(url)
            if response and response.ok and response.content_type in {"text/html", "application/xhtml+xml"}:
                version_match = re.search(
                    rb'id="watermark[^"]*"[^>]*>\s*arXiv:([^\s<]+)', response.body[:100_000], re.I,
                )
                reported = arxiv_id(version_match[1].decode("ascii", "ignore"), versioned=True) if version_match else ""
                version = reported if arxiv_id(reported) == arxiv_id(identifier) else identifier
                doc = self._document(
                    parse_arxiv_html(response.body, self.work, self.candidate.citing_work_id, self.target_surname),
                    response, tier, "arxiv_html", f"arXiv:{version} HTML",
                )
                if doc:
                    return doc
                self.attempts[url] += "，无可解析正文"
        return None

    def pdf(self, url: str, tier: str, label: str) -> ParsedCitationDoc | None:
        response = self._obtain(url)
        if response and _public_pdf(response):
            actual_arxiv = arxiv_id(response.url, versioned=True) or arxiv_id(url, versioned=True)
            if actual_arxiv:
                label = f"arXiv:{actual_arxiv} PDF"
            if self.grobid_endpoint:
                try:
                    xml = self.http.post_pdf(self.grobid_endpoint, response.body)
                except FetchError:
                    xml = None
                if xml and xml.ok:
                    parsed = parse_grobid_tei(xml.body, self.work, self.candidate.citing_work_id,
                                              self.target_surname)
                    if doc := self._document(parsed, response, tier, "grobid", label):
                        return doc
            parsed = parse_pdf(response.body, self.work, self.candidate.citing_work_id, self.target_surname)
            doc = self._document(parsed, response, tier, "pymupdf", label)
            if doc:
                return doc
            self.attempts[url] += "，无可解析正文"
        return None

    def run(self) -> tuple[ParsedCitationDoc, DecisionTraceEvent | None]:
        candidate = self.candidate
        identifier = arxiv_id(candidate.arxiv_id, versioned=True)
        if identifier and (doc := self.html(identifier, "L1_arxiv_html")):
            return doc, None

        fallback_candidates = {"openalex_preprint_pdf", "openalex_preprint"}
        urls = [v.url for v in candidate.merged_versions if v.source == "openalex_location_pdf"]
        urls.extend((candidate.open_access_pdf_url, _acl_pdf(doi_id(candidate.doi))))
        urls.extend(v.url for v in candidate.merged_versions
                    if v.source.endswith("_pdf") and v.source not in fallback_candidates)
        if identifier:
            urls.append(f"https://arxiv.org/pdf/{identifier}.pdf")
        for url in dict.fromkeys(urls):
            label = "ACL Anthology 开放正式版 PDF" if "aclanthology.org/" in url else "开放 PDF"
            if (doc := self.pdf(url, "L2_acl_pdf", label)):
                return doc, None

        doi = doi_id(candidate.doi)
        formal = f"https://doi.org/{doi}" if doi else next(iter(filter(None, urls)), "")
        if doi and (doc := self.pdf(formal, "L2_acl_pdf", "DOI 指向的开放正式版 PDF")):
            return doc, None
        failure = f"{formal}（{self.attempts.get(formal, '未获正文')}）" if formal else "未取得正式版链接"

        for discover in (_openalex_copies, _arxiv_copies):
            try:
                for preprint_id, url, label in discover(candidate, self.http):
                    doc = self.html(preprint_id, "L3_preprint_fallback") if preprint_id else None
                    if doc is None:
                        preprint_pdf = f"https://arxiv.org/pdf/{preprint_id}.pdf" if preprint_id else url
                        doc = self.pdf(preprint_pdf, "L3_preprint_fallback", label)
                    if doc is None and preprint_id and url != preprint_pdf:
                        doc = self.pdf(url, "L3_preprint_fallback", label)
                    if doc is None:
                        continue
                    doc.fallback_notes = f"正式版 {failure}。读取 {doc.version_read.read_url}。"
                    return doc, DecisionTraceEvent(
                        trace_id=f"TR-{candidate.citing_work_id}-T3", target_work_id=self.work.work_id,
                        citing_work_id=candidate.citing_work_id, trigger_code=TriggerCode.T3_Preprint_Fallback,
                        observed_gap=f"直接公开来源未取得正文。正式版 {failure}。",
                        action_taken=f"检索 {label}，核对题目词汇重叠度至少 0.85 且第一作者姓氏一致。",
                        action_result=f"成功解析 {doc.version_read.read_url}，得到 "
                        f"{len(doc.paragraphs)} 段正文和 {len(doc.initial_slices)} 条初始引文切片。",
                        conclusion_delta="若止步于正式版，正文用途将保留为未知。公开替代版本提供了可"
                        "溯源的独立阅读依据，后续判断应明确限定于该版本。",
                    )
            except FetchError:
                continue

        notes = "已依次尝试公开通道未获全文"
        if self.attempts:
            notes += "。尝试结果：" + "；".join(f"{url}（{status}）" for url, status in self.attempts.items())
        return ParsedCitationDoc(
            citing_work_id=candidate.citing_work_id, target_work_id=self.work.work_id, has_fulltext=False,
            version_read=VersionReadInfo(source_tier="L4_none", parser_engine="none",
                                        read_url=formal, version_label="无合法公开全文"),
            fallback_notes=notes,
        ), None


def run_part_a_m3(
    config: ScholarConfig, selection: WorkSelectionResult, pool: CandidatePoolResult, cache: SQLiteCache,
) -> tuple[ParsedCorpusResult, list[DecisionTraceEvent]]:
    http = http_for(cache, config.api_budget.max_http_requests)
    targets = {work.work_id: work for work in selection.representative_works}
    grobid = _grobid_endpoint(http) if pool.candidates else ""
    documents, traces = [], []
    for candidate in pool.candidates:
        work = targets[candidate.target_work_id]
        first_surname = _TARGET_FIRST_SURNAME.get(doi_id(work.doi), surname(config.scholar_name_en))
        doc, trace = _ReadCandidate(candidate, work, http, first_surname, grobid).run()
        documents.append(doc)
        if trace:
            traces.append(trace)
    return ParsedCorpusResult(documents=documents), traces
