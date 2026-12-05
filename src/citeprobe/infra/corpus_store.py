"""Read-only bridge over Part A parsed full-text documents for Part B dynamic context expansion."""

from __future__ import annotations

import re
from pathlib import Path

from citeprobe.contracts import (
    CitationAnchorSlice,
    DocParagraph,
    ParsedCitationDoc,
    ParsedCorpusResult,
    read_json_model,
)

_WS_RE = re.compile(r"\s+")


def _normalize_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip().lower()


class CorpusStore:
    """Provides deterministic paragraph expansion, section lookup, and quote substring checks."""

    def __init__(self, corpus: ParsedCorpusResult) -> None:
        self._docs: dict[str, ParsedCitationDoc] = {
            doc.citing_work_id: doc for doc in corpus.documents
        }
        self._para_maps: dict[str, dict[int, DocParagraph]] = {
            doc.citing_work_id: {p.para_idx: p for p in doc.paragraphs}
            for doc in corpus.documents
        }
        self._ordered_indices: dict[str, list[int]] = {
            doc.citing_work_id: sorted(p.para_idx for p in doc.paragraphs)
            for doc in corpus.documents
        }

    @classmethod
    def from_json(cls, path: str | Path) -> "CorpusStore":
        return cls(read_json_model(path, ParsedCorpusResult))

    def list_doc_ids(self) -> list[str]:
        return list(self._docs.keys())

    def get_doc(self, citing_work_id: str) -> ParsedCitationDoc:
        if citing_work_id not in self._docs:
            raise KeyError(f"Unknown citing_work_id in CorpusStore: {citing_work_id}")
        return self._docs[citing_work_id]

    def get_initial_slices(self, citing_work_id: str) -> list[CitationAnchorSlice]:
        return list(self.get_doc(citing_work_id).initial_slices)

    def expand_context(self, citing_work_id: str, para_idx: int, window: int = 2) -> list[DocParagraph]:
        """Return paragraphs within [para_idx - window, para_idx + window] safely clamped to document bounds."""
        doc = self.get_doc(citing_work_id)
        if not doc.has_fulltext or not doc.paragraphs:
            return []
        ordered = self._ordered_indices[citing_work_id]
        para_map = self._para_maps[citing_work_id]
        if para_idx in para_map:
            pos = ordered.index(para_idx)
        else:
            pos = min(range(len(ordered)), key=lambda i: abs(ordered[i] - para_idx))
        lo = max(0, pos - max(0, window))
        hi = min(len(ordered), pos + max(0, window) + 1)
        return [para_map[idx] for idx in ordered[lo:hi]]

    def search_sections(
        self,
        citing_work_id: str,
        section_keywords: list[str],
        max_paras: int = 8,
    ) -> list[DocParagraph]:
        """Return paragraphs whose section_title matches any keyword (case-insensitive)."""
        doc = self.get_doc(citing_work_id)
        if not doc.has_fulltext:
            return []
        lowered = [kw.strip().lower() for kw in section_keywords if kw.strip()]
        if not lowered:
            return []
        matched: list[DocParagraph] = []
        for para in doc.paragraphs:
            sec_lower = para.section_title.lower()
            if any(kw in sec_lower for kw in lowered):
                matched.append(para)
                if len(matched) >= max_paras:
                    break
        return matched

    def verify_substring(self, citing_work_id: str, quote: str) -> bool:
        """Check whether quote appears verbatim (after whitespace normalization) in the parsed document."""
        doc = self.get_doc(citing_work_id)
        if not doc.has_fulltext or not quote.strip():
            return False
        norm_quote = _normalize_ws(quote)
        full_norm = _normalize_ws(" ".join(p.text for p in doc.paragraphs))
        return norm_quote in full_norm
