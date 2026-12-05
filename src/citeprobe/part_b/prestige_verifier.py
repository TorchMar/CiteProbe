"""Part B — High-Prestige Author Verification Module.

Assigned to DeepSeek. Follow docs/LAB_PART_B_DEEPSEEK.md Task 1 for implementation details.
"""

from __future__ import annotations

from pathlib import Path

from citeprobe.contracts import CitingCandidate, DecisionTraceEvent, NotableAuthor
from citeprobe.infra.cache import SQLiteCache


def verify_notable_authors(
    candidate: CitingCandidate,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
) -> tuple[list[NotableAuthor], list[DecisionTraceEvent]]:
    """Verify high-prestige authors via static fellows snapshot and h-index triggers.

    Must enforce R3 (team_phrasing_required=True for all co-authored papers) and record T4 trace events.
    """
    raise NotImplementedError("请按 docs/LAB_PART_B_DEEPSEEK.md 完成 Task 1 (prestige_verifier.py) 的实现。")
