"""Locate target references in structured HTML and text extracted from PDFs."""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup, Tag

from citeprobe.contracts import CitationAnchorSlice, DocParagraph, RepresentativeWork
from citeprobe.discovery._identity import citation_surname, normalized_text, specific_resource

_STOP = {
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
}
_REFERENCE_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?(?:references|bibliography|literature cited|参考文献)\s*$", re.IGNORECASE
)
_PDF_HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+|[A-Z](?:\.\d+)*\.?\s+)[A-Z].{1,85}$")
_BARE_NUM_HEADING = re.compile(r"^\d+(?:\.\d+)*\.?$")
_BARE_ALPHA_HEADING = re.compile(r"^[A-Z](?:\.\d+)*\.?$")
_STANDARD_HEADING = re.compile(
    r"^(?:abstract|introduction|background|preliminaries|related works?|methodology|methods|"
    r"approach|proposed method|problem formulation|experimental setup|experiments?(?:\s+and\s+results)?|"
    r"results(?:\s+and\s+(?:analysis|discussion))?|analysis|ablation study|discussion|"
    r"conclusions?(?:\s+and\s+future\s+work)?|limitations|acknowledg(?:e)?ments|"
    r"ethical considerations|ethics statement|broader impact)$",
    re.IGNORECASE,
)
_CAPTION_OR_META_PREFIX = re.compile(
    r"^(?:figure|fig\.|table|tab\.|algorithm|alg\.|equation|eq\.|theorem|lemma|proposition|definition|proof)\b",
    re.IGNORECASE,
)
_APPENDIX = re.compile(r"^(?:Appendix\b.{0,85}|[A-Z](?:\.\d+)*\.?\s+[A-Z][^.!?]{2,75})$")
_NUMERIC_MARKERS = re.compile(r"\[\s*\d{1,6}(?:\s*[,;–—−-]\s*\d{1,6})*\s*\]")
_NUMERIC_ENTRY = re.compile(r"^\s*(?:\[(\d{1,6})\]\s*|(\d{1,6})[.)]\s+(?=[A-Z]))")
_DASH = re.compile(r"\s*[–—−-]\s*")
_WORD_BREAK = re.compile(r"(?<=[A-Za-z])[-\u00ad]\s*\n\s*(?=[a-z])")
_TEI = "{http://www.tei-c.org/ns/1.0}"
_XML_ID = "{http://www.w3.org/XML/1998/namespace}id"


def _clean(text: str) -> str:
    return " ".join(text.replace("\u00ad", "").split())


def _label_matches(marker: str, target: int) -> bool:
    for part in re.split(r"[,;]", marker[1:-1]):
        ends = [int(value) for value in _DASH.split(part.strip())]
        if ends[0] == target if len(ends) == 1 else len(ends) == 2 and ends[0] <= target <= ends[1]:
            return True
    return False


def matches_numeric_citation(text: str, target: int) -> bool:
    return any(_label_matches(match[0], target) for match in _NUMERIC_MARKERS.finditer(text))


def _citation_years(work: RepresentativeWork) -> set[int]:
    stem = work.arxiv_id.rsplit("/", 1)[-1][:2]
    years = {work.year}
    if work.arxiv_id or (work.doi and not work.doi.casefold().startswith("10.18653/")):
        years.update((work.year + 1, work.year + 2))
    if len(stem) == 2 and stem.isdecimal():
        year = int(stem) + (1900 if int(stem) >= 91 else 2000)
        if 0 <= work.year - year <= 3:
            years.add(year)
    return years


def _matches_reference(text: str, work: RepresentativeWork, *, legacy_frozen: bool = False) -> bool:
    lowered = text.casefold()
    if work.doi and re.search(re.escape(work.doi.casefold()) + r"(?![\w/-])", lowered):
        return True
    if work.arxiv_id and re.search(
        r"(?<![\d.])" + re.escape(work.arxiv_id.casefold()) + r"(?![\d.])", lowered
    ):
        return True
    expected = normalized_text(work.title)
    found = normalized_text(text)
    years = "|".join(map(str, sorted(_citation_years(work))))
    if not re.search(rf"\b(?:{years})[a-z]?\b", text, re.IGNORECASE):
        return False
    if f" {expected} " in f" {found} ":
        return True
    # Near-identical titles can differ only in the name of the proposed method.
    # Require author corroboration before falling back to fuzzy title matching.
    family = normalized_text(work.first_author_surname)
    if not legacy_frozen and family:
        lead = _NUMERIC_ENTRY.sub("", text).split(",", 1)[0]
        if f" {family} " not in f" {normalized_text(lead)} ":
            return False
    words = [word for word in expected.split() if word not in _STOP and len(word) >= 3]
    if len(set(words)) < 3:
        return False
    # Require title words in order within a bibliography entry. This avoids
    # matching an unrelated entry simply because it contains NLP vocabulary.
    found_words = iter(found.split())
    count = 0
    for word in found_words:
        if count < len(words) and word == words[count]:
            count += 1
    if count == len(words):
        return True
    first = re.split(r"\.\s+(?=[A-Z])", text, maxsplit=4)
    return any(
        len(set(words) & set(normalized_text(part).split())) >= max(3, 0.85 * len(set(words)))
        for part in first
    )


def _author_year_pattern(
    work: RepresentativeWork, bibliography: str, default_surname: str, *, legacy_frozen=False
):
    family = citation_surname(work.first_author_surname)
    labels = {str(year) for year in _citation_years(work)}
    if not bibliography and not legacy_frozen:
        labels = {str(work.year)}
    if bibliography:
        entry = _NUMERIC_ENTRY.sub("", bibliography)
        if re.match(r"\s*(?:and\b|&)", entry, re.IGNORECASE):
            # A clipped bibliography can start at the last coauthor. Its year alone
            # cannot disambiguate two references to a common surname.
            return None
        lead = re.split(r"\b(?:19|20)\d\d[a-z]?\b|[,;&]|\s+(?:and|et al\b)\s*", entry, maxsplit=1)[0]
        if re.match(r"^[^.\d]+(?:\s+[^\d]+){0,3}$", lead.strip()) and len(lead.split()) <= 5:
            family = family or citation_surname(lead)
        elif initial := re.match(r"^(?:[A-Z]\.(?:-[A-Z]\.)?\s*)+([^\W\d_]+(?:-[^\W\d_]+)?)", entry):
            family = family or initial.group(1)
        printed = re.search(rf"\b(?:{'|'.join(sorted(labels))})[a-z]?\b", entry, re.IGNORECASE)
        if printed:
            labels = {printed[0]}
    family = family or default_surname
    if not family:
        return None
    year = "|".join(sorted(map(re.escape, labels)))
    return re.compile(
        rf"\b{re.escape(family)}(?:\s+et\s+al\.?)?\s*(?:,\s*|\(\s*|\s+)"
        rf"(?:{year})\b\)?",
        re.IGNORECASE,
    )


def _fallback_anchor(text: str, work: RepresentativeWork) -> str:
    resources = [a for a in work.resource_anchors if specific_resource(a)]
    for anchor in work.core_method_anchors + resources:
        flags = 0 if anchor.isupper() and len(anchor) <= 6 else re.IGNORECASE
        if match := re.search(rf"(?<!\w){re.escape(anchor)}(?!\w)", text, flags):
            return match[0]
    title = re.search(re.escape(work.title), text, re.IGNORECASE)
    return title[0] if title else ""


def _append_slice(
    paragraph: DocParagraph,
    anchor: str,
    bibliography: str,
    slices: list[CitationAnchorSlice],
    document_id: str,
) -> None:
    if anchor:
        slices.append(
            CitationAnchorSlice(
                slice_id=f"{document_id}-S{len(slices) + 1:02d}",
                para_idx=paragraph.para_idx,
                section_title=paragraph.section_title,
                anchor_text=anchor,
                bib_entry_matched=bibliography,
                initial_text=paragraph.text,
            )
        )


def _bib_keys(node: Tag) -> set[str]:
    refs = []
    for attribute in ("href", "target", "rid", "bibrefs", "ref", "data-bibref"):
        value = node.get(attribute)
        if isinstance(value, str):
            if attribute == "href":
                try:
                    value = urlsplit(value).fragment
                except ValueError:
                    continue
            refs.extend(unquote(value).split())
    return {key.lstrip("#") for key in refs}


class _TEITree(ElementTree.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.nodes = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 128 or self.nodes > 100_000:
            raise ValueError("TEI exceeds structural limits")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, *_args):
        raise ValueError("TEI document type declarations are disabled")


def parse_grobid_tei(
    xml: bytes,
    work: RepresentativeWork,
    document_id: str,
    default_surname: str = "",
    *,
    legacy_frozen: bool = False,
) -> tuple[list[DocParagraph], list[CitationAnchorSlice]]:
    try:
        document = ElementTree.fromstring(xml, parser=ElementTree.XMLParser(target=_TEITree()))
    except (ElementTree.ParseError, LookupError, ValueError):
        return [], []
    body = document.find(f"{_TEI}text/{_TEI}body")
    if body is None:
        return [], []

    bibliography = {}
    for reference in document.iter(f"{_TEI}biblStruct"):
        identifier = reference.get(_XML_ID)
        # Publication dates in GROBID are often attributes without text.
        text = _clean(
            " ".join(
                (*reference.itertext(), *(date.get("when", "") for date in reference.iter(f"{_TEI}date")))
            )
        )
        if identifier and _matches_reference(text, work, legacy_frozen=legacy_frozen):
            bibliography[identifier] = text

    paragraphs, slices, fallback_paragraphs = [], [], []
    primary_reference = next(iter(bibliography.values()), "")
    author_year = _author_year_pattern(work, primary_reference, default_surname, legacy_frozen=legacy_frozen)

    def read(node: ElementTree.Element, section: str) -> None:
        heading = node.find(f"{_TEI}head")
        if heading is not None:
            section = _clean("".join(heading.itertext())) or section
        if node.tag not in {f"{_TEI}p", f"{_TEI}ab"}:
            for child in node:
                read(child, section)
            return
        text = _clean("".join(node.itertext()))
        if not text:
            return
        paragraph = DocParagraph(para_idx=len(paragraphs), section_title=section, text=text)
        paragraphs.append(paragraph)
        refs = [ref for ref in node.iter(f"{_TEI}ref") if ref.get("type") == "bibr"]
        anchors = {}
        for ref in refs:
            marker = _clean("".join(ref.itertext()))
            for target in ref.get("target", "").split():
                if marker and (reference := bibliography.get(target.lstrip("#"))):
                    anchors.setdefault(marker, reference)
        for marker, reference in anchors.items():
            _append_slice(paragraph, marker, reference, slices, document_id)
        if anchors:
            return
        linked = [ref for ref in refs if ref.get("target")]
        if not linked:
            fallback_paragraphs.append(paragraph)
        elif not work.first_author_surname:
            # A scholar-name fallback cannot disambiguate a mixed citation paragraph.
            return
        elif author_year:
            # The original paragraph is already stored. Mask only the linked spans,
            # preserving each following tail so plain author-year citations remain visible.
            for ref in linked:
                tail = ref.tail
                ref.clear()
                ref.text, ref.tail = " | ", tail
            text = _clean("".join(node.itertext()))
        if author_year and (match := author_year.search(text)):
            _append_slice(paragraph, match[0], primary_reference, slices, document_id)

    read(body, "")
    if not slices:
        for paragraph in fallback_paragraphs:
            _append_slice(
                paragraph, _fallback_anchor(paragraph.text, work), primary_reference, slices, document_id
            )
    return paragraphs, slices


def parse_arxiv_html(
    html: bytes,
    work: RepresentativeWork,
    document_id: str,
    default_surname: str = "",
    *,
    legacy_frozen: bool = False,
) -> tuple[list[DocParagraph], list[CitationAnchorSlice]]:
    soup = BeautifulSoup(html, "html.parser")
    article = soup.find("article") or soup.find("main") or soup.body or soup
    headings = ("h1", "h2", "h3", "h4")
    if not article.find(["section", *headings]):
        return [], []

    bibliography_zones = list(
        article.select(".ltx_bibliography, #references, #bibliography, [role=doc-bibliography]")
    )
    for heading in article.find_all(headings):
        if _REFERENCE_HEADING.fullmatch(_clean(heading.get_text(" "))):
            parent = heading.find_parent("section")
            if parent and not any(p is parent for p in bibliography_zones):
                bibliography_zones.append(parent)
    entries = list(article.select(".ltx_bibitem, bibref[id], [role=doc-biblioentry]"))
    for zone in bibliography_zones:
        entries.extend(zone.select("li"))
    matched = {}
    for entry in entries:
        entry_text = _clean(entry.get_text(" "))
        ids = [entry.get("id"), *(child.get("id") for child in entry.select("[id]"))]
        if _matches_reference(entry_text, work, legacy_frozen=legacy_frozen):
            matched.update({key: entry_text for key in ids if key})
    fallback_bib = next(iter(matched.values()), "")
    author_year = _author_year_pattern(work, fallback_bib, default_surname, legacy_frozen=legacy_frozen)

    paragraphs, slices, fallback_paragraphs = [], [], []
    section = ""
    for node in article.find_all([*headings, "p"]):
        if any(parent is zone for parent in (node, *node.parents) for zone in bibliography_zones):
            continue
        if node.find_parent(["nav", "footer", "header", "aside", "figure"]):
            continue
        if node.find_parent(class_=("ltx_bibitem", "ltx_bibliography")):
            continue
        if node.name in headings:
            section = _clean(node.get_text(" "))
            continue
        if _REFERENCE_HEADING.fullmatch(section):
            continue
        text = _clean(node.get_text())
        if not text:
            continue
        paragraph = DocParagraph(para_idx=len(paragraphs), section_title=section, text=text)
        paragraphs.append(paragraph)
        links = [
            (link, keys)
            for link in node.select("a[href], cite, bibref, [data-bibref]")
            if (keys := _bib_keys(link))
        ]
        anchors: dict[str, str] = {}
        for link, keys in links:
            for key in sorted(keys & matched.keys()):
                anchor = _clean(link.get_text()) or key
                anchors.setdefault(anchor, matched[key])
        if anchors:
            for anchor, entry in anchors.items():
                _append_slice(paragraph, anchor, entry, slices, document_id)
            continue
        if not links:
            fallback_paragraphs.append(paragraph)
        elif not work.first_author_surname:
            continue
        elif author_year:
            for link, _ in links:
                link.replace_with(" | ")
            text = _clean(node.get_text())
        if author_year and (match := author_year.search(text)):
            _append_slice(paragraph, match[0], fallback_bib, slices, document_id)
    if not legacy_frozen and not slices and matched:
        # Journal extensions sometimes cite the conference version only in a
        # front-matter note. Keep the cited line, not the authors' contact block.
        for note in article.select(".ltx_note_frontmatter .ltx_note_content"):
            for link in note.select("cite a[href]"):
                keys = _bib_keys(link) & matched.keys()
                cite = link.find_parent("cite")
                marker = _clean(cite.get_text())
                if not keys or not marker:
                    continue
                # Locate this exact DOM reference even if its number occurs on other lines.
                offset = 0
                for part in note.strings:
                    if part.find_parent("cite") is cite:
                        break
                    offset += len(part)
                text = note.get_text()
                line = text[text.rfind("\n", 0, offset) + 1 :].split("\n", 1)[0]
                if "@" in line or marker not in line or len(line.split()) < 6:
                    continue
                paragraph = DocParagraph(
                    para_idx=len(paragraphs), section_title="Author note", text=_clean(line)
                )
                paragraphs.append(paragraph)
                _append_slice(paragraph, marker, matched[min(keys)], slices, document_id)
    if not slices:
        for paragraph in fallback_paragraphs:
            _append_slice(
                paragraph, _fallback_anchor(paragraph.text, work), fallback_bib, slices, document_id
            )
    return paragraphs, slices


def _column_order(blocks: list[tuple], width: float) -> list[tuple]:
    halfway = width / 2

    def left(block):
        return block[2] <= halfway + 4

    def right(block):
        return block[0] >= halfway - 4

    if sum(map(left, blocks)) < 2 or sum(map(right, blocks)) < 2:
        return blocks
    ordered, segment = [], []
    for block in sorted(blocks, key=lambda b: (b[1], b[0])):
        if left(block) or right(block):
            segment.append(block)
        else:
            ordered.extend(sorted(segment, key=lambda b: (right(b), b[1], b[0])))
            ordered.append(block)
            segment.clear()
    ordered.extend(sorted(segment, key=lambda b: (right(b), b[1], b[0])))
    return ordered


def _pdf_blocks(pdf: bytes) -> list[str]:
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    pages = []
    characters = 0
    try:
        with fitz.open(stream=pdf, filetype="pdf") as document:
            if document.page_count > 300:
                return []
            for page in document:
                blocks = [b for b in page.get_text("blocks", sort=True) if b[6] == 0]
                characters += sum(len(block[4]) for block in blocks)
                if characters > 2_000_000:
                    return []
                pages.append((_column_order(blocks, page.rect.width), page.rect.height))
    except (fitz.FileDataError, RuntimeError, ValueError):
        return []
    repeated = Counter()
    for blocks, height in pages:
        repeated.update({normalized_text(b[4]) for b in blocks if _in_margin(b, height)})
    return [
        b[4].strip()
        for blocks, height in pages
        for b in blocks
        if b[4].strip()
        and not (_in_margin(b, height) and (repeated[normalized_text(b[4])] > 1 or b[4].strip().isdigit()))
    ]


def _in_margin(block: tuple, height: float) -> bool:
    return block[3] < 0.08 * height or block[1] > 0.94 * height


def _is_unnumbered_pdf_heading(line: str, *, after_frontmatter: bool) -> bool:
    if _STANDARD_HEADING.fullmatch(line):
        return True
    if not after_frontmatter or not (4 <= len(line) <= 72):
        return False
    if re.search(r'[:“”"]|\b(?:for|of|and|with|to|in|from|on|by)$', line, re.IGNORECASE):
        return False
    if line.endswith((".", "?", "!", ",", ";", ":")) or _CAPTION_OR_META_PREFIX.match(line):
        return False
    if any(tok in line for tok in ("[", "]", "=", "@", "http://", "https://")) or re.search(
        r"\b(?:19|20)\d\d\b|\bet al\b", line, re.IGNORECASE
    ):
        return False
    words = line.split()
    if not (2 <= len(words) <= 7) or not words[0][0].isupper():
        return False
    lower_words = {w.casefold().strip("()\"'") for w in words}
    if lower_words & {"we", "our", "is", "are", "was", "were", "can", "may", "have", "has", "show", "shows"}:
        return False
    content_words = [w for w in words if w.casefold() not in _STOP and any(c.isalpha() for c in w)]
    if not content_words:
        return False
    cap_ratio = sum(w[0].isupper() for w in content_words) / len(content_words)
    return cap_ratio >= 0.75


def _pdf_structure(blocks: list[str], *, legacy_frozen: bool = False) -> tuple[list[DocParagraph], list[str]]:
    paragraphs, references = [], []
    section = ""
    in_references = False
    legacy_standard = re.compile(
        r"^(?:abstract|introduction|related work|methodology|methods|experiments|results|"
        r"discussion|conclusions?|limitations|acknowledg(?:e)?ments|ethical considerations)$",
        re.IGNORECASE,
    )
    legacy_pdf_heading = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+|[A-Z](?:\.\d+)*\.?\s+)[A-Z].{2,85}$")
    for raw in blocks:
        lines = _WORD_BREAK.sub("", raw).splitlines()
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        first = _clean(lines[0])
        if not legacy_frozen:
            first = re.sub(r"[\x00-\x1f]+", "", first).strip()
        consumed = 1
        if not legacy_frozen and len(lines) >= 2:
            second = _clean(lines[1])
            if (
                second
                and second[0].isupper()
                and len(second) <= 80
                and not second.endswith((".", "?", "!", ";"))
            ):
                if (
                    _BARE_NUM_HEADING.fullmatch(first)
                    or _BARE_ALPHA_HEADING.fullmatch(first)
                    and (
                        in_references
                        or "." in first
                        or re.search(
                            r"\b(?:appendix|details|hyperparameters|prompts?|examples?|supplementary|analysis|ablation|setup)\b",
                            second,
                            re.IGNORECASE,
                        )
                    )
                ):
                    first = f"{first} {second}"
                    consumed = 2
                if (
                    consumed == 2
                    and len(lines) >= 3
                    and re.search(
                        r"\b(?:with|for|of|on|in|to|and|from|via|over|by|under|towards?)$",
                        first,
                        re.IGNORECASE,
                    )
                ):
                    third = _clean(lines[2])
                    if (
                        third
                        and len(third) <= 45
                        and len(third.split()) <= 5
                        and not third.endswith((".", "?", "!", ";"))
                    ):
                        first = f"{first} {third}"
                        consumed = 3
        if _REFERENCE_HEADING.fullmatch(first):
            in_references = True
            lines = lines[consumed:]
        elif in_references and _APPENDIX.fullmatch(first) and not _NUMERIC_ENTRY.match(first):
            in_references = False
            section, lines = first, lines[consumed:]
        elif not in_references and (
            (
                legacy_standard.fullmatch(first)
                or (legacy_pdf_heading.fullmatch(first) and not first.endswith((".", "?", "!")))
            )
            if legacy_frozen
            else (
                _is_unnumbered_pdf_heading(
                    first,
                    after_frontmatter=(
                        bool(section)
                        and (
                            len(lines) == consumed
                            or (
                                len(lines) > consumed
                                and bool(_clean(lines[consumed]))
                                and _clean(lines[consumed])[0].isupper()
                            )
                        )
                    ),
                )
                or (
                    _PDF_HEADING.fullmatch(first)
                    and not first.endswith((".", "?", "!"))
                    and not re.search(r"\bPage\s+\d+\s+of\s+\d+", first, re.IGNORECASE)
                )
            )
        ):
            section, lines = first, lines[consumed:]
        if in_references:
            if lines:
                references.append("\n".join(lines))
            continue
        text = _clean(" ".join(lines))
        if text:
            if paragraphs and paragraphs[-1].section_title == section:
                previous = paragraphs[-1]
                if re.search(r"[A-Za-z]{2}-$", previous.text) and re.match(r"[a-z]{2}", text):
                    previous.text = previous.text[:-1] + text
                    continue
                numeric_wrap = re.search(r"\[\s*\d[\d\s,;–—−-]*$", previous.text) and re.match(
                    r"[\d,;–—−\s-]+\]", text
                )
                year_wrap = re.search(
                    r"\([^()]{0,150}\b(?:19|20)\d\d[a-z]?\s*;\s*$", previous.text
                ) and re.match(r"[^()]{0,150}\b(?:19|20)\d\d[a-z]?\)", text)
                if numeric_wrap or year_wrap:
                    previous.text += " " + text
                    continue
            paragraphs.append(DocParagraph(para_idx=len(paragraphs), section_title=section, text=text))
    return paragraphs, references


def _numeric_references(blocks: list[str]) -> dict[int, str]:
    entries: dict[int, list[str]] = {}
    current = None
    for block in blocks:
        for line in block.splitlines():
            if match := _NUMERIC_ENTRY.match(line):
                current = int(match[1] or match[2])
                entries[current] = [line]
            elif current is not None:
                entries[current].append(line)
    return {number: _clean(" ".join(entry)) for number, entry in entries.items()}


def parse_pdf(
    pdf: bytes,
    work: RepresentativeWork,
    document_id: str,
    default_surname: str = "",
    *,
    legacy_frozen: bool = False,
    legacy_pdf_headings: bool | None = None,
) -> tuple[list[DocParagraph], list[CitationAnchorSlice]]:
    use_legacy_headings = legacy_frozen if legacy_pdf_headings is None else legacy_pdf_headings
    paragraphs, references = _pdf_structure(_pdf_blocks(pdf), legacy_frozen=use_legacy_headings)
    if not paragraphs:
        return [], []
    numeric = {
        number: ref
        for number, ref in _numeric_references(references).items()
        if _matches_reference(ref, work, legacy_frozen=legacy_frozen)
    }
    bibliography = next(iter(numeric.values()), "") or next(
        (_clean(ref) for ref in references if _matches_reference(ref, work, legacy_frozen=legacy_frozen)), ""
    )
    slices: list[CitationAnchorSlice] = []
    if numeric:
        for paragraph in paragraphs:
            for marker in dict.fromkeys(_NUMERIC_MARKERS.findall(paragraph.text)):
                if entry := next(
                    (ref for number, ref in numeric.items() if _label_matches(marker, number)), ""
                ):
                    _append_slice(paragraph, marker, entry, slices, document_id)
        if slices:
            return paragraphs, slices

    author_year = _author_year_pattern(work, bibliography, default_surname, legacy_frozen=legacy_frozen)
    if author_year:
        for paragraph in paragraphs:
            for anchor in dict.fromkeys(author_year.findall(paragraph.text)):
                _append_slice(paragraph, anchor, bibliography, slices, document_id)
    if not slices:
        for paragraph in paragraphs:
            _append_slice(
                paragraph, _fallback_anchor(paragraph.text, work), bibliography, slices, document_id
            )
    return paragraphs, slices
