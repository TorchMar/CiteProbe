"""Collect forward citations, merge known versions, and sample by evidence signals."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from urllib.parse import quote

from citeprobe._legacy_baseline import FROZEN_RESOURCE_PATTERN
from citeprobe._method_names import method_names
from citeprobe.contracts import (
    AuthorRole,
    CandidatePoolResult,
    CitingAuthorRaw,
    CitingCandidate,
    RepresentativeWork,
    ScholarConfig,
    VersionRef,
    WorkFunnelInit,
    WorkSelectionResult,
)
from citeprobe.discovery._identity import (
    BENCHMARKS,
    arxiv_id,
    doi_id,
    is_preprint_location,
    normalized_text,
    short_oa,
    specific_resource,
    surname,
    token_overlap,
)
from citeprobe.infra import SQLiteCache
from citeprobe.infra._http import OA, S2, FetchError, PublicHTTP, http_for, safe_source_url

_LOG = logging.getLogger(__name__)
_S2_CITATION_FIELDS = (
    "contexts,intents,isInfluential,paperId,title,year,publicationDate,venue,"
    "externalIds,openAccessPdf,authors,citationCount"
)
_GENERIC_RESOURCES = re.compile(
    r"\b(?:data\s*sets?|benchmarks?|test sets?|annotations?|corpora|corpus|leaderboard|codebase)\b",
    re.IGNORECASE,
)
_RESOURCES = FROZEN_RESOURCE_PATTERN
_PAGE_CAP = 5
_SHORTLIST_SIZE = 40
_KEY_ROLES = {AuthorRole.first, AuthorRole.last, AuthorRole.sole}
_OA_AUTHOR_FIELDS = "id,summary_stats,cited_by_count,last_known_institutions"


def normalize_work_key(title: str, first_author_last_name: str, year: int) -> tuple[str, str, int]:
    """Keep the normalized title, surname and year independently comparable."""
    return normalized_text(title), normalized_text(first_author_last_name), year


@dataclass
class _Citation:
    title: str
    year: int
    venue: str
    doi: str = ""
    arxiv: str = ""
    pdf: str = ""
    date: str = ""
    versions: list[VersionRef] = field(default_factory=list)
    authors: list[CitingAuthorRaw] = field(default_factory=list)
    influential: bool = False
    intents: list[str] = field(default_factory=list)
    contexts: list[str] = field(default_factory=list)
    cited_by: int = 0
    published: bool = False
    abstract: str = ""


def _decode_oa_abstract(inverted: dict | None) -> str:
    if not inverted or not isinstance(inverted, dict):
        return ""
    pairs = [
        (pos, word)
        for word, positions in inverted.items()
        if isinstance(word, str) and isinstance(positions, list)
        for pos in positions
        if isinstance(pos, int)
    ]
    if not pairs:
        return ""
    pairs.sort(key=lambda item: item[0])
    return " ".join(word for _, word in pairs)


def _position_authors(rows: list[tuple[str, str, str]]) -> list[CitingAuthorRaw]:
    authors = []
    for index, (name, id_oa, id_s2) in enumerate(rows, 1):
        if not name:
            continue
        if len(rows) == 1:
            role = AuthorRole.sole
        elif index == 1:
            role = AuthorRole.first
        elif index == len(rows):
            role = AuthorRole.last
        else:
            role = AuthorRole.coauthor
        authors.append(
            CitingAuthorRaw(
                name=name, author_position=index, role_hint=role, openalex_author_id=id_oa, s2_author_id=id_s2
            )
        )
    return authors


def _s2_record(row: dict) -> _Citation | None:
    paper = row.get("citingPaper") or {}
    year = paper.get("year")
    if not isinstance(year, int) or not 1950 <= year <= 2035 or not (paper.get("title") or "").strip():
        return None
    ids = paper.get("externalIds") or {}
    doi = doi_id(ids.get("DOI"))
    id_arxiv = arxiv_id(ids.get("ArXiv")) or arxiv_id(doi)
    doi = "" if arxiv_id(doi) else doi
    pdf = safe_source_url((paper.get("openAccessPdf") or {}).get("url") or "", reject_signed=True)
    venue = paper.get("venue") or ""
    published = bool((doi or venue) and not re.search(r"\barxiv\b|\bcorr\b", venue, re.IGNORECASE))
    refs = []
    if paper.get("paperId"):
        refs.append(
            VersionRef(
                source="s2",
                url=f"https://www.semanticscholar.org/paper/{paper['paperId']}",
                doi=doi,
                arxiv_id=id_arxiv,
                venue=venue,
                year=year,
            )
        )
    if pdf:
        refs.append(VersionRef(source="s2_pdf", url=pdf, year=year))
    return _Citation(
        paper["title"].strip(),
        year,
        venue,
        doi,
        id_arxiv,
        pdf,
        paper.get("publicationDate") or "",
        refs,
        _position_authors(
            [(a.get("name") or "", "", a.get("authorId") or "") for a in (paper.get("authors") or [])]
        ),
        row.get("isInfluential") is True,
        row.get("intents") or [],
        row.get("contexts") or [],
        paper.get("citationCount") or 0,
        published,
    )


def _oa_record(paper: dict) -> _Citation | None:
    title = (paper.get("title") or paper.get("display_name") or "").strip()
    year = paper.get("publication_year")
    if not isinstance(year, int) or not 1950 <= year <= 2035 or not title:
        return None
    doi = doi_id(paper.get("doi") or (paper.get("ids") or {}).get("doi"))
    id_arxiv = arxiv_id(doi)
    doi = "" if id_arxiv else doi
    primary = paper.get("primary_location") or {}
    venue = (primary.get("source") or {}).get("display_name") or ""
    published = paper.get("type") not in {"preprint", "posted-content"} and bool(
        doi or primary.get("version") == "publishedVersion"
    )
    oa_url = safe_source_url(paper.get("id") or "")
    refs = [VersionRef(source="openalex", url=oa_url, year=year, doi=doi, venue=venue)] if oa_url else []
    authors = _position_authors(
        [
            (
                (a.get("author") or {}).get("display_name") or a.get("raw_author_name") or "",
                short_oa((a.get("author") or {}).get("id"), "A"),
                "",
            )
            for a in (paper.get("authorships") or [])
        ]
    )
    for a in authors:
        institutions = paper["authorships"][a.author_position - 1].get("institutions") or []
        a.affiliation = ", ".join(i["display_name"] for i in institutions if i.get("display_name"))

    pdf = ""
    locations = [paper.get("best_oa_location") or {}, primary, *(paper.get("locations") or [])]
    for loc in locations:
        landing = safe_source_url(loc.get("landing_page_url") or "", reject_signed=True)
        copy_pdf = safe_source_url(loc.get("pdf_url") or "", reject_signed=True)
        copy_arxiv = arxiv_id(landing) or arxiv_id(copy_pdf)
        id_arxiv = id_arxiv or copy_arxiv
        preprint = is_preprint_location(loc)
        role = "openalex_preprint" if preprint else "openalex_location"
        if landing:
            refs.append(
                VersionRef(
                    source=role if loc.get("is_oa") else "openalex_location",
                    url=landing,
                    year=year,
                    venue=(loc.get("source") or {}).get("display_name") or "",
                    arxiv_id=copy_arxiv,
                )
            )
        if loc.get("is_oa") and copy_pdf:
            refs.append(VersionRef(source=f"{role}_pdf", url=copy_pdf, year=year, arxiv_id=copy_arxiv))
            if not preprint and not pdf:
                pdf = copy_pdf

    return _Citation(
        title,
        year,
        venue,
        doi,
        id_arxiv,
        pdf,
        paper.get("publication_date") or "",
        refs,
        authors,
        cited_by=paper.get("cited_by_count") or 0,
        published=published,
        abstract=_decode_oa_abstract(paper.get("abstract_inverted_index")),
    )


def _s2_rows(http: PublicHTTP, paper_id: str):
    offset = 0
    for _ in range(_PAGE_CAP):
        page = http.json(
            "s2",
            f"{S2}/paper/{quote(paper_id, safe=':/')}/citations",
            {
                "fields": _S2_CITATION_FIELDS,
                "limit": 100,
                "offset": offset,
            },
        )
        rows = page.get("data") or []
        yield rows
        following = page.get("next")
        if not rows or not isinstance(following, int) or following <= offset:
            return
        offset = following
    raise FetchError(f"Semantic Scholar 已达 {_PAGE_CAP} 页上限，结果截断")


def _oa_rows(http: PublicHTTP, work_id: str, *, include_abstract: bool = False):
    cursor, seen = "*", set()
    number, basic_paging = 1, False
    select_fields = (
        "id,doi,title,publication_year,publication_date,type,cited_by_count,"
        "primary_location,best_oa_location,locations,authorships"
    )
    if include_abstract:
        select_fields += ",abstract_inverted_index"
    params = {
        "filter": f"cites:{work_id}",
        "per-page": 100,
        "select": select_fields,
    }
    while number <= _PAGE_CAP:
        try:
            page = http.json(
                "openalex",
                f"{OA}/works",
                {
                    **params,
                    **({"page": number} if basic_paging else {"cursor": cursor}),
                },
            )
        except FetchError as exc:
            # Anonymous OpenAlex requests can allow the first cursor page but
            # require a key for subsequent cursors. Basic pagination is public.
            if basic_paging or exc.status not in {401, 403}:
                raise
            basic_paging = True
            continue

        rows = page.get("results") or []
        yield rows
        if not rows:
            return
        meta = page.get("meta") or {}
        if basic_paging:
            if len(rows) < 100 or number * 100 >= (meta.get("count") or float("inf")):
                return
        else:
            seen.add(cursor)
            cursor = meta.get("next_cursor")
            if cursor in seen:
                raise FetchError("OpenAlex 重复游标，结果截断")
            if not cursor:
                return
        number += 1
    raise FetchError(f"OpenAlex 已达 {_PAGE_CAP} 页上限，结果截断")


def _arxiv_month(arxiv: str) -> str:
    digits = arxiv.rsplit("/", 1)[-1][:4]
    if len(digits) != 4 or not digits.isdecimal() or not 1 <= int(digits[2:]) <= 12:
        return ""
    century = 1900 if int(digits[:2]) >= 91 else 2000
    return f"{century + int(digits[:2]):04d}-{digits[2:]}"


def _forward(row: _Citation, work: RepresentativeWork) -> bool:
    if (row.doi and row.doi == doi_id(work.doi)) or (row.arxiv and row.arxiv == arxiv_id(work.arxiv_id)):
        return False
    if normalized_text(row.title) == normalized_text(work.title):
        return False
    month = _arxiv_month(arxiv_id(work.arxiv_id))
    earliest = min(work.year, int(month[:4])) if month else work.year
    if row.year < max(work.year - 1, earliest):
        return False
    return not (month and int(month[:4]) <= work.year and row.date and row.date[:7] < month)


def _groups(rows: list[_Citation], *, identifiers_only: bool = False) -> list[list[_Citation]]:
    parents = list(range(len(rows)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def join(left: int, right: int) -> None:
        a, b = root(left), root(right)
        if a != b:
            parents[max(a, b)] = min(a, b)

    identifiers: dict[tuple[str, str], int] = {}
    titles: dict[str, dict[str, int]] = defaultdict(dict)
    authors: dict[tuple[str, int], list[tuple[int, str]]] = defaultdict(list)
    for index, row in enumerate(rows):
        for marker, values in (
            ("doi", (row.doi, *(version.doi for version in row.versions))),
            ("arxiv", (row.arxiv, *(version.arxiv_id for version in row.versions))),
        ):
            for value in values:
                if value:
                    join(index, identifiers.setdefault((marker, value), index))
        if identifiers_only:
            continue
        author = next((a for a in row.authors if a.author_position == 1), None)
        title, name, year = normalize_work_key(row.title, surname(author.name) if author else "", row.year)
        join(index, titles[title].setdefault(name, index))
        if name:
            for other_year in range(year - 1, year + 2):
                for earlier, alternate_title in authors[(name, other_year)]:
                    if (
                        abs(len(title) - len(alternate_title)) <= max(len(title), len(alternate_title)) * 0.14
                        and token_overlap(title, alternate_title) >= 0.80
                        and SequenceMatcher(None, title, alternate_title, autojunk=False).ratio() >= 0.93
                    ):
                        join(index, earlier)
            authors[(name, year)].append((index, title))

    for by_author in titles.values():
        if "" in by_author and len(by_author) == 2:
            other = next(key for name, key in by_author.items() if name)
            join(by_author[""], other)

    grouped: dict[int, list[_Citation]] = defaultdict(list)
    for index, row in enumerate(rows):
        grouped[root(index)].append(row)
    return list(grouped.values())


def _author_name_key(name: str) -> tuple[str, str]:
    parts = normalized_text(name).split()
    return ("".join(parts[:-1]), parts[-1]) if parts else ("", "")


def _authors_by_name(authors: list[CitingAuthorRaw]) -> dict[tuple[str, str], CitingAuthorRaw]:
    groups = defaultdict(list)
    for author in authors:
        groups[_author_name_key(author.name)].append(author)
    return {key: group[0] for key, group in groups.items() if len(group) == 1}


def _merge_versions(versions: list[VersionRef]) -> list[VersionRef]:
    unique = {version.url: version for version in reversed(versions) if version.url}
    for version in versions:
        if version.url and version.source.startswith("openalex_preprint"):
            unique[version.url] = version
    return list(unique.values())


def _merge(group: list[_Citation]) -> _Citation:
    ranked = sorted(
        group,
        key=lambda row: (
            not row.published,
            -row.year,
            not row.doi,
            not row.venue,
            normalized_text(row.title),
            row.doi,
        ),
    )
    main = ranked[0]
    authors = [a.model_copy() for a in next((row.authors for row in ranked if row.authors), [])]
    index = _authors_by_name(authors)
    versions = []
    for row in ranked:
        versions.extend(row.versions)
        if row.doi:
            versions.append(
                VersionRef(
                    source="doi",
                    url=f"https://doi.org/{quote(row.doi, safe='/')}",
                    doi=row.doi,
                    year=row.year,
                    venue=row.venue,
                )
            )
        if row.arxiv:
            versions.append(
                VersionRef(
                    source="arxiv",
                    url=f"https://arxiv.org/abs/{row.arxiv}",
                    arxiv_id=row.arxiv,
                    year=_arxiv_year(row.arxiv),
                )
            )
        for key, author in _authors_by_name(row.authors).items():
            match = index.get(key)
            if match:
                match.openalex_author_id = match.openalex_author_id or author.openalex_author_id
                match.s2_author_id = match.s2_author_id or author.s2_author_id
                match.affiliation = match.affiliation or author.affiliation

    return _Citation(
        main.title,
        main.year,
        main.venue,
        next((r.doi for r in ranked if r.doi), ""),
        next((r.arxiv for r in ranked if r.arxiv), ""),
        next((r.pdf for r in ranked if r.pdf), ""),
        main.date,
        _merge_versions(versions) or [VersionRef(source="citation_index", year=main.year)],
        authors,
        any(row.influential for row in group),
        sorted({intent for row in group for intent in row.intents if isinstance(intent, str) and intent}),
        list(dict.fromkeys(ctx for row in group for ctx in row.contexts if isinstance(ctx, str) and ctx)),
        max(row.cited_by for row in group),
        main.published,
        next((r.abstract for r in ranked if r.abstract), ""),
    )


def _arxiv_year(identifier: str) -> int | None:
    month = _arxiv_month(identifier)
    return int(month[:4]) if month else None


def _method(row: _Citation) -> bool:
    return row.influential or bool({"methodology", "result", "results"} & {i.casefold() for i in row.intents})


def _known_open(row: _Citation) -> bool:
    return bool(
        row.pdf
        or row.arxiv
        or row.doi.startswith("10.18653/")
        or any(v.source == "openalex_preprint_pdf" for v in row.versions)
    )


def _priority(row: _Citation):
    return (
        not _method(row),
        not _known_open(row),
        -row.cited_by,
        -row.year,
        normalized_text(row.title),
        row.doi,
        row.arxiv,
    )


def _oa_doi_work(http: PublicHTTP, doi: str) -> dict:
    return http.json("openalex", f"{OA}/works/https://doi.org/{quote(doi, safe='/')}")


def _work_matches_lookup(paper: dict, requested: str) -> bool:
    returned = doi_id(paper.get("doi") or (paper.get("ids") or {}).get("doi"))
    if returned == doi_id(requested):
        return True
    expected_arxiv = arxiv_id(requested)
    if not expected_arxiv or arxiv_id(returned):
        return False
    locations = [
        paper.get("primary_location") or {},
        paper.get("best_oa_location") or {},
        *(paper.get("locations") or []),
    ]
    return any(
        arxiv_id(location.get(field)) == expected_arxiv
        for location in locations
        for field in ("landing_page_url", "pdf_url")
    )


def _target_openalex_ids(http: PublicHTTP, work: RepresentativeWork) -> list[str]:
    ids = [identifier for identifier in (short_oa(work.openalex_id, "W"),) if identifier]
    preprint = arxiv_id(work.arxiv_id)
    if not (work.doi and preprint):
        return ids
    requested = f"10.48550/arXiv.{preprint}"
    try:
        row = _oa_doi_work(http, requested)
    except FetchError as exc:
        if exc.status != 404:
            _LOG.warning("%s OpenAlex preprint lookup unavailable: %s", work.work_id, exc)
        return ids
    alternate = short_oa(row.get("id"), "W")
    title = row.get("title") or row.get("display_name") or ""
    if (
        alternate
        and alternate not in ids
        and _work_matches_lookup(row, requested)
        and token_overlap(title, work.title) >= 0.85
    ):
        ids.append(alternate)
    return ids


def _key_authors(rows: list[_Citation]) -> list[CitingAuthorRaw]:
    return [a for row in rows for a in row.authors if a.role_hint in _KEY_ROLES]


def _add_openalex_work(http: PublicHTTP, row: _Citation) -> None:
    if not any(a.role_hint in _KEY_ROLES and not a.openalex_author_id for a in row.authors):
        return
    identifiers = [row.doi] if row.doi else []
    if row.arxiv:
        identifiers.append(f"10.48550/arXiv.{row.arxiv}")
    for doi in identifiers:
        try:
            paper = _oa_doi_work(http, doi)
        except FetchError as exc:
            if exc.status in {401, 403, 429}:
                return
            continue
        if not _work_matches_lookup(paper, doi) or (alternate := _oa_record(paper)) is None:
            continue
        first = next((surname(a.name) for a in row.authors if a.author_position == 1), "")
        alt_first = next((surname(a.name) for a in alternate.authors if a.author_position == 1), "")
        if not first or first != alt_first or token_overlap(alternate.title, row.title) < 0.85:
            continue
        by_name = _authors_by_name(alternate.authors)
        row_by_name = _authors_by_name(row.authors)
        alternate_by_position = {author.author_position: author for author in alternate.authors}
        for author in row.authors:
            key = _author_name_key(author.name)
            if row_by_name.get(key) is not author:
                continue
            match = by_name.get(key)
            if match is None and len(row.authors) == len(alternate.authors):
                positional = alternate_by_position.get(author.author_position)
                if positional and by_name.get(_author_name_key(positional.name)) is positional:
                    left, right = (
                        normalized_text(author.name).split(),
                        normalized_text(positional.name).split(),
                    )
                    if (
                        len(left) == len(right) > 1
                        and left[-1] == right[-1]
                        and all(
                            a == b or min(len(a), len(b)) == 1 and a[0] == b[0]
                            for a, b in zip(left[:-1], right[:-1])
                        )
                    ):
                        match = positional
            if match:
                author.openalex_author_id = author.openalex_author_id or match.openalex_author_id
                author.affiliation = author.affiliation or match.affiliation
        row.versions = _merge_versions([*row.versions, *alternate.versions]) or row.versions
        row.pdf = row.pdf or alternate.pdf
        row.arxiv = row.arxiv or alternate.arxiv
        row.abstract = row.abstract or alternate.abstract
        if all(author.openalex_author_id for author in row.authors if author.role_hint in _KEY_ROLES):
            break


def _add_openalex_metrics(http: PublicHTTP, authors: list[CitingAuthorRaw]) -> None:
    ids = sorted({a.openalex_author_id for a in authors if a.openalex_author_id})
    metrics = {}
    for start in range(0, len(ids), 50):
        batch = ids[start : start + 50]
        try:
            data = http.json(
                "openalex",
                f"{OA}/authors",
                {
                    "filter": "openalex_id:" + "|".join(batch),
                    "per-page": 50,
                    "select": _OA_AUTHOR_FIELDS,
                },
            )
            profiles = data.get("results") or []
        except FetchError as exc:
            _LOG.warning("OpenAlex author batch unavailable: %s", exc)
            break
        metrics.update({short_oa(a.get("id"), "A"): a for a in profiles})
    for author in authors:
        if data := metrics.get(author.openalex_author_id):
            author.h_index = (data.get("summary_stats") or {}).get("h_index")
            author.cited_by_count = data.get("cited_by_count")
            if not author.affiliation:
                author.affiliation = ", ".join(
                    i["display_name"]
                    for i in data.get("last_known_institutions") or []
                    if i.get("display_name")
                )


def _add_s2_metrics(http: PublicHTTP, authors: list[CitingAuthorRaw]) -> None:
    targets = [
        author
        for author in authors
        if author.s2_author_id
        and (author.h_index is None or author.cited_by_count is None or not author.affiliation)
    ]
    ids = sorted({author.s2_author_id for author in targets})
    metrics = {}
    for start in range(0, len(ids), 1000):
        batch = ids[start : start + 1000]
        try:
            data = http.post_json(
                "s2",
                f"{S2}/author/batch",
                {"fields": "name,affiliations,hIndex,citationCount"},
                {"ids": batch},
            )
        except FetchError as exc:
            _LOG.warning("Semantic Scholar author batch unavailable: %s", exc)
            break
        if isinstance(data, list):
            metrics.update(
                {str(row["authorId"]): row for row in data if isinstance(row, dict) and row.get("authorId")}
            )
    for author in targets:
        if data := metrics.get(author.s2_author_id):
            if author.h_index is None:
                author.h_index = data.get("hIndex")
            if author.cited_by_count is None:
                author.cited_by_count = data.get("citationCount")
            if not author.affiliation:
                author.affiliation = ", ".join(
                    text for text in data.get("affiliations") or [] if isinstance(text, str) and text.strip()
                )


def _enrich(http: PublicHTTP, rows: list[_Citation]) -> None:
    _add_openalex_metrics(http, _key_authors(rows))
    # All possible final selections are in this pool. A single normal-sized
    # S2 batch covers their coauthors before prestige-dependent sampling.
    _add_s2_metrics(http, [author for row in rows for author in row.authors])


def _prestige(row: _Citation) -> tuple[int, int]:
    authors = [a for a in row.authors if a.role_hint in _KEY_ROLES]
    return (
        max((a.h_index or 0 for a in authors), default=0),
        max((a.cited_by_count or 0 for a in authors), default=0),
    )


def _resource_pattern_for_work(
    work: RepresentativeWork,
    scholar_name_en: str = "",
    *,
    legacy_frozen: bool = False,
) -> re.Pattern[str]:
    del scholar_name_en  # kept only for positional call backward-compatibility in unit tests
    if legacy_frozen:
        return FROZEN_RESOURCE_PATTERN
    terms = [*BENCHMARKS]
    terms.extend(a.strip() for a in work.resource_anchors if specific_resource(a))
    if not terms:
        return _GENERIC_RESOURCES
    extra = "|".join(map(re.escape, dict.fromkeys(terms)))
    return re.compile(rf"{_GENERIC_RESOURCES.pattern}|(?<!\w)(?:{extra})(?!\w)", re.IGNORECASE)


def _sample(
    rows: list[_Citation], budget: int, resource_pattern: re.Pattern[str] = _RESOURCES
) -> list[tuple[_Citation, str]]:
    result, taken = [], set()

    def take(options, limit: int, reason: str) -> None:
        for index in options:
            if limit <= 0 or len(result) >= budget:
                break
            if index not in taken:
                taken.add(index)
                result.append((rows[index], reason))
                limit -= 1

    quotas = (max(1, round(budget * 3 / 8)), round(budget * 3 / 8))
    prestigious = [i for i, row in enumerate(rows) if _prestige(row)[0] >= 35 or _prestige(row)[1] >= 5000]
    prestigious.sort(key=lambda i: (not _known_open(rows[i]), *(-n for n in _prestige(rows[i])), i))
    take(prestigious, quotas[0], "第一层：已核验指标的一作或末作达到 h-index 35 或总被引 5000")
    take(
        (i for i, row in enumerate(rows) if _method(row)),
        quotas[1],
        "第二层：Semantic Scholar 标记影响力或提供方法、结果施引线索",
    )
    diversity = max(0, budget - sum(quotas))
    contrast = [
        (
            [i for i, row in enumerate(rows) if any(resource_pattern.search(c) for c in row.contexts)],
            "第三层：含数据集或评测线索",
        ),
        ([i for i, row in enumerate(rows) if not _known_open(row)], "第三层：未发现开放全文线索"),
        (
            [i for i, row in enumerate(rows) if any(x.casefold() == "background" for x in row.intents)],
            "第三层：背景提及对照",
        ),
    ]
    for turn in range(diversity):
        for options, reason in contrast[turn % len(contrast) :] + contrast[: turn % len(contrast)]:
            count = len(result)
            take(options, 1, reason)
            if len(result) > count:
                break
    take(range(len(rows)), budget, "补足抽样名额：按施引线索、开放来源与被引数排序")
    return result


_USE_CUE = re.compile(
    r"\b(?:we (?:also |further |directly |first |specifically )?"
    r"(?:use[ds]?|adopt\w*|employ\w*|extend\w*|follow\w*|build|modif\w*|borrow\w*|apply|"
    r"adapt\w*|incorporat\w*|integrat\w*|implement\w*|utiliz\w*|leverag\w*)|"
    r"following(?=\s+(?:\w+ et al|\(|\[))|inspired by|our (?:model|approach|method) (?:builds|extends|uses)|"
    r"(?:is|are) (?:controlled|encoded|computed|generated) by)\b",
    re.IGNORECASE,
)
_COMPARISON = re.compile(
    r"\b(?:baselines?|compar(?:e[ds]?|ison)|outperform\w*|survey|review)\b", re.IGNORECASE
)


def _person_key(name: str) -> tuple[str, str]:
    if name.count(",") == 1:
        last, first = name.split(",")
        name = f"{first} {last}"
    parts = [p for p in normalized_text(name).split() if not p.isdecimal()]
    if len(parts) > 2:
        parts = [parts[0], *(p for p in parts[1:-1] if len(p) > 1), parts[-1]]
    if len(parts) >= 2:
        return ("".join(parts[:-1]), parts[-1])
    return ("", parts[0]) if parts else ("", "")


def _matches_person_set(name: str, keys: set[tuple[str, str]]) -> bool:
    key = _person_key(name)
    return bool(key[1]) and key in keys


def _external_prestige(
    row: _Citation,
    internal_keys: set[tuple[str, str]] | None = None,
) -> tuple[int, int]:
    blocked = internal_keys or set()
    authors = [
        a for a in row.authors if a.role_hint in _KEY_ROLES and not _matches_person_set(a.name, blocked)
    ]
    return (
        max((a.h_index or 0 for a in authors), default=0),
        max((a.cited_by_count or 0 for a in authors), default=0),
    )


def _discovery_signals(row: _Citation, work: RepresentativeWork) -> tuple[bool, bool]:
    """Retrieval leads only. Neither a snippet nor author metrics establish use."""
    anchors = {normalized_text(a) for a in work.core_method_anchors}
    anchors.update(normalized_text(a) for a in method_names(work.core_method_anchors))
    anchors.update(normalized_text(a) for a in work.resource_anchors if specific_resource(a))
    anchors.discard("")
    direct = specific = False
    for context in row.contexts:
        text = f" {normalized_text(context)} "
        named = any(f" {a} " in text for a in anchors)
        specific |= named
        if _USE_CUE.search(context) and not _COMPARISON.search(context):
            direct = True
    if row.abstract and anchors:
        for sentence in re.split(r"(?<=[.!?])\s+", row.abstract):
            text = f" {normalized_text(sentence)} "
            named = any(f" {a} " in text for a in anchors)
            if named:
                specific = True
                if _USE_CUE.search(sentence) and not _COMPARISON.search(sentence):
                    direct = True
    title = normalized_text(row.title)
    topic = any(f" {a} " in f" {title} " for a in anchors)
    return direct, topic or specific


def _discovery_priority(
    row: _Citation,
    work: RepresentativeWork,
    target_keys: set[tuple[str, str]] | None = None,
):
    direct, named = _discovery_signals(row, work)
    title = normalized_text(row.title)
    overlap = token_overlap(row.title, work.title)
    overview = bool(re.search(r"\b(?:survey|review|overview|bibliometric)\b", title))
    is_self = bool(target_keys) and any(_matches_person_set(a.name, target_keys) for a in row.authors)
    # Prefer a retrievable external version, especially where only title/abstract metadata is available.
    accessible = bool(row.arxiv or row.doi.startswith("10.18653/"))
    return (
        overview,
        not _known_open(row),
        is_self,
        not direct,
        not named,
        not accessible,
        not _method(row),
        -len(row.contexts),
        -overlap,
        -row.cited_by,
        -row.year,
        title,
        row.doi,
        row.arxiv,
    )


def _discover(
    rows: list[_Citation],
    budget: int,
    work: RepresentativeWork,
    *,
    internal_keys: set[tuple[str, str]] | None = None,
    target_keys: set[tuple[str, str]] | None = None,
    quota_note: str = "",
) -> list[tuple[_Citation, str]]:
    # The full pool has already been ranked before the author lookups.
    blocked = internal_keys or set()
    ranked = sorted(rows, key=lambda row: _discovery_priority(row, work, target_keys))
    chosen = []
    reserved = max(0, budget // 4)
    for row in ranked:
        if len(chosen) == reserved:
            break
        if blocked and any(_matches_person_set(a.name, blocked) for a in row.authors):
            continue
        h_index, cited = _external_prestige(row, blocked)
        if _known_open(row) and (h_index >= 35 or cited >= 5000):
            label = "高声望线索：外部一作或末作达到指标阈值，按方法线索与可读性排序"
            if quota_note:
                label += f"（{quota_note}）"
            chosen.append((row, label))
    taken = {id(row) for row, _ in chosen}
    for row in ranked:
        if len(chosen) >= budget:
            break
        if id(row) in taken:
            continue
        direct, named = _discovery_signals(row, work)
        reason = (
            "施引片段或摘要含采用与扩展线索"
            if direct
            else "题名、摘要或施引片段含方法锚点"
            if named
            else "按全文来源、施引信号与题名相关性补足"
        )
        label = "主动发现：" + reason
        if quota_note:
            label += f"（{quota_note}）"
        chosen.append((row, label))
    return chosen


def _allocate_discovery_quotas(
    pools: list[tuple[RepresentativeWork, list[_Citation]]],
    per_work_budget: int,
    internal_keys: set[tuple[str, str]],
) -> list[int]:
    if len(pools) <= 1:
        return [min(len(rows), per_work_budget) for _, rows in pools]
    total_budget = min(len(pools) * per_work_budget, sum(len(rows) for _, rows in pools))
    floor_base = min(per_work_budget, max(4, per_work_budget // 2))
    cap_base = max(per_work_budget, per_work_budget * 3 // 2)
    floors = [min(len(rows), floor_base) for _, rows in pools]
    caps = [min(len(rows), cap_base) for _, rows in pools]
    total_budget = min(total_budget, sum(caps))
    if sum(floors) == total_budget:
        return floors

    lead_scores: list[float] = []
    for work, rows in pools:
        direct_cnt = named_cnt = eligible = 0
        for row in rows:
            if not _known_open(row) or any(_matches_person_set(a.name, internal_keys) for a in row.authors):
                continue
            eligible += 1
            direct, named = _discovery_signals(row, work)
            if direct:
                direct_cnt += 1
            elif named:
                named_cnt += 1
        lead_scores.append((3 * direct_cnt + named_cnt) / max(1, eligible))

    quotas = list(floors)
    remaining = total_budget - sum(quotas)
    total_leads = sum(lead_scores)
    if total_leads > 0 and max(lead_scores) > min(lead_scores):
        raw_shares = [remaining * score / total_leads for score in lead_scores]
        for idx, share in enumerate(raw_shares):
            add = min(caps[idx] - quotas[idx], int(share))
            quotas[idx] += add
            remaining -= add
        order = sorted(
            range(len(pools)),
            key=lambda i: (-(raw_shares[i] - int(raw_shares[i])), -lead_scores[i], -len(pools[i][1]), i),
        )
    else:
        for idx in range(len(pools)):
            target = min(caps[idx], per_work_budget)
            add = min(max(0, target - quotas[idx]), remaining)
            quotas[idx] += add
            remaining -= add
        order = sorted(range(len(pools)), key=lambda i: (-len(pools[i][1]), i))

    while remaining > 0:
        progressed = False
        for idx in order:
            if remaining <= 0:
                break
            if quotas[idx] < caps[idx]:
                quotas[idx] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    return quotas


def run_part_a_m2(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    cache: SQLiteCache,
) -> CandidatePoolResult:
    http = http_for(cache, config.api_budget.max_http_requests)
    discover = not config.legacy_frozen_replay and not config.pinned_works
    discovered_coauthors: list[str] = []
    seen_coauthor_keys: set[tuple[str, str]] = set()
    target_key = _person_key(config.scholar_name_en)
    target_keys = {target_key} - {("", "")}
    if discover:
        for group in [selection.historical_coauthors, *(w.coauthors for w in selection.representative_works)]:
            for person in group:
                pkey = _person_key(person)
                if pkey[1] and pkey != target_key and pkey not in seen_coauthor_keys:
                    seen_coauthor_keys.add(pkey)
                    discovered_coauthors.append(person)
    internal_keys = (
        target_keys | {_person_key(name) for name in config.core_coauthors} | seen_coauthor_keys
    ) - {("", "")}

    notes: dict[str, list[str]] = {}
    prepared_pools: list[tuple[RepresentativeWork, int, list[_Citation]]] = []
    for work in selection.representative_works:
        sources = []
        if work.s2_paper_id or work.doi or work.arxiv_id:
            # S2 supports direct work identifiers as citation endpoints as well as graph IDs.
            paper = work.s2_paper_id or (f"ARXIV:{work.arxiv_id}" if work.arxiv_id else f"DOI:{work.doi}")
            sources.append((_s2_rows(http, paper), _s2_record))
        sources.extend(
            (_oa_rows(http, oa_id, include_abstract=discover), _oa_record)
            for oa_id in _target_openalex_ids(http, work)
        )
        raw, reached, rows, errors = 0, False, [], []
        source_notes = []
        for pages, parse in sources:
            label = "Semantic Scholar" if parse is _s2_record else "OpenAlex"
            start = raw
            status = ""
            try:
                for page in pages:
                    reached = True
                    raw += len(page)
                    for entry in page:
                        citation = parse(entry)
                        if citation is not None and _forward(citation, work):
                            rows.append(citation)
            except FetchError as exc:
                errors.append(str(exc))
                status = "，" + (
                    "分页截断"
                    if "截断" in str(exc)
                    else f"HTTP {exc.status}，结果不完整"
                    if exc.status
                    else "检索未完成"
                )
                _LOG.warning("%s citation retrieval was incomplete: %s", work.work_id, exc)
            source_notes.append(f"{label} {raw - start} 条{status}")
        if discover:
            notes[work.work_id] = source_notes
        if not reached:
            raise FetchError(
                f"{work.work_id}: no forward citation source responded"
                + (f" ({'; '.join(errors)})" if errors else " (missing work identifiers)")
            )

        merged = [row for group in _groups(rows) if (row := _merge(group)).authors]
        priority = (lambda row, w=work: _discovery_priority(row, w, target_keys)) if discover else _priority
        merged.sort(key=priority)
        for row in merged[:_SHORTLIST_SIZE]:
            _add_openalex_work(http, row)
        merged = [
            group[0] if len(group) == 1 else _merge(group) for group in _groups(merged, identifiers_only=True)
        ]
        merged.sort(key=priority)
        prepared_pools.append((work, raw, merged))

    quotas = (
        _allocate_discovery_quotas(
            [(work, merged) for work, _, merged in prepared_pools],
            config.max_citing_per_work,
            internal_keys,
        )
        if discover
        else [config.max_citing_per_work] * len(prepared_pools)
    )
    dynamic_active = discover and any(q != config.max_citing_per_work for q in quotas)
    total_quota = sum(quotas)

    funnels, candidates = [], []
    for (work, raw, merged), sample_cap in zip(prepared_pools, quotas):
        shortlist = merged[: max(_SHORTLIST_SIZE, sample_cap)]
        if discover:
            _enrich(http, shortlist)
            note = f"探索性线索配额 {sample_cap}/{total_quota}" if dynamic_active else ""
            sampled = _discover(
                shortlist,
                sample_cap,
                work,
                internal_keys=internal_keys,
                target_keys=target_keys,
                quota_note=note,
            )
        else:
            pattern = _resource_pattern_for_work(
                work, config.scholar_name_en, legacy_frozen=config.legacy_frozen_replay
            )
            shortlisted = {id(row) for row in shortlist}
            shortlist.extend(
                row for row, _ in _sample(merged, sample_cap, pattern) if id(row) not in shortlisted
            )
            _enrich(http, shortlist)
            shortlist.sort(key=_priority)
            sampled = _sample(shortlist, sample_cap, pattern)
        candidates.extend(
            CitingCandidate(
                citing_work_id=f"{work.work_id}-C{number:02d}",
                target_work_id=work.work_id,
                target_work_year=work.year,
                canonical_title=row.title,
                year=row.year,
                venue=row.venue,
                doi=row.doi,
                arxiv_id=row.arxiv,
                open_access_pdf_url=row.pdf,
                merged_versions=row.versions,
                authors=row.authors,
                s2_is_influential=row.influential,
                s2_intents=row.intents,
                s2_contexts=row.contexts,
                sampling_reason=reason,
            )
            for number, (row, reason) in enumerate(sampled, 1)
        )
        funnels.append(
            WorkFunnelInit(
                target_work_id=work.work_id,
                raw_citation_records=raw,
                deduplicated_total=len(merged),
                selected_for_fulltext=len(sampled),
                skipped_by_budget=len(merged) - len(sampled),
            )
        )
    return CandidatePoolResult(
        funnels=funnels,
        candidates=candidates,
        retrieval_notes=notes,
        discovered_coauthors=discovered_coauthors,
    )
