"""Frozen Pydantic v2 data contracts shared across Part A (GPT) and Part B (GPT).

DO NOT MODIFY THIS FILE IN FEATURE BRANCHES WITHOUT TECH LEAD APPROVAL.
All inter-module JSON/JSONL artifacts must validate cleanly against these models.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Literal, TypeVar

import yaml
from pydantic import BaseModel, Field, model_validator


class VerificationStatus(str, Enum):
    Verified_FullText = "Verified_FullText"
    Unverified_No_FullText = "Unverified_No_FullText"


class CitationCategory(str, Enum):
    Method_Adoption = "Method_Adoption"
    Method_Extension = "Method_Extension"
    Positive_Evaluation = "Positive_Evaluation"
    Resource_Reuse_Only = "Resource_Reuse_Only"
    Negative_Or_Limitation = "Negative_Or_Limitation"
    Background_Mention = "Background_Mention"
    Unknown_No_FullText = "Unknown_No_FullText"


POSITIVE_IMPACT_CATEGORIES: frozenset[CitationCategory] = frozenset(
    {
        CitationCategory.Method_Adoption,
        CitationCategory.Method_Extension,
        CitationCategory.Positive_Evaluation,
    }
)


class TriggerCode(str, Enum):
    T1_Disambiguation = "T1_Disambiguation"
    T2_Context_Expansion = "T2_Context_Expansion"
    T3_Preprint_Fallback = "T3_Preprint_Fallback"
    T4_Prestige_Verification = "T4_Prestige_Verification"
    T5_Resource_Downgrade = "T5_Resource_Downgrade"
    T6_Stop_Unknown_Or_Budget = "T6_Stop_Unknown_Or_Budget"


class AuthorRole(str, Enum):
    first = "first"
    corresponding = "corresponding"
    last = "last"
    coauthor = "coauthor"
    sole = "sole"


# ---------------------------------------------------------------------------
# Input Configuration Contract
# ---------------------------------------------------------------------------


class DisambiguationIds(BaseModel):
    dblp_pid: str = ""
    orcid: str = ""
    google_scholar_id: str = ""
    homepage_url: str = ""

    def present_count(self) -> int:
        return sum(
            bool(v.strip())
            for v in (self.dblp_pid, self.orcid, self.google_scholar_id, self.homepage_url)
        )


class ApiBudget(BaseModel):
    max_llm_calls: int = Field(default=60, ge=1)
    max_http_requests: int = Field(default=150, ge=1)


class PinnedWorkHint(BaseModel):
    work_id: str
    title: str
    year: int = Field(ge=1950, le=2035)
    venue: str = ""
    doi: str = ""
    arxiv_id: str = ""
    selection_rationale: str = ""


class EcosystemTargetHint(BaseModel):
    artifact_id: str = Field(description="Stable ecosystem artifact ID, e.g., ECO-01")
    name: str
    platform: Literal["github", "huggingface_dataset", "huggingface_model"]
    repo_id: str = Field(description="owner/repo on GitHub or namespace/name on HuggingFace")
    linked_work_id: str = ""
    related_paper_title: str = ""
    scholar_role_note: str = ""


class ScholarConfig(BaseModel):
    mode: Literal["mvp", "full"] = "mvp"
    scholar_name_zh: str
    scholar_name_en: str
    affiliation_history: list[str] = Field(min_length=1)
    disambiguation_ids: DisambiguationIds
    core_coauthors: list[str] = Field(default_factory=list)
    year_range: tuple[int, int] = (2016, 2026)
    max_representative_works: int = Field(default=1, ge=1, le=10)
    max_citing_per_work: int = Field(default=8, ge=1, le=100)
    api_budget: ApiBudget = Field(default_factory=ApiBudget)
    focus_questions: list[str] = Field(default_factory=list)
    watchlist_scholars: list[str] = Field(default_factory=list)
    pinned_works: list[PinnedWorkHint] = Field(default_factory=list)
    ecosystem_targets: list[EcosystemTargetHint] = Field(default_factory=list)
    legacy_frozen_replay: bool = Field(
        default=False,
        description="仅用于复现阶段一与阶段二冻结基线缓存键的显式归档开关；常规与自主调研均保持 False。",
    )

    @model_validator(mode="after")
    def _check_year_range(self) -> "ScholarConfig":
        if self.year_range[0] > self.year_range[1]:
            raise ValueError(f"Invalid year_range: {self.year_range}")
        affil_count = sum(bool(a.strip()) for a in self.affiliation_history)
        if affil_count < 1:
            raise ValueError("affiliation_history must specify at least 1 non-empty institution clue.")
        return self


def load_scholar_config(path: str | Path) -> ScholarConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return ScholarConfig.model_validate(raw)


# ---------------------------------------------------------------------------
# Part A — Module 1 Contract: Scholar Disambiguation & Representative Works
# ---------------------------------------------------------------------------


class RepresentativeWork(BaseModel):
    work_id: str = Field(description="Short stable ID, e.g., W1")
    title: str
    year: int = Field(ge=1950, le=2035)
    venue: str
    doi: str = ""
    arxiv_id: str = ""
    s2_paper_id: str = ""
    openalex_id: str = ""
    citation_count_estimate: int = Field(default=0, ge=0)
    selection_rationale: str
    core_method_anchors: list[str] = Field(
        min_length=1,
        description="Core algorithmic or methodological contributions of this paper.",
    )
    resource_anchors: list[str] = Field(
        default_factory=list,
        description="配套公开数据集、评测基准、标注集或代码工具名称，用于区分仅资源复用。",
    )
    first_author_surname: str = Field(
        default="",
        description="真实第一作者英文姓氏小写或规范形式，供目标学者任通讯或末位作者时跨模块对齐引文切片。",
    )
    contribution_summary: str = Field(
        default="",
        description="自动提炼的中文核心贡献简述，供看板与报告通用展示。",
    )
    coauthors: list[str] = Field(
        default_factory=list,
        description="该代表作除目标学者外的合著者英文姓名列表，供自主抽样去重与独立性核验继承。",
    )


class WorkSelectionResult(BaseModel):
    scholar_name_zh: str
    scholar_name_en: str
    resolved_author_ids: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Resolved external author IDs grouped by source, e.g. dblp/openalex/s2.",
    )
    excluded_homonyms: list[str] = Field(
        default_factory=list,
        description="Excluded homonymous author IDs or brief descriptions.",
    )
    historical_coauthors: list[str] = Field(default_factory=list)
    selection_policy_summary: str
    representative_works: list[RepresentativeWork] = Field(min_length=1)


# ---------------------------------------------------------------------------
# Part A — Module 2 Contract: Forward Citing Candidates & Deduplication
# ---------------------------------------------------------------------------


class VersionRef(BaseModel):
    source: str = Field(description="Source platform, e.g. acl_anthology, arxiv, openalex, s2, doi")
    url: str = ""
    venue: str = ""
    year: int | None = None
    doi: str = ""
    arxiv_id: str = ""


class CitingAuthorRaw(BaseModel):
    name: str
    author_position: int = Field(ge=1, description="1-based author position in the citing paper.")
    role_hint: AuthorRole = AuthorRole.coauthor
    openalex_author_id: str = ""
    s2_author_id: str = ""
    affiliation: str = ""
    h_index: int | None = Field(default=None, ge=0)
    cited_by_count: int | None = Field(default=None, ge=0)


class CitingCandidate(BaseModel):
    citing_work_id: str = Field(description="Unique ID per work, e.g., W1-C01")
    target_work_id: str
    target_work_year: int = Field(ge=1950, le=2035)
    canonical_title: str
    year: int = Field(ge=1950, le=2035)
    venue: str = ""
    doi: str = ""
    arxiv_id: str = ""
    open_access_pdf_url: str = ""
    merged_versions: list[VersionRef] = Field(min_length=1)
    authors: list[CitingAuthorRaw] = Field(min_length=1)
    s2_is_influential: bool = False
    s2_intents: list[str] = Field(default_factory=list)
    s2_contexts: list[str] = Field(default_factory=list)
    sampling_reason: str = ""

    @model_validator(mode="after")
    def _check_forward_direction(self) -> "CitingCandidate":
        # Allow citing preprint published at most 1 year earlier only if target was an earlier arXiv preprint.
        if self.year < self.target_work_year - 1:
            raise ValueError(
                f"Forward citation violation (R1): citing year {self.year} < target year {self.target_work_year} "
                f"for {self.citing_work_id}"
            )
        return self


class WorkFunnelInit(BaseModel):
    target_work_id: str
    raw_citation_records: int = Field(ge=0)
    deduplicated_total: int = Field(ge=0)
    selected_for_fulltext: int = Field(ge=0)
    skipped_by_budget: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_funnel_math(self) -> "WorkFunnelInit":
        if self.raw_citation_records < self.deduplicated_total:
            raise ValueError(
                f"raw_citation_records ({self.raw_citation_records}) must be >= "
                f"deduplicated_total ({self.deduplicated_total})."
            )
        if self.deduplicated_total != self.selected_for_fulltext + self.skipped_by_budget:
            raise ValueError(
                f"deduplicated_total ({self.deduplicated_total}) must equal "
                f"selected_for_fulltext ({self.selected_for_fulltext}) + "
                f"skipped_by_budget ({self.skipped_by_budget})."
            )
        return self


class CandidatePoolResult(BaseModel):
    retrieval_notes: dict[str, list[str]] = Field(default_factory=dict)
    funnels: list[WorkFunnelInit] = Field(min_length=1)
    candidates: list[CitingCandidate] = Field(default_factory=list)
    discovered_coauthors: list[str] = Field(
        default_factory=list,
        description="自主调研从代表作署名记录自动提取的合作者名单，向后兼容旧运行目录。",
    )


# ---------------------------------------------------------------------------
# Part A — Module 3 Contract: Full-Text Waterfall & Citation Anchor Slices
# ---------------------------------------------------------------------------


class VersionReadInfo(BaseModel):
    source_tier: Literal["L1_arxiv_html", "L2_acl_pdf", "L3_preprint_fallback", "L4_none"]
    parser_engine: Literal["arxiv_html", "grobid", "pymupdf", "none"]
    read_url: str = ""
    version_label: str = Field(description="Human-readable label of the exact version parsed.")


class DocParagraph(BaseModel):
    para_idx: int = Field(ge=0)
    section_title: str = ""
    text: str


class CitationAnchorSlice(BaseModel):
    slice_id: str
    para_idx: int = Field(ge=0)
    section_title: str = ""
    anchor_text: str = Field(description="Matched citation marker, e.g. 'Wang et al. (2023)' or '[24]'.")
    bib_entry_matched: str = ""
    initial_text: str


class ParsedCitationDoc(BaseModel):
    citing_work_id: str
    target_work_id: str
    has_fulltext: bool
    version_read: VersionReadInfo
    paragraphs: list[DocParagraph] = Field(default_factory=list)
    initial_slices: list[CitationAnchorSlice] = Field(default_factory=list)
    fallback_notes: str = ""

    @model_validator(mode="after")
    def _check_fulltext_consistency(self) -> "ParsedCitationDoc":
        if not self.has_fulltext and self.version_read.source_tier != "L4_none":
            raise ValueError("has_fulltext=False must use source_tier='L4_none'.")
        if self.has_fulltext and not self.paragraphs:
            raise ValueError(f"has_fulltext=True requires non-empty paragraphs for {self.citing_work_id}.")
        return self


class ParsedCorpusResult(BaseModel):
    documents: list[ParsedCitationDoc] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Part B — Module 4 Contract: Evidence Table & Decision Trace
# ---------------------------------------------------------------------------


class MentionItem(BaseModel):
    section_title: str = ""
    location_label: str = Field(description="Paragraph or page indicator, e.g. 'Section 3.2, Para 14'.")
    para_idx: int | None = Field(default=None, ge=0)
    verbatim_quote: str = Field(min_length=5)
    was_expanded: bool = False


class NotableAuthor(BaseModel):
    name: str
    author_role: AuthorRole
    affiliation: str = ""
    honor_title: str
    verification_source_type: Literal[
        "static_fellow_snapshot",
        "acl_directory",
        "official_homepage",
        "wikidata_verified",
        "openalex_metric_only",
    ]
    verification_url: str
    verification_snippet: str
    team_phrasing_required: bool = True

    @model_validator(mode="after")
    def _check_restraint_and_url(self) -> "NotableAuthor":
        if not self.verification_url.strip().startswith(("http://", "https://")):
            raise ValueError(f"NotableAuthor {self.name} requires a valid http(s) verification_url.")
        if self.author_role != AuthorRole.sole and not self.team_phrasing_required:
            raise ValueError(
                f"Co-author restraint violation (R3): {self.name} has role={self.author_role.value}, "
                "so team_phrasing_required must be True."
            )
        return self


class EvidenceRecord(BaseModel):
    evidence_id: str = Field(description="Global unique evidence tag, e.g., W1-E01")
    target_work_id: str
    citing_work_id: str
    citing_title: str
    citing_year: int
    citing_venue: str = ""
    doi: str = ""
    arxiv_id: str = ""
    merged_versions: list[VersionRef] = Field(min_length=1)
    version_read: VersionReadInfo
    verification_status: VerificationStatus
    citation_category: CitationCategory
    secondary_positive_evaluation: bool = False
    included_in_positive_impact: bool
    mentions: list[MentionItem] = Field(default_factory=list)
    notable_authors: list[NotableAuthor] = Field(default_factory=list)
    decision_rationale: str = Field(min_length=5)
    linked_trace_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_orthogonal_status_and_inclusion(self) -> "EvidenceRecord":
        if self.verification_status == VerificationStatus.Unverified_No_FullText:
            if self.citation_category != CitationCategory.Unknown_No_FullText:
                raise ValueError(
                    "R4 violation: Unverified_No_FullText must pair with citation_category=Unknown_No_FullText."
                )
            if self.included_in_positive_impact:
                raise ValueError("R4 violation: Unverified_No_FullText cannot be included_in_positive_impact.")
        else:
            if self.citation_category == CitationCategory.Unknown_No_FullText:
                raise ValueError(
                    "R4 violation: Verified_FullText cannot use citation_category=Unknown_No_FullText."
                )
            expected_positive = self.citation_category in POSITIVE_IMPACT_CATEGORIES
            if self.included_in_positive_impact != expected_positive:
                raise ValueError(
                    f"R2/R4 violation: citation_category={self.citation_category.value} requires "
                    f"included_in_positive_impact={expected_positive}."
                )
        return self


class DecisionTraceEvent(BaseModel):
    trace_id: str = Field(description="Unique trace ID, e.g., TR-001")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    target_work_id: str
    citing_work_id: str = ""
    trigger_code: TriggerCode
    observed_gap: str
    action_taken: str
    action_result: str
    conclusion_delta: str = Field(
        description="Counterfactual impact: how conclusions would degrade without this action."
    )


# ---------------------------------------------------------------------------
# Part B — Module 5 Contract: Coverage Stats & Restraint Audit
# ---------------------------------------------------------------------------


class WorkCoverageBreakdown(BaseModel):
    target_work_id: str
    raw_citation_records: int = Field(ge=0)
    deduplicated_total: int = Field(ge=0)
    selected_for_fulltext: int = Field(ge=0)
    skipped_by_budget: int = Field(ge=0)
    positive_impact_count: int = Field(ge=0)
    method_adoption_count: int = Field(ge=0)
    method_extension_count: int = Field(ge=0)
    positive_eval_only_count: int = Field(ge=0)
    resource_reuse_only_count: int = Field(ge=0)
    background_filtered_count: int = Field(ge=0)
    negative_filtered_count: int = Field(ge=0)
    unknown_no_fulltext_count: int = Field(ge=0)

    def validate_conservation(self) -> None:
        if self.raw_citation_records < self.deduplicated_total:
            raise ValueError(
                f"[{self.target_work_id}] raw_citation_records ({self.raw_citation_records}) "
                f"< deduplicated_total ({self.deduplicated_total})."
            )
        if self.deduplicated_total != self.selected_for_fulltext + self.skipped_by_budget:
            raise ValueError(
                f"[{self.target_work_id}] deduplicated_total ({self.deduplicated_total}) != "
                f"selected_for_fulltext ({self.selected_for_fulltext}) + skipped_by_budget ({self.skipped_by_budget})."
            )
        pos_sum = (
            self.method_adoption_count
            + self.method_extension_count
            + self.positive_eval_only_count
        )
        if self.positive_impact_count != pos_sum:
            raise ValueError(
                f"[{self.target_work_id}] positive_impact_count ({self.positive_impact_count}) != "
                f"method_adoption + method_extension + positive_eval_only ({pos_sum})."
            )
        checked_sum = (
            self.positive_impact_count
            + self.resource_reuse_only_count
            + self.background_filtered_count
            + self.negative_filtered_count
            + self.unknown_no_fulltext_count
        )
        if self.selected_for_fulltext != checked_sum:
            raise ValueError(
                f"[{self.target_work_id}] selected_for_fulltext ({self.selected_for_fulltext}) != "
                f"category sum ({checked_sum})."
            )

    @model_validator(mode="after")
    def _enforce_conservation(self) -> "WorkCoverageBreakdown":
        self.validate_conservation()
        return self


class CoverageStats(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    scholar_name_zh: str
    scholar_name_en: str
    per_work: list[WorkCoverageBreakdown] = Field(min_length=1)


class AuditViolation(BaseModel):
    rule_id: str = Field(description="Rule code, e.g., AUD-TAG, AUD-QUOTE, AUD-HYPE, AUD-COAUTHOR, AUD-RESOURCE")
    severity: Literal["error", "warning"]
    location: str
    message: str


class AuditReport(BaseModel):
    passed: bool
    revision_rounds: int = Field(default=0, ge=0)
    violations: list[AuditViolation] = Field(default_factory=list)
    summary: str = ""


# ---------------------------------------------------------------------------
# Stage 3 Contracts — Bonus 1 (Ecosystem) & Bonus 3 (Human Audit + Ablation)
# ---------------------------------------------------------------------------


class EcosystemArtifactRecord(BaseModel):
    artifact_id: str
    name: str
    platform: Literal["github", "huggingface_dataset", "huggingface_model"]
    repo_id: str
    url: str
    linked_work_id: str = ""
    related_paper_title: str = ""
    scholar_role_note: str = ""
    fetch_status: Literal["ok", "unavailable"] = "ok"
    description: str = ""
    stars: int | None = Field(default=None, ge=0)
    forks: int | None = Field(default=None, ge=0)
    open_issues: int | None = Field(default=None, ge=0)
    watchers: int | None = Field(default=None, ge=0)
    downloads_30d: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    downstream_model_count: int | None = Field(default=None, ge=0)
    downstream_examples: list[str] = Field(default_factory=list)
    primary_language_or_task: str = ""
    license_name: str = ""
    last_updated: str = ""
    note: str = ""

    @model_validator(mode="after")
    def _check_url(self) -> "EcosystemArtifactRecord":
        if not self.url.strip().startswith(("http://", "https://")):
            raise ValueError(f"EcosystemArtifactRecord {self.artifact_id} requires a valid http(s) url.")
        return self


class EcosystemImpactResult(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    scholar_name_zh: str
    scholar_name_en: str
    isolation_statement: str = "开源项目与数据集社区指标独立呈现，不计入学术论文正文正向施引篇数。"
    artifacts: list[EcosystemArtifactRecord] = Field(default_factory=list)


class ErrorCauseCode(str, Enum):
    None_Match = "None_Match"
    Survey_Exposition_Overreach = "Survey_Exposition_Overreach"
    Baseline_Comparison_Overreach = "Baseline_Comparison_Overreach"
    Self_Or_Coauthor_Boundary = "Self_Or_Coauthor_Boundary"
    Resource_Vs_Method_Boundary = "Resource_Vs_Method_Boundary"
    Paywall_Or_Parser_Limitation = "Paywall_Or_Parser_Limitation"
    Implicit_Contrast_Or_Context_Gap = "Implicit_Contrast_Or_Context_Gap"


class HumanAuditItem(BaseModel):
    evidence_id: str
    target_work_id: str
    citing_work_id: str
    citing_title: str
    system_category: CitationCategory
    human_gold_category: CitationCategory
    category_match: bool
    is_self_or_core_coauthor: bool = False
    overlapping_authors: list[str] = Field(default_factory=list)
    quote_verified_in_fulltext: bool = True
    notable_author_verified: bool = True
    error_cause: ErrorCauseCode = ErrorCauseCode.None_Match
    audit_notes: str = Field(min_length=5)

    @model_validator(mode="after")
    def _check_match_consistency(self) -> "HumanAuditItem":
        expected_match = self.system_category == self.human_gold_category
        if self.category_match != expected_match:
            raise ValueError(
                f"Audit item {self.evidence_id}: category_match={self.category_match} "
                f"conflicts with system={self.system_category.value} vs gold={self.human_gold_category.value}."
            )
        if not self.category_match and self.error_cause == ErrorCauseCode.None_Match:
            raise ValueError(
                f"Mismatched audit item {self.evidence_id} must specify a non-None_Match error_cause."
            )
        return self


class HumanAuditDiffResult(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    source_run_id: str = "final_raw"
    sampled_count: int = Field(ge=35)
    exact_category_matches: int = Field(ge=0)
    exact_accuracy: float = Field(ge=0.0, le=1.0)
    self_or_coauthor_count: int = Field(ge=0)
    spotlight_cases: list[str] = Field(default_factory=list)
    error_breakdown: dict[str, int] = Field(default_factory=dict)
    items: list[HumanAuditItem] = Field(min_length=35)

    @model_validator(mode="after")
    def _check_counts(self) -> "HumanAuditDiffResult":
        if self.sampled_count != len(self.items):
            raise ValueError(
                f"sampled_count ({self.sampled_count}) must equal len(items) ({len(self.items)})."
            )
        actual_matches = sum(1 for item in self.items if item.category_match)
        if self.exact_category_matches != actual_matches:
            raise ValueError(
                f"exact_category_matches ({self.exact_category_matches}) must equal "
                f"actual matching items ({actual_matches})."
            )
        return self


class AblationSystemMetrics(BaseModel):
    system_id: Literal["direct_llm_qa", "s2_snippet_only", "citeprobe_full", "citeprobe_full_third_party"]
    system_label_zh: str
    evaluated_count: int = Field(ge=1)
    accuracy_7class: float = Field(ge=0.0, le=1.0)
    macro_f1_7class: float = Field(ge=0.0, le=1.0)
    positive_precision: float = Field(ge=0.0, le=1.0)
    positive_recall: float = Field(ge=0.0, le=1.0)
    positive_f1: float = Field(ge=0.0, le=1.0)
    resource_separation_f1: float = Field(ge=0.0, le=1.0)
    verbatim_quote_grounding_rate: float = Field(ge=0.0, le=1.0)
    hallucinated_or_unverified_rate: float = Field(ge=0.0, le=1.0)
    prestige_verification_accuracy: float = Field(ge=0.0, le=1.0)
    restraint_compliance_rate: float = Field(ge=0.0, le=1.0)
    notes: str = ""


class AblationBenchmarkResult(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    benchmark_sample_size: int = Field(ge=35)
    systems: list[AblationSystemMetrics] = Field(min_length=3)
    key_findings: list[str] = Field(min_length=1)


# ---------------------------------------------------------------------------
# Stage 4 Contracts — Release Desensitization, Conservation & Replay Check
# ---------------------------------------------------------------------------


class ReleaseCheckItem(BaseModel):
    check_id: str
    category: Literal["security", "reproducibility", "conservation", "deliverable"]
    passed: bool
    detail: str
    checked_paths: list[str] = Field(default_factory=list)


class ReleaseCheckResult(BaseModel):
    passed: bool
    checked_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    target_runs: list[str] = Field(default_factory=list)
    checks: list[ReleaseCheckItem] = Field(default_factory=list)
    blocking_failures: list[str] = Field(default_factory=list)
    summary: str


# ---------------------------------------------------------------------------
# JSON / JSONL I/O Helpers
# ---------------------------------------------------------------------------

TModel = TypeVar("TModel", bound=BaseModel)


def write_json_model(path: str | Path, model: BaseModel, *, exclude=None) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(model.model_dump_json(indent=2, exclude=exclude), encoding="utf-8")
    return target


def read_json_model(path: str | Path, model_cls: type[TModel]) -> TModel:
    return model_cls.model_validate_json(Path(path).read_text(encoding="utf-8"))


def write_jsonl_models(path: str | Path, models: list[BaseModel]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [m.model_dump_json() for m in models]
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return target


def read_jsonl_models(path: str | Path, model_cls: type[TModel]) -> list[TModel]:
    target = Path(path)
    if not target.exists():
        return []
    result: list[TModel] = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line:
            result.append(model_cls.model_validate_json(line))
    return result
