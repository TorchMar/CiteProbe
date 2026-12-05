"""Part A — Module 3: 4-Tier Legal Open-Access Full-Text Waterfall & Citation Anchor Slicer.

Assigned to GPT. Follow docs/LAB_PART_A_GPT.md Task 3 for implementation details.
"""

from __future__ import annotations

from citeprobe.contracts import (
    CandidatePoolResult,
    DecisionTraceEvent,
    ParsedCorpusResult,
    ScholarConfig,
    WorkSelectionResult,
)
from citeprobe.infra.cache import SQLiteCache


def run_part_a_m3(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    cache: SQLiteCache,
) -> tuple[ParsedCorpusResult, list[DecisionTraceEvent]]:
    """Download/parse legal open-access full text (L1-L4) and extract DocParagraphs + CitationAnchorSlices.

    Returns:
        (ParsedCorpusResult, list[DecisionTraceEvent]) including T3_Preprint_Fallback events when triggered.
    """
    raise NotImplementedError("请按 docs/LAB_PART_A_GPT.md 完成 Task 3 (fulltext_slicer.py) 的实现。")
