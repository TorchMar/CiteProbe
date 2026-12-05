"""Part B — Module 4: Evidence-Driven Verification State Machine Agent.

Assigned to DeepSeek. Follow docs/LAB_PART_B_DEEPSEEK.md Task 2 for implementation details.
"""

from __future__ import annotations

from pathlib import Path

from citeprobe.contracts import (
    CandidatePoolResult,
    DecisionTraceEvent,
    EvidenceRecord,
    ScholarConfig,
    WorkSelectionResult,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient


def run_part_b_m4(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    prior_traces: list[DecisionTraceEvent],
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> tuple[list[EvidenceRecord], list[DecisionTraceEvent]]:
    """Run the explicit verification state machine across all citing candidates.

    Triggers T2 (context expansion), T4 (prestige verification), T5 (resource downgrade),
    and T6 (missing fulltext or budget stop), returning verified EvidenceRecords and merged traces.
    """
    raise NotImplementedError("请按 docs/LAB_PART_B_DEEPSEEK.md 完成 Task 2 (verification_agent.py) 的实现。")
