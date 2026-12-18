"""Conservation checks and per-work coverage statistics."""

from __future__ import annotations

from citeprobe.contracts import (
    CandidatePoolResult,
    CitationCategory,
    CoverageStats,
    EvidenceRecord,
    WorkCoverageBreakdown,
    WorkSelectionResult,
)


def _coverage_total(stats: CoverageStats) -> dict:
    fields = [name for name in WorkCoverageBreakdown.model_fields if name != "target_work_id"]
    return {
        "target_work_id": "合计",
        **{name: sum(getattr(b, name) for b in stats.per_work) for name in fields},
    }


def _compute_coverage_stats(
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    evidence_records: list[EvidenceRecord],
) -> CoverageStats:
    funnel_by_work = {f.target_work_id: f for f in pool.funnels}
    per_work: list[WorkCoverageBreakdown] = []

    for work in selection.representative_works:
        funnel = funnel_by_work.get(work.work_id)
        raw = funnel.raw_citation_records if funnel else 0
        dedup = funnel.deduplicated_total if funnel else 0
        selected = funnel.selected_for_fulltext if funnel else 0
        skipped = funnel.skipped_by_budget if funnel else 0

        counts: dict[CitationCategory, int] = {c: 0 for c in CitationCategory}
        for r in evidence_records:
            if r.target_work_id == work.work_id:
                counts[r.citation_category] += 1

        method_adoption = counts[CitationCategory.Method_Adoption]
        method_extension = counts[CitationCategory.Method_Extension]
        positive_eval = counts[CitationCategory.Positive_Evaluation]
        positive_impact = method_adoption + method_extension + positive_eval

        breakdown = WorkCoverageBreakdown(
            target_work_id=work.work_id,
            raw_citation_records=raw,
            deduplicated_total=dedup,
            selected_for_fulltext=selected,
            skipped_by_budget=skipped,
            positive_impact_count=positive_impact,
            method_adoption_count=method_adoption,
            method_extension_count=method_extension,
            positive_eval_only_count=positive_eval,
            resource_reuse_only_count=counts[CitationCategory.Resource_Reuse_Only],
            background_filtered_count=counts[CitationCategory.Background_Mention],
            negative_filtered_count=counts[CitationCategory.Negative_Or_Limitation],
            unknown_no_fulltext_count=counts[CitationCategory.Unknown_No_FullText],
        )
        breakdown.validate_conservation()
        per_work.append(breakdown)

    return CoverageStats(
        scholar_name_zh=selection.scholar_name_zh,
        scholar_name_en=selection.scholar_name_en,
        per_work=per_work,
    )


# ---------------------------------------------------------------------------
# 2. Restraint auditor
# ---------------------------------------------------------------------------
