"""Part B — Module 5: Deterministic Coverage Stats, Restraint Auditor & Report Renderer.

Assigned to DeepSeek. Follow docs/LAB_PART_B_DEEPSEEK.md Task 3 for implementation details.
"""

from __future__ import annotations

from pathlib import Path

from citeprobe.contracts import (
    AuditReport,
    CandidatePoolResult,
    CoverageStats,
    DecisionTraceEvent,
    EvidenceRecord,
    ScholarConfig,
    WorkSelectionResult,
)
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient


def run_part_b_m5(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    evidence_records: list[EvidenceRecord],
    all_traces: list[DecisionTraceEvent],
    out_dir: Path,
    llm: LLMClient,
) -> tuple[CoverageStats, AuditReport, dict[str, Path]]:
    """Compute exact coverage stats, generate evidence-grounded Chinese Markdown/HTML reports, and audit them."""
    raise NotImplementedError("请按 docs/LAB_PART_B_DEEPSEEK.md 完成 Task 3 (auditor_and_reporter.py) 的实现。")
