"""Part B pipeline entrypoint, maintained by GPT for stage three.

Follow docs/LAB_PART_B_DEEPSEEK.md Task 4 and docs/LAB_STAGE3_PART_B_GPT.md to wire
M4 -> M5 using Part A JSON artifacts or mvp_mock fixtures.
"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path

from citeprobe.contracts import (
    AblationBenchmarkResult,
    CandidatePoolResult,
    DecisionTraceEvent,
    EcosystemImpactResult,
    EvidenceRecord,
    HumanAuditDiffResult,
    ScholarConfig,
    WorkSelectionResult,
    read_json_model,
    read_jsonl_models,
    write_json_model,
    write_jsonl_models,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient
from citeprobe.part_b.auditor_and_reporter import run_part_b_m5
from citeprobe.part_b.dashboard import ROLE_LABELS, detect_coauthor_overlap, safe_url
from citeprobe.part_b.verification_agent import run_part_b_m4

logger = logging.getLogger(__name__)


def _read_optional_result(directories, filename: str, model_cls, validator=None):
    """Read an optional stage-three artifact from candidate directories with compatibility checks."""
    seen: set[Path] = set()
    for directory in directories:
        if directory is None:
            continue
        resolved = directory.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        path = directory / filename
        if path.is_file():
            try:
                loaded = read_json_model(path, model_cls)
            except (OSError, ValueError) as exc:
                logger.warning("忽略无效的可选产物 %s：%s", path, exc)
                continue
            if validator is not None and not validator(loaded, directory):
                logger.info("跳过与当前代表作范围不匹配的可选产物 %s", path)
                continue
            return loaded
    return None


def _is_compatible_ecosystem(
    ecosystem: EcosystemImpactResult,
    config: ScholarConfig,
    selection: WorkSelectionResult,
) -> bool:
    if ecosystem.scholar_name_en and config.scholar_name_en:
        if ecosystem.scholar_name_en.strip().casefold() != config.scholar_name_en.strip().casefold():
            return False
    work_ids = {w.work_id for w in selection.representative_works}
    linked = {a.linked_work_id for a in ecosystem.artifacts if a.linked_work_id}
    if linked and len(work_ids) > 1 and not linked.issubset(work_ids):
        return False
    return True


def _is_compatible_human_audit(
    audit_diff: HumanAuditDiffResult,
    selection: WorkSelectionResult,
) -> bool:
    work_ids = {w.work_id for w in selection.representative_works}
    audit_work_ids = {item.target_work_id for item in audit_diff.items if item.target_work_id}
    return bool(audit_work_ids) and audit_work_ids.issubset(work_ids)


def write_evidence_csv(
    path: Path,
    records: list[EvidenceRecord],
    config: ScholarConfig | None = None,
    pool: CandidatePoolResult | None = None,
) -> Path:
    """Export flattened human-readable CSV table from EvidenceRecord list."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "evidence_id",
        "target_work_id",
        "citing_work_id",
        "citing_title",
        "citing_year",
        "citing_venue",
        "verification_status",
        "citation_category",
        "secondary_positive_evaluation",
        "included_in_positive_impact",
        "version_read_label",
        "version_read_url",
        "notable_authors",
        "verbatim_quotes",
        "decision_rationale",
        "linked_trace_ids",
        "version_read_tier",
        "source_independence",
        "overlapping_coauthors",
        "notable_author_verifications",
    ]
    overlaps = detect_coauthor_overlap(config, pool) if config is not None and pool is not None else {}
    candidates = {candidate.citing_work_id: candidate for candidate in pool.candidates} if pool else {}
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rec in records:
            writer.writerow(
                {
                    "evidence_id": rec.evidence_id,
                    "target_work_id": rec.target_work_id,
                    "citing_work_id": rec.citing_work_id,
                    "citing_title": rec.citing_title,
                    "citing_year": rec.citing_year,
                    "citing_venue": rec.citing_venue,
                    "verification_status": rec.verification_status.value,
                    "citation_category": rec.citation_category.value,
                    "secondary_positive_evaluation": rec.secondary_positive_evaluation,
                    "included_in_positive_impact": rec.included_in_positive_impact,
                    "version_read_label": rec.version_read.version_label,
                    "version_read_url": rec.version_read.read_url,
                    "notable_authors": "; ".join(
                        f"{a.name}{' 所在团队' if a.team_phrasing_required else ''}，"
                        f"{ROLE_LABELS.get(a.author_role.value, a.author_role.value)}，{a.honor_title}"
                        for a in rec.notable_authors
                    ),
                    "verbatim_quotes": " || ".join(m.verbatim_quote for m in rec.mentions),
                    "decision_rationale": rec.decision_rationale,
                    "linked_trace_ids": ", ".join(rec.linked_trace_ids),
                    "version_read_tier": rec.version_read.source_tier,
                    "source_independence": (
                        "待核验" if pool is None else
                        "含目标学者或合作团队" if overlaps.get(rec.citing_work_id) else
                        "独立第三方" if candidates.get(rec.citing_work_id) and candidates[rec.citing_work_id].authors else
                        "待核验"
                    ),
                    "overlapping_coauthors": "; ".join(overlaps.get(rec.citing_work_id, [])),
                    "notable_author_verifications": " || ".join(
                        f"{a.name}{' 所在团队' if a.team_phrasing_required else ''} | "
                        f"{ROLE_LABELS.get(a.author_role.value, a.author_role.value)} | {a.honor_title} | "
                        f"{ {'static_fellow_snapshot': '静态会士快照', 'official_homepage': '受控官方主页', 'wikidata_verified': 'Wikidata 权威奖项核验', 'openalex_metric_only': '高引学者指标'}.get(a.verification_source_type, a.verification_source_type) } | "
                        f"{safe_url(a.verification_url)}"
                        for a in rec.notable_authors
                    ),
                }
            )
    return path


def run_part_b(
    config: ScholarConfig,
    part_a_dir: Path,
    out_dir: Path,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> dict[str, Path]:
    """Load Part A JSON outputs, run M4 -> M5, and persist all Part B deliverables into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    selection = read_json_model(part_a_dir / "representative_works.json", WorkSelectionResult)
    pool = read_json_model(part_a_dir / "citing_candidates.json", CandidatePoolResult)
    corpus_store = CorpusStore.from_json(part_a_dir / "parsed_citations.json")
    prior_traces = read_jsonl_models(part_a_dir / "part_a_traces.jsonl", DecisionTraceEvent)

    parent_dirs = [part_a_dir.parent] if part_a_dir.name == "part_a" else []
    ablation_dirs = (out_dir, part_a_dir, *parent_dirs)

    ecosystem = _read_optional_result(
        (part_a_dir, out_dir, *parent_dirs),
        "ecosystem_impact.json",
        EcosystemImpactResult,
        validator=lambda obj, _d: _is_compatible_ecosystem(obj, config, selection),
    )
    human_audit = _read_optional_result(
        ablation_dirs,
        "human_audit_diff.json",
        HumanAuditDiffResult,
        validator=lambda obj, _d: _is_compatible_human_audit(obj, selection),
    )
    total_candidates = len(pool.candidates)
    ablation = _read_optional_result(
        ablation_dirs,
        "ablation_metrics.json",
        AblationBenchmarkResult,
        validator=lambda obj, d: (
            human_audit is not None
            or (d in (out_dir, part_a_dir) and len(selection.representative_works) >= 1 and total_candidates >= obj.benchmark_sample_size)
            or (len(selection.representative_works) > 1 and total_candidates >= obj.benchmark_sample_size)
        ),
    )

    evidence_records, all_traces = run_part_b_m4(
        config=config,
        selection=selection,
        pool=pool,
        corpus_store=corpus_store,
        prior_traces=prior_traces,
        fellows_snapshot_path=fellows_snapshot_path,
        cache=cache,
        llm=llm,
    )

    evidence_json_path = out_dir / "evidence_table.json"
    evidence_json_path.write_text(
        json.dumps([r.model_dump(mode="json") for r in evidence_records], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    evidence_csv_path = write_evidence_csv(
        out_dir / "evidence_table.csv", evidence_records, config=config, pool=pool
    )
    traces_path = write_jsonl_models(out_dir / "decision_trace.jsonl", all_traces)

    stats, audit_report, report_paths = run_part_b_m5(
        config=config,
        selection=selection,
        pool=pool,
        corpus_store=corpus_store,
        evidence_records=evidence_records,
        all_traces=all_traces,
        out_dir=out_dir,
        llm=llm,
        ecosystem=ecosystem,
        human_audit=human_audit,
        ablation=ablation,
    )
    stats_path = write_json_model(out_dir / "coverage_stats.json", stats)
    audit_path = write_json_model(out_dir / "audit_report.json", audit_report)

    return {
        "evidence_table_json": evidence_json_path,
        "evidence_table_csv": evidence_csv_path,
        "decision_trace": traces_path,
        "coverage_stats": stats_path,
        "audit_report": audit_path,
        **report_paths,
    }
