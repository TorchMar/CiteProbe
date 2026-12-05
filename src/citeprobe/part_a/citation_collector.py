"""Part A — Module 2: Forward Citation Collection, Multi-Version Deduplication & Sampling.

Assigned to GPT. Follow docs/LAB_PART_A_GPT.md Task 2 for implementation details.
"""

from __future__ import annotations

from citeprobe.contracts import CandidatePoolResult, ScholarConfig, WorkSelectionResult
from citeprobe.infra.cache import SQLiteCache


def run_part_a_m2(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    cache: SQLiteCache,
) -> CandidatePoolResult:
    """Fetch forward citations, merge preprint/formal versions, enrich authors, and sample within budget."""
    raise NotImplementedError("请按 docs/LAB_PART_A_GPT.md 完成 Task 2 (citation_collector.py) 的实现。")
