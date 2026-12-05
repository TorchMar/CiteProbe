"""Part A — Module 1: Scholar Disambiguation & Representative Works Profiling.

Assigned to GPT. Follow docs/LAB_PART_A_GPT.md Task 1 for implementation details.
"""

from __future__ import annotations

from citeprobe.contracts import DecisionTraceEvent, ScholarConfig, WorkSelectionResult
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.llm import LLMClient


def run_part_a_m1(
    config: ScholarConfig,
    cache: SQLiteCache,
    llm: LLMClient,
) -> tuple[WorkSelectionResult, list[DecisionTraceEvent]]:
    """Disambiguate the target scholar and select representative works with method/resource anchors.

    Returns:
        (WorkSelectionResult, list[DecisionTraceEvent]) including at least one T1_Disambiguation event.
    """
    raise NotImplementedError("请按 docs/LAB_PART_A_GPT.md 完成 Task 1 (scholar_profiler.py) 的实现。")
