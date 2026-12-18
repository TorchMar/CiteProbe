"""Part B — Module 5: Deterministic Coverage Stats, Restraint Auditor & Report Renderer.

Maintained by GPT for stage three. Implements three responsibilities:

1. Pure-Python deterministic ``CoverageStats`` aggregation with conservation checks.
2. ``RestraintAuditor``: hard restraint red-lines (AUD-TAG / AUD-QUOTE / AUD-HYPE /
   AUD-COAUTHOR / AUD-RESOURCE / AUD-CNFORMAT / AUD-ECOSYSTEM) with up to 2 automatic revision rounds.
3. Rendering of ``survey_report.md`` and a single-file, offline interactive ``survey_report.html``.
"""

from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path

from citeprobe.contracts import (
    AblationBenchmarkResult,
    AuditReport,
    AuditViolation,
    CandidatePoolResult,
    CitationCategory,
    CoverageStats,
    DecisionTraceEvent,
    EcosystemImpactResult,
    EvidenceRecord,
    HumanAuditDiffResult,
    ScholarConfig,
    WorkCoverageBreakdown,
    WorkSelectionResult,
)
from citeprobe.infra.cache import CacheMissInReplayError
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient
from citeprobe.reporting.dashboard import (
    ROLE_LABELS,
    _name_keys,
    build_report_reconciliation_pack,
    coauthor_keys,
    detect_coauthor_overlap,
    ecosystem_markdown,
    fulltext_status,
    independence_statement,
    render_dashboard,
    sanitize_external_text,
    unmatched_label,
)
from citeprobe.verification.prestige_verifier import _name_pattern
from citeprobe.verification.verification_agent import uses_frozen_prompt

logger = logging.getLogger(__name__)

# Backward-compatible Stage 3 Task 2 helper alias
_detect_coauthor_overlap = detect_coauthor_overlap

# ---------------------------------------------------------------------------
# Audit lexicons
# ---------------------------------------------------------------------------

HYPE_WORDS = [
    "盛赞",
    "广泛赞誉",
    "开创性突破",
    "颠覆性",
    "无可替代",
    "不存在负面",
    "学界公认唯一",
    "举世瞩目",
    "无与伦比",
    "登峰造极",
]

TEAM_TERMS = ["团队", "课题组", "合著", "共同作者", "所在团队"]
PERSONAL_TERMS = ["盛赞", "高度评价", "亲自采用", "本人", "亲自", "褒奖", "大力推荐"]

_TAG_RE = re.compile(r"\[W\d+-E\d+\]")
_CHIP_INJECT_RE = re.compile(r"(?<![A-Za-z0-9_-])\[?(W\d+-E\d+)\]?(?![A-Za-z0-9_-])")
_ORDERED_ITEM_RE = re.compile(r"^\d+[.、]\s+(.*)$")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_SENT_BOUNDARY_RE = re.compile(r"[。！？!?\n]")
# 中文词后紧跟括号英文注释（如「机器翻译（Machine Translation）」「某边界（R3）」「人工智能（AI）」），违反克制格式铁律。
_CN_PAREN_EN_RE = re.compile(r"[\u4e00-\u9fff]\s*[（(]\s*[A-Za-z][A-Za-z0-9_\s./-]{1,}\s*[)）]")


def _strip_think_and_fences(text: str) -> str:
    """Strip reasoning <think> blocks and an outer Markdown code fence from raw LLM text."""
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    fence = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    return cleaned


# ---------------------------------------------------------------------------
# 1. Deterministic coverage stats
# ---------------------------------------------------------------------------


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


def _sections_named(text: str, keyword: str) -> list[str]:
    """Return bodies of all '####' sections whose heading contains keyword, stopping at any 1-4 level heading."""
    headings = list(re.finditer(r"(?m)^(#{1,4})\s+([^\n]*)$", text))
    result: list[str] = []
    for idx, match in enumerate(headings):
        if match.group(1) != "####":
            continue
        heading = match.group(2).strip()
        if keyword in heading:
            end = headings[idx + 1].start() if idx + 1 < len(headings) else len(text)
            result.append(text[match.end() : end])
    return result


class RestraintAuditor:
    """Pure-Python rule auditor enforcing the restraint red-lines."""

    def __init__(self, corpus_store: CorpusStore) -> None:
        self.corpus_store = corpus_store

    def audit(
        self,
        report_text: str,
        evidence_records: list[EvidenceRecord],
        ecosystem: EcosystemImpactResult | None = None,
        human_audit: HumanAuditDiffResult | None = None,
        ablation: AblationBenchmarkResult | None = None,
        config: ScholarConfig | None = None,
        pool: CandidatePoolResult | None = None,
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        violations += self._audit_tag(report_text, evidence_records)
        violations += self._audit_claims(report_text, evidence_records)
        violations += self._audit_quote(evidence_records)
        violations += self._audit_hype(report_text)
        violations += self._audit_coauthor(report_text, evidence_records)
        violations += self._audit_resource(report_text, evidence_records)
        violations += self._audit_cn_paren(report_text)
        violations += self._audit_ecosystem(report_text, ecosystem)
        if config is not None and pool is not None:
            violations += self._audit_independence(report_text, evidence_records, config, pool)
        if (ecosystem and ecosystem.artifacts) or human_audit or ablation:
            extension = ecosystem_markdown(ecosystem, human_audit, ablation)
            violations += self._audit_hype(extension)
            violations += self._audit_cn_paren(extension)
        return violations

    def _audit_independence(
        self,
        report_text: str,
        evidence_records: list[EvidenceRecord],
        config: ScholarConfig,
        pool: CandidatePoolResult,
    ) -> list[AuditViolation]:
        overlaps = detect_coauthor_overlap(config, pool)
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        disclosure_terms = _INDEPENDENCE_DISCLOSURES
        violations: list[AuditViolation] = []
        for record in evidence_records:
            if not record.included_in_positive_impact or not overlaps.get(record.citing_work_id):
                continue
            tagged_sentences = [
                sentence
                for section in positive_sections
                for sentence in re.split(r"(?<=[。！？!?])\s*|\n", section)
                for _ in range(sentence.count(f"[{record.evidence_id}]"))
                if f"[{record.evidence_id}]" in sentence
            ]
            target_keys = _name_keys(config.scholar_name_en)
            target_is_author = any(
                target_keys.intersection(_name_keys(name)) for name in overlaps[record.citing_work_id]
            )
            acceptable = all(
                any(term in sentence for term in disclosure_terms)
                and not any(term in sentence for term in _INDEPENDENCE_CONTRADICTIONS)
                and not re.search(
                    r"(?:无|没有|并非|不是|不属于|未见).{0,8}(?:合著|合作团队|延续|共同署名)", sentence
                )
                and (
                    target_is_author
                    or not any(
                        term in sentence
                        for term in (
                            "本人参与署名",
                            "目标学者参与署名",
                            f"{config.scholar_name_zh}本人",
                            "目标学者本人",
                            f"{config.scholar_name_zh}参与署名",
                            f"{config.scholar_name_en}参与署名",
                        )
                    )
                )
                for sentence in tagged_sentences
            )
            if not tagged_sentences or not acceptable:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-INDEPENDENCE",
                        severity="error",
                        location=record.evidence_id,
                        message="合著延续性正向证据必须在引用所在句披露合作关系。",
                    )
                )
        return violations

    def _audit_ecosystem(
        self, report_text: str, ecosystem: EcosystemImpactResult | None = None
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        repo_patterns = [
            re.escape(art.repo_id)
            for art in (ecosystem.artifacts if ecosystem else [])
            if art.repo_id and "/" in art.repo_id
        ]
        terms = [
            r"GitHub\s*(?:Stars?|星标|仓库|Forks?)",
            r"Hugging\s*Face",
            r"近三十日下载",
            r"下载量",
            r"派生仓库",
            r"下游模型数量",
            r"ECO-\d+",
            *repo_patterns,
        ]
        ecosystem_terms = re.compile("|".join(terms), re.IGNORECASE)
        for section in positive_sections:
            match = ecosystem_terms.search(section)
            if match:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-ECOSYSTEM",
                        severity="error",
                        location=match.group(0),
                        message="开源生态指标不得混入论文正向学术影响结论。",
                    )
                )
        return violations

    def _audit_tag(self, report_text: str, evidence_records: list[EvidenceRecord]) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        valid_ids = {r.evidence_id for r in evidence_records}
        positive_ids = {r.evidence_id for r in evidence_records if r.included_in_positive_impact}
        tags = [m.group(0) for m in _TAG_RE.finditer(report_text)]
        seen: set[str] = set()
        for tag in tags:
            eid = tag[1:-1]
            seen.add(eid)
            if eid not in valid_ids:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-TAG",
                        severity="error",
                        location=tag,
                        message=f"报告引用了不存在的证据标签 {tag}（幻觉标签）。",
                    )
                )
        for eid in sorted(positive_ids):
            if eid not in seen:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-TAG",
                        severity="error",
                        location=eid,
                        message=f"正向实质影响证据 [{eid}] 未在正文中被引用。",
                    )
                )
        if positive_ids and re.search(r"(?m)^#{3,4}\s+", report_text):
            positive_body = "\n".join(_sections_named(report_text, "正向实质学术影响核查结论"))
            pos_seen = {m.group(0)[1:-1] for m in _TAG_RE.finditer(positive_body)}
            for eid in sorted(positive_ids):
                if eid in seen and eid not in pos_seen:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-TAG",
                            severity="error",
                            location=eid,
                            message=f"正向实质影响证据 [{eid}] 必须在「正向实质学术影响核查结论」小节内引用。",
                        )
                    )
        return violations

    def _audit_claims(self, text: str, records: list[EvidenceRecord]) -> list[AuditViolation]:
        """Check the claim next to a real tag, even if every ID appears somewhere."""
        by_id = {r.evidence_id: r for r in records}
        categories = {
            CitationCategory.Method_Adoption: r"直接采用了|采用了(?:该|原|目标)方法",
            CitationCategory.Method_Extension: r"方法扩展|进行了扩展|扩展了(?:该|原|目标)方法",
            CitationCategory.Positive_Evaluation: r"给出了明确的正面技术评价",
            CitationCategory.Resource_Reuse_Only: r"仅复用|仅资源复用",
            CitationCategory.Background_Mention: r"属于背景提及|为背景提及",
            CitationCategory.Unknown_No_FullText: r"引用用途未知|因公开全文缺失",
        }
        violations = []
        work_id = ""
        section = ""
        for line in text.splitlines():
            if line.startswith("#"):
                section = line.lstrip("# ").strip()
                heading = re.match(r"^###\s+(W\d+)\b", line)
                if heading:
                    work_id = heading[1]
                continue
            for claim in re.split(r"[。！？；]", line):
                tags = _TAG_RE.findall(claim)
                if not tags:
                    continue
                titles = re.findall(r"《([^》]+)》", claim)
                prose = re.sub(r"《[^》]+》", "", claim)
                for tag in tags:
                    record = by_id.get(tag[1:-1])
                    if not record:
                        continue
                    error = ""
                    if work_id and work_id != record.target_work_id:
                        error = "证据属于其他代表作"
                    elif len(titles) == 1 and record.citing_title.strip() != titles[0].strip():
                        error = "施引论文题名与证据不符"
                    elif (
                        "正向实质学术影响核查结论" in section
                        and not record.included_in_positive_impact
                        and not re.search(r"未计入|不计入|背景提及|负面|未知|无全文", prose)
                    ):
                        error = "正向结论引用了未计入正向影响的记录"
                    elif (
                        "配套资源复用独立说明" in section
                        and record.citation_category != CitationCategory.Resource_Reuse_Only
                    ):
                        error = "资源复用小节引用了其他类别"
                    elif record.included_in_positive_impact and re.search(r"不计入正向|未计入正向", prose):
                        error = "正文排除了已计入正向影响的证据"
                    elif any(
                        cat != record.citation_category and re.search(pattern, prose)
                        for cat, pattern in categories.items()
                    ):
                        error = "正文的引用性质与证据分类不符"
                    if error:
                        violations.append(
                            AuditViolation(
                                rule_id="AUD-CLAIM",
                                severity="error",
                                location=record.evidence_id,
                                message=f"{error}，请核对 {tag} 对应的《{record.citing_title}》。",
                            )
                        )
        return violations

    def _audit_quote(self, evidence_records: list[EvidenceRecord]) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        for r in evidence_records:
            if not r.mentions:
                if r.included_in_positive_impact:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-QUOTE",
                            severity="error",
                            location=r.evidence_id,
                            message="正向判断缺少可定位的原文短引。",
                        )
                    )
                continue
            try:
                doc = self.corpus_store.get_doc(r.citing_work_id)
            except KeyError:
                paragraphs = {}
            else:
                paragraphs = {p.para_idx: " ".join(p.text.split()).lower() for p in doc.paragraphs}
            for m in r.mentions:
                quote = " ".join(m.verbatim_quote.split()).lower()
                if not quote or quote not in paragraphs.get(m.para_idx, ""):
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-QUOTE",
                            severity="error",
                            location=f"{r.evidence_id}",
                            message=f"证据 [{r.evidence_id}] 的原文短引无法在 Para {m.para_idx} 中回查。",
                        )
                    )
        return violations

    def _audit_hype(self, report_text: str) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        for word in HYPE_WORDS:
            if word in report_text:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-HYPE",
                        severity="error",
                        location=word,
                        message=f"报告使用了浮夸拔高词汇「{word}」，请改为克制客观表述。",
                    )
                )
        return violations

    def _audit_coauthor(
        self, report_text: str, evidence_records: list[EvidenceRecord]
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        names: set[str] = set()
        for r in evidence_records:
            for na in r.notable_authors:
                if na.team_phrasing_required:
                    names.add(na.name)
        boundaries = [m.start() for m in _SENT_BOUNDARY_RE.finditer(report_text)]
        for name in names:
            for m in re.finditer(_name_pattern(name), report_text, flags=re.IGNORECASE):
                sent_start = 0
                sent_end = len(report_text)
                for b in boundaries:
                    if b < m.start():
                        sent_start = b + 1
                    elif b >= m.end():
                        sent_end = b
                        break
                sentence = report_text[sent_start:sent_end]
                start = max(sent_start, m.start() - 25)
                end = min(sent_end, m.end() + 25)
                window = report_text[start:end]
                has_team = any(t in window for t in TEAM_TERMS)
                has_personal = any(p in sentence for p in PERSONAL_TERMS)
                # A byline in the selection rationale reports authorship, not an endorsement.
                byline = report_text[sent_start : m.start()].rstrip().endswith("第一作者为") and (
                    report_text[m.end() : sent_end]
                    .lstrip()
                    .startswith(("，双库最高被引", "，可用来源最高被引"))
                )
                if (not has_team and not byline) or has_personal:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-COAUTHOR",
                            severity="error",
                            location=name,
                            message=(
                                f"高声望学者「{name}」作为共同作者被个人化表述（同句邻近未见团队措辞或含个人化赞誉词），"
                                "须改写为「某某学者所在团队」等克制表述。"
                            ),
                        )
                    )
        return violations

    def _audit_resource(
        self, report_text: str, evidence_records: list[EvidenceRecord]
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        resource_ids = {
            r.evidence_id
            for r in evidence_records
            if r.citation_category == CitationCategory.Resource_Reuse_Only
        }
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        for section in positive_sections:
            for eid in resource_ids:
                if f"[{eid}]" in section:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-RESOURCE",
                            severity="error",
                            location=eid,
                            message=(
                                f"仅资源复用证据 [{eid}] 被混入「正向实质学术影响核查结论」小节，"
                                "应单列于「配套资源复用独立说明」。"
                            ),
                        )
                    )
        for eid in resource_ids:
            for sent in re.split(r"(?<=[。；;.!?])\s*", report_text):
                if f"[{eid}]" not in sent:
                    continue
                mislabeled = False
                if (
                    "采用了原方法" in sent
                    and not re.search(
                        r"(?:未显示|未发现|不能证明|并未|未|没有|不)\s*(?:其)?采用了原方法", sent
                    )
                    or "采用原方法" in sent
                    and not re.search(r"(?:未显示|未发现|不能证明|并未|未|没有|不).{0,6}采用原方法", sent)
                ):
                    mislabeled = True
                if mislabeled:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-RESOURCE",
                            severity="error",
                            location=eid,
                            message=f"仅资源复用证据 [{eid}] 与「采用了原方法」表述混写于同一句。",
                        )
                    )
        return violations

    def _audit_cn_paren(self, report_text: str) -> list[AuditViolation]:
        """Reject Chinese terms followed by a parenthetical English gloss (克制格式铁律)."""
        violations: list[AuditViolation] = []
        for m in _CN_PAREN_EN_RE.finditer(report_text):
            violations.append(
                AuditViolation(
                    rule_id="AUD-CNFORMAT",
                    severity="error",
                    location=m.group(0),
                    message=f"中文术语后紧跟括号英文注释「{m.group(0)}」，请改为中文表述或分列。",
                )
            )
        return violations


# ---------------------------------------------------------------------------
# 3. Report body generation (LLM primary, deterministic fallback)
# ---------------------------------------------------------------------------

_REPORT_AUDIT_RULES = (
    "任何中文字符后都不得用全角或半角括号夹注英文，即使中间有空格也不允许。"
    "禁止使用「中文（English）」或「中文(English)」格式，例如「摘要（Summarization）」或「某学者（ACL Fellow）」，"
    "可分别写为「摘要」或「某学者为 ACL Fellow，其所在团队……」。"
    "每个计入正向实质学术影响的证据标签（格式为 [W\\d+-E\\d+]，如 [W1-E01]）都必须在对应代表作的"
    "「#### 正向实质学术影响核查结论」小节内引用。"
    "严禁在该小节引用任何 Resource_Reuse_Only 证据标签，须将此类标签单列于"
    "「#### 配套资源复用独立说明」。"
    "凡来源独立性标记为含目标学者或合作团队的正向证据，在正文中必须明确写明系目标学者参与合著或合作团队的延续性工作，"
    "严禁将目标学者本人或核心合作者表述为独立外部团队背书。"
)
_LEGACY_REPORT_AUDIT_RULES = (
    "任何中文字符后都不得用全角或半角括号夹注英文，即使中间有空格也不允许。"
    "禁止使用「中文（English）」或「中文(English)」格式，例如「摘要（Summarization）」或「某学者（ACL Fellow）」，"
    "可分别写为「摘要」或「某学者为 ACL Fellow，其所在团队……」。"
    "每个计入正向实质学术影响的证据标签（格式为 [W\\d+-E\\d+]，如 [W1-E01]）都必须在对应代表作的"
    "「#### 正向实质学术影响核查结论」小节内引用。"
    "严禁在该小节引用任何 Resource_Reuse_Only 证据标签，须将此类标签单列于"
    "「#### 配套资源复用独立说明」。"
)
_INDEPENDENCE_DISCLOSURES = ("延续", "合著", "合作团队", "共同署名", "参与署名", "联合团队", "课题组延续")
_INDEPENDENCE_CONTRADICTIONS = ("独立第三方", "无合著关系", "没有合著关系", "不属于合作团队", "非合作团队")


def _clean_honor_for_prose(honor_title: str) -> str:
    cleaned = re.sub(r"[（(][^）)]*[)）]", "", honor_title or "").strip()
    cleaned = cleaned.replace("Member of German Academy of Sciences Leopoldina", "德国国家科学院院士")
    titles = [s.strip() for s in re.split(r"[/,]", cleaned) if s.strip()]
    return "、".join(titles)


def _actor_phrase(
    record: EvidenceRecord,
    config: ScholarConfig | None = None,
    pool: CandidatePoolResult | None = None,
) -> str:
    overlap = (
        detect_coauthor_overlap(config, pool).get(record.citing_work_id, [])
        if config is not None and pool is not None
        else []
    )
    if overlap:
        internal_keys = coauthor_keys(config, pool)
        target_keys = _name_keys(config.scholar_name_en)
        target_is_author = any(target_keys.intersection(_name_keys(name)) for name in overlap)
        external_notable = next(
            (
                author
                for author in record.notable_authors
                if not internal_keys.intersection(_name_keys(author.name))
            ),
            None,
        )
        role = "参与署名" if target_is_author else "核心合作者参与"
        actor = f"{config.scholar_name_zh}{role}的合作团队"
        if external_notable is not None:
            actor += f"与{external_notable.name}所在团队"
        return actor
    verified_fellow = next(
        (na for na in record.notable_authors if na.verification_source_type != "openalex_metric_only"),
        None,
    )
    if verified_fellow is not None:
        honor = _clean_honor_for_prose(verified_fellow.honor_title)
        actor = f"{honor} {verified_fellow.name}".strip()
        return f"{actor} 所在团队" if verified_fellow.team_phrasing_required else actor
    for na in record.notable_authors:
        if na.team_phrasing_required:
            return f"{na.name} 所在团队"
    return "后续研究团队"


_CATEGORY_VERB = {
    CitationCategory.Method_Adoption: "直接采用了该工作的核心方法",
    CitationCategory.Method_Extension: "扩展了目标方法",
    CitationCategory.Positive_Evaluation: "给出了明确的正面技术评价",
}


def _deterministic_section(
    work,
    breakdown: WorkCoverageBreakdown,
    records: list[EvidenceRecord],
    config: ScholarConfig | None = None,
    pool: CandidatePoolResult | None = None,
) -> str:
    work_records = [r for r in records if r.target_work_id == work.work_id]
    pos_records = [r for r in work_records if r.included_in_positive_impact]
    resource_records = [
        r for r in work_records if r.citation_category == CitationCategory.Resource_Reuse_Only
    ]

    lines: list[str] = []
    lines.append(f"### {work.work_id} {work.title}（{work.year}）")
    lines.append("")
    lines.append("#### 代表作遴选依据与核心贡献拆解")
    lines.append(work.selection_rationale)
    if work.contribution_summary:
        lines.append(work.contribution_summary)
    elif work.core_method_anchors:
        lines.append("核查采用的方法关键词包括 " + "、".join(work.core_method_anchors) + "。")
    if work.resource_anchors:
        lines.append(
            "资源核查检索线索包括 " + "、".join(work.resource_anchors) + "。这些线索不能单独证明资源归属。"
        )
    lines.append("")

    lines.append("#### 正向实质学术影响核查结论")
    if pos_records:
        for r in pos_records:
            actor = _actor_phrase(r, config, pool)
            verb = _CATEGORY_VERB[r.citation_category]
            if "合作团队" in actor or "联合团队" in actor:
                lines.append(f"- {actor}在《{r.citing_title}》中延续相关研究并{verb} [{r.evidence_id}]。")
            else:
                lines.append(f"- {actor}在《{r.citing_title}》中{verb} [{r.evidence_id}]。")
    else:
        lines.append("- 本次核查范围内未发现可计入正向实质影响的证据。")
    lines.append("")

    lines.append("#### 配套资源复用独立说明")
    if resource_records:
        for r in resource_records:
            lines.append(
                f"- 《{r.citing_title}》仅复用与目标作相关的评测资源，现有证据未显示其采用原方法，"
                f"不计入方法采用 [{r.evidence_id}]。"
            )
    else:
        lines.append("- 无仅资源复用记录。")
    lines.append("")

    lines.append("#### 过滤项、未知项与覆盖边界声明")
    internal_keys = coauthor_keys(config, pool)
    for record in work_records:
        if record.included_in_positive_impact or record in resource_records:
            continue
        verified = [
            a
            for a in record.notable_authors
            if a.verification_source_type != "openalex_metric_only"
            and not internal_keys.intersection(_name_keys(a.name))
        ]
        corrected = any(t.startswith("TR-B2-ROLE-") for t in record.linked_trace_ids)
        if not verified and not corrected:
            continue
        byline = "、".join(f"{a.name} 所在团队" for a in verified)
        prefix = f"{byline}参与了" if verified else ""
        honors = _clean_honor_for_prose(verified[0].honor_title) if len(verified) == 1 else ""
        if corrected:
            detail = sanitize_external_text(record.decision_rationale, 200).rstrip("。")
        elif record.citation_category == CitationCategory.Negative_Or_Limitation:
            detail = "本次查到的是对比或局限讨论"
        elif record.mentions:
            detail = "本次按背景提及过滤，合著身份不足以证明个人评价"
        else:
            detail = "未能定位可支持实质判断的原文，合著身份不足以证明个人评价"
        note = f"该学者的已核验头衔为 {honors}。" if honors else ""
        lines.append(f"- {prefix}《{record.citing_title}》，{detail} [{record.evidence_id}]。{note}")
    lines.append("")
    sources = pool.retrieval_notes.get(work.work_id, []) if pool else []
    if sources:
        lines.append("本次检索中，" + "。".join(sources) + "。统计仅覆盖实际返回的记录。")
    lines.append(
        f"本次核查去重前施引记录 {breakdown.raw_citation_records} 条，"
        f"去重后 {breakdown.deduplicated_total} 条，纳入正文精查 {breakdown.selected_for_fulltext} 篇，"
        f"受预算限制未抽样 {breakdown.skipped_by_budget} 篇。"
    )
    lines.append(
        f"其中计入正向实质影响 {breakdown.positive_impact_count} 篇"
        f"（方法采用 {breakdown.method_adoption_count} 篇、方法扩展 {breakdown.method_extension_count} 篇、"
        f"正面评价 {breakdown.positive_eval_only_count} 篇），"
        f"仅资源复用 {breakdown.resource_reuse_only_count} 篇，"
        f"背景提及过滤 {breakdown.background_filtered_count} 篇，"
        f"负面局限过滤 {breakdown.negative_filtered_count} 篇，"
        f"未完成核查 {breakdown.unknown_no_fulltext_count} 篇，"
        f"其中无全文 {sum(r.version_read.source_tier == 'L4_none' for r in work_records)} 篇，"
        f"已取得全文但预算止损 {sum(r.version_read.source_tier != 'L4_none' and r.citation_category == CitationCategory.Unknown_No_FullText for r in work_records)} 篇。"
    )
    if pos_records and config is not None and pool is not None:
        sec_overlap = detect_coauthor_overlap(config, pool)
        known = {c.citing_work_id for c in pool.candidates if c.authors}
        team_pos = sum(bool(sec_overlap.get(r.citing_work_id)) for r in pos_records)
        unknown = sum(r.citing_work_id not in known for r in pos_records)
        ext_pos = len(pos_records) - team_pos - unknown
        lines.append(
            f"上述正向记录按署名独立性拆分，{unmatched_label(pool)}团队 {ext_pos} 篇，"
            f"含目标学者或合作团队延续 {team_pos} 篇，署名待核验 {unknown} 篇。"
        )
        if sources:
            lines.append("合作关系根据代表作、历史合著和配置名单识别。未见重叠不能证明团队独立。")
    lines.append("本次结论严格限定于实际核查材料。")
    lines.append("")
    return "\n".join(lines)


def _llm_report_section(
    llm: LLMClient,
    work,
    breakdown: WorkCoverageBreakdown,
    records: list[EvidenceRecord],
    config: ScholarConfig | None = None,
    pool: CandidatePoolResult | None = None,
) -> str:
    legacy_frozen_prompt = uses_frozen_prompt(work, config)
    overlap_by_work = detect_coauthor_overlap(config, pool) if config is not None and pool is not None else {}
    candidates_by_work = (
        {candidate.citing_work_id: candidate for candidate in pool.candidates} if pool else {}
    )
    internal_keys = coauthor_keys(config, pool)
    evidence_cards = []
    for r in records:
        if r.target_work_id != work.work_id:
            continue
        card = {
            "evidence_id": r.evidence_id,
            "category": r.citation_category.value,
            "included_in_positive_impact": r.included_in_positive_impact,
            "citing_title": r.citing_title,
            "rationale": r.decision_rationale,
            "secondary_positive_evaluation": r.secondary_positive_evaluation,
            "version_read": r.version_read.version_label,
            "mentions": [
                {"section_title": m.section_title, "verbatim_quote": m.verbatim_quote} for m in r.mentions
            ],
            "notable_authors": [
                {
                    "name": na.name,
                    "role": na.author_role.value,
                    "title": na.honor_title,
                    "team_phrasing_required": na.team_phrasing_required,
                }
                for na in r.notable_authors
            ],
        }
        if not legacy_frozen_prompt:
            card["source_independence"] = (
                "含目标学者或合作团队"
                if overlap_by_work.get(r.citing_work_id)
                else unmatched_label(pool)
                if candidates_by_work.get(r.citing_work_id) and candidates_by_work[r.citing_work_id].authors
                else "待核验"
            )
            card["overlapping_coauthors"] = overlap_by_work.get(r.citing_work_id, [])
            for author_card, author in zip(card["notable_authors"], r.notable_authors):
                author_card["is_target_or_core_coauthor"] = bool(
                    internal_keys.intersection(_name_keys(author.name))
                )
        evidence_cards.append(card)
    section_title = f"{work.work_id} {work.title}（{work.year}）"
    system = (
        "你负责撰写学术影响力调研报告。只能依据提供的证据卡撰写，"
        "严禁引入证据卡之外的文献记忆或事实。必须克制客观：不得使用浮夸赞美词，"
        "涉及多作者高声望学者一律写作「某某学者所在团队」。"
        "输出 Markdown，标题层级严格固定："
        f"小节标题必须是 `### {section_title}`；"
        "其下依次使用四个 `####` 四级标题，标题名逐字等于："
        "「#### 代表作遴选依据与核心贡献拆解」「#### 正向实质学术影响核查结论」"
        "「#### 配套资源复用独立说明」「#### 过滤项、未知项与覆盖边界声明」。"
        "禁止使用 ## 或加粗序号作标题。每条正向事实末尾紧跟证据标签。"
    ) + (_LEGACY_REPORT_AUDIT_RULES if legacy_frozen_prompt else _REPORT_AUDIT_RULES)
    if not legacy_frozen_prompt:
        system += "资源锚点仅用于检索和比对，不代表目标论文发布或拥有对应数据集、代码或软件。没有明确来源证据时，不得声称资源由目标论文发布。"
    payload = {
        "代表作": work.title,
        "核心方法": work.core_method_anchors,
        "配套资源" if legacy_frozen_prompt else "待核查资源锚点（仅检索线索）": work.resource_anchors,
        "覆盖统计": breakdown.model_dump(mode="json"),
        "证据卡": evidence_cards,
    }
    if not legacy_frozen_prompt:
        payload["资源归属限制"] = (
            "资源锚点不证明目标论文发布或拥有资源，只有证据卡明确支持时才可作此归属陈述。"
        )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    try:
        text = llm.chat(messages, tier="reason", max_tokens=4096)
    except CacheMissInReplayError:
        raise
    except BudgetExceededError as exc:
        logger.warning("报告生成预算耗尽（%s），回退确定性模板。", exc)
        return ""
    except RuntimeError as exc:
        if "LLM_API_KEY" in str(exc):
            raise
        logger.warning("报告生成调用失败（%s），回退确定性模板。", exc)
        return ""
    except Exception as exc:
        logger.warning("报告生成调用失败（%s），回退确定性模板。", exc)
        return ""
    if not text:
        return ""
    cleaned = _strip_think_and_fences(text)
    return cleaned if len(cleaned.strip()) >= 50 else ""


def _generate_report_body(
    llm: LLMClient,
    selection: WorkSelectionResult,
    records: list[EvidenceRecord],
    stats: CoverageStats,
    config: ScholarConfig | None = None,
    pool: CandidatePoolResult | None = None,
) -> str:
    breakdown_by_work = {b.target_work_id: b for b in stats.per_work}
    sections: list[str] = []
    if pool and pool.retrieval_notes:
        sections.append(selection.selection_policy_summary)
    for work in selection.representative_works:
        breakdown = breakdown_by_work[work.work_id]
        # Bind titles, claim types and IDs to a single record. Historical pinned
        # runs retain their cached prose, subject to the same claim audit.
        section = ""
        if config is None or config.pinned_works:
            section = _llm_report_section(llm, work, breakdown, records, config, pool)
        if not section:
            section = _deterministic_section(work, breakdown, records, config, pool)
        sections.append(section)
    return "\n\n".join(sections)


def _revise_report(llm: LLMClient, report_text: str, violations: list[AuditViolation]) -> str:
    system = (
        "你是报告修订器。根据给定的违规清单，定向修改报告相关段落以消除全部违规，"
        "保持克制客观，不引入新事实。输出修订后的完整 Markdown 报告。"
    ) + _REPORT_AUDIT_RULES
    user = json.dumps(
        {"报告": report_text, "违规清单": [v.model_dump(mode="json") for v in violations]},
        ensure_ascii=False,
    )
    try:
        text = llm.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            tier="reason",
            max_tokens=4096,
        )
    except CacheMissInReplayError:
        raise
    except BudgetExceededError as exc:
        logger.warning("报告修订预算耗尽（%s），中止修订。", exc)
        return ""
    except RuntimeError as exc:
        if "LLM_API_KEY" in str(exc):
            raise
        logger.warning("报告修订调用失败（%s），中止修订。", exc)
        return ""
    except Exception as exc:
        logger.warning("报告修订调用失败（%s），中止修订。", exc)
        return ""
    if not text:
        return ""
    cleaned = _strip_think_and_fences(text)
    return cleaned if len(cleaned.strip()) >= 50 else ""


# ---------------------------------------------------------------------------
# 4. Rendering (Markdown + single-file interactive HTML)
# ---------------------------------------------------------------------------


def _render_markdown(
    config: ScholarConfig,
    report_body: str,
    stats: CoverageStats,
    evidence_records: list[EvidenceRecord],
    pool: CandidatePoolResult | None = None,
    ecosystem: EcosystemImpactResult | None = None,
    human_audit: HumanAuditDiffResult | None = None,
    ablation: AblationBenchmarkResult | None = None,
    all_traces: list[DecisionTraceEvent] | None = None,
) -> str:
    header = (
        f"# 学者正向学术影响力调研报告\n\n"
        f"- 目标学者：{config.scholar_name_zh}\n"
        f"- 英文署名：{config.scholar_name_en}\n"
        f"- 生成时间：{stats.generated_at}\n\n"
    )
    coverage_lines = [
        "## 覆盖漏斗统计\n",
        "| 代表作 | 去重前 | 去重后 | 精查 | 未抽样 | 取得全文 | 核查完成 | 预算止损 | 无全文 | 正向 | 方法采用 | 方法扩展 | 正面评价 | 资源复用 | 背景过滤 | 负向过滤 | 未知 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for b in stats.per_work:
        work_records = [record for record in evidence_records if record.target_work_id == b.target_work_id]
        status = fulltext_status(work_records, all_traces or [])
        coverage_lines.append(
            f"| {b.target_work_id} | {b.raw_citation_records} | {b.deduplicated_total} | "
            f"{b.selected_for_fulltext} | {b.skipped_by_budget} | {status['obtained']} | {status['verification_completed']} | "
            f"{status['budget_stopped']} | {status['no_fulltext']} | {b.positive_impact_count} | "
            f"{b.method_adoption_count} | {b.method_extension_count} | {b.positive_eval_only_count} | "
            f"{b.resource_reuse_only_count} | {b.background_filtered_count} | "
            f"{b.negative_filtered_count} | {b.unknown_no_fulltext_count} |"
        )
    if len(stats.per_work) > 1:
        totals = _coverage_total(stats)
        status_totals = fulltext_status(evidence_records, all_traces or [])
        coverage_lines.append(
            f"| 合计 | {totals['raw_citation_records']} | {totals['deduplicated_total']} | "
            f"{totals['selected_for_fulltext']} | {totals['skipped_by_budget']} | {status_totals['obtained']} | "
            f"{status_totals['verification_completed']} | {status_totals['budget_stopped']} | {status_totals['no_fulltext']} | "
            + " | ".join(
                str(totals[key])
                for key in (
                    "positive_impact_count",
                    "method_adoption_count",
                    "method_extension_count",
                    "positive_eval_only_count",
                    "resource_reuse_only_count",
                    "background_filtered_count",
                    "negative_filtered_count",
                    "unknown_no_fulltext_count",
                )
            )
            + " |"
        )
    coverage_md = "\n".join(coverage_lines) + "\n\n"

    overlap = detect_coauthor_overlap(config, pool)
    candidate_ids = (
        {candidate.citing_work_id for candidate in pool.candidates if candidate.authors} if pool else set()
    )
    coverage_md += "- " + independence_statement(evidence_records, overlap, pool) + "\n\n"

    evidence_lines = [
        "## 证据表\n",
        "| 证据编号 | 施引论文 | 年份 | 核查状态 | 引用性质 | 计入正向 | 来源独立性 | 高声望学者 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in evidence_records:
        notable = (
            "; ".join(
                f"{a.name}{' 所在团队' if a.team_phrasing_required else ''}，"
                f"{ROLE_LABELS.get(a.author_role.value, a.author_role.value)}，{a.honor_title}"
                for a in r.notable_authors
            )
            or "—"
        )
        indep_label = (
            "含目标学者或合作团队"
            if overlap.get(r.citing_work_id)
            else (unmatched_label(pool) if r.citing_work_id in candidate_ids else "待核验")
        )
        evidence_lines.append(
            f"| [{r.evidence_id}] | {r.citing_title} | {r.citing_year} | "
            f"{r.verification_status.value} | {r.citation_category.value} | "
            f"{'是' if r.included_in_positive_impact else '否'} | "
            f"{indep_label} | {notable} |"
        )
    evidence_md = "\n".join(evidence_lines) + "\n"

    optional = ecosystem_markdown(ecosystem, human_audit, ablation)
    return header + report_body + "\n\n" + coverage_md + evidence_md + ("\n\n" + optional if optional else "")


def _format_inline_md(raw_text: str) -> str:
    """Escape HTML, convert **bold** spans, and inject clickable evidence chip buttons."""
    escaped = html.escape(raw_text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return _CHIP_INJECT_RE.sub(
        r'<button type="button" class="ev-chip tag" data-eid="\1">[\1]</button>',
        escaped,
    )


def _md_to_html(md: str) -> str:
    out: list[str] = []
    list_tag: str | None = None

    def close_list() -> None:
        nonlocal list_tag
        if list_tag is not None:
            out.append(f"</{list_tag}>")
            list_tag = None

    for line in md.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            close_list()
            out.append(f"<h2>{_format_inline_md(stripped[3:])}</h2>")
        elif stripped.startswith("#### "):
            close_list()
            out.append(f"<h4>{_format_inline_md(stripped[5:])}</h4>")
        elif stripped.startswith("### "):
            close_list()
            heading_text = stripped[4:].strip()
            work_match = re.match(r"^(W\d+)\s+(.*)$", heading_text)
            if work_match:
                wid = html.escape(work_match.group(1))
                rest = _format_inline_md(work_match.group(2))
                out.append(
                    f'<h3 class="report-work-heading" data-work-heading="{wid}">'
                    f'<span class="work-badge">{wid}</span><span>{rest}</span></h3>'
                )
            else:
                out.append(f"<h3>{_format_inline_md(heading_text)}</h3>")
        elif stripped.startswith("- "):
            if list_tag != "ul":
                close_list()
                out.append("<ul>")
                list_tag = "ul"
            out.append(f"<li>{_format_inline_md(stripped[2:])}</li>")
        elif (ordered := _ORDERED_ITEM_RE.match(stripped)) is not None:
            if list_tag != "ol":
                close_list()
                out.append("<ol>")
                list_tag = "ol"
            out.append(f"<li>{_format_inline_md(ordered.group(1))}</li>")
        elif stripped == "":
            close_list()
        else:
            close_list()
            out.append(f"<p>{_format_inline_md(stripped)}</p>")
    close_list()
    return "\n".join(out)


def _render_html(
    config: ScholarConfig,
    report_body: str,
    stats: CoverageStats,
    evidence_records: list[EvidenceRecord],
    all_traces: list[DecisionTraceEvent],
    selection: WorkSelectionResult | None = None,
    pool: CandidatePoolResult | None = None,
    corpus_store: CorpusStore | None = None,
    ecosystem: EcosystemImpactResult | None = None,
    human_audit: HumanAuditDiffResult | None = None,
    ablation: AblationBenchmarkResult | None = None,
    audit_report: AuditReport | None = None,
) -> str:
    return render_dashboard(
        config,
        _md_to_html(report_body),
        stats,
        evidence_records,
        all_traces,
        selection,
        pool,
        corpus_store,
        ecosystem,
        human_audit,
        ablation,
        audit_report,
    )


# ---------------------------------------------------------------------------
# 5. M5 entrypoint
# ---------------------------------------------------------------------------


def run_part_b_m5(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    evidence_records: list[EvidenceRecord],
    all_traces: list[DecisionTraceEvent],
    out_dir: Path,
    llm: LLMClient,
    ecosystem: EcosystemImpactResult | None = None,
    human_audit: HumanAuditDiffResult | None = None,
    ablation: AblationBenchmarkResult | None = None,
) -> tuple[CoverageStats, AuditReport, dict[str, Path]]:
    """Compute coverage stats, generate & audit reports, render Markdown + HTML."""
    stats = _compute_coverage_stats(selection, pool, evidence_records)

    auditor = RestraintAuditor(corpus_store)
    report_body = _generate_report_body(llm, selection, evidence_records, stats, config, pool)

    # Only LLM report_body violations should trigger LLM _revise_report rounds.
    body_violations = auditor.audit(report_body, evidence_records, ecosystem, config=config, pool=pool)
    revision_rounds = 0
    # The frozen cache has no revision responses for the new disclosure rules.
    # Rebuild failing sections deterministically in both modes.
    frozen = all(uses_frozen_prompt(w, config) for w in selection.representative_works) and any(
        v.rule_id == "AUD-INDEPENDENCE" for v in body_violations
    )
    while (
        body_violations
        and revision_rounds < 2
        and not frozen
        and config.pinned_works
        and not any(v.rule_id == "AUD-CLAIM" for v in body_violations)
    ):
        revised = _revise_report(llm, report_body, body_violations)
        if not revised:
            break
        report_body = revised
        revision_rounds += 1
        body_violations = auditor.audit(report_body, evidence_records, ecosystem, config=config, pool=pool)

    if any(v.severity == "error" for v in body_violations):
        headings = list(re.finditer(r"^###\s+(W\d+)\b[^\n]*", report_body, re.MULTILINE))
        generated = {
            heading.group(1): report_body[heading.start() : end].strip()
            for heading, end in zip(headings, [h.start() for h in headings[1:]] + [len(report_body)])
        }
        breakdowns = {item.target_work_id: item for item in stats.per_work}
        sections = []
        for work in selection.representative_works:
            work_records = [r for r in evidence_records if r.target_work_id == work.work_id]
            section = generated.get(work.work_id, "")
            if not section or any(
                v.severity == "error"
                for v in auditor.audit(section, work_records, ecosystem, config=config, pool=pool)
            ):
                section = _deterministic_section(work, breakdowns[work.work_id], work_records, config, pool)
            sections.append(section)
        report_body = "\n\n".join(sections)

    violations = auditor.audit(report_body, evidence_records, ecosystem, human_audit, ablation, config, pool)
    errors = [v for v in violations if v.severity == "error"]
    audit_report = AuditReport(
        passed=len(errors) == 0,
        revision_rounds=revision_rounds,
        violations=violations,
        summary=(
            f"审计完成：共 {len(violations)} 项违规（其中 error {len(errors)} 项），"
            f"修订 {revision_rounds} 轮。"
        ),
    )

    md_text = _render_markdown(
        config, report_body, stats, evidence_records, pool, ecosystem, human_audit, ablation, all_traces
    )
    html_text = _render_html(
        config,
        report_body,
        stats,
        evidence_records,
        all_traces,
        selection,
        pool,
        corpus_store,
        ecosystem,
        human_audit,
        ablation,
        audit_report,
    )

    from citeprobe.reporting.dashboard import select_defense_cases

    defense_cases = select_defense_cases(evidence_records, all_traces, config, pool)
    reconciliation = build_report_reconciliation_pack(
        config,
        selection,
        pool,
        stats,
        evidence_records,
        all_traces,
        audit_report,
        defense_cases,
        corpus_store,
        ecosystem,
        human_audit,
        ablation,
    )

    md_path = out_dir / "survey_report.md"
    html_path = out_dir / "survey_report.html"
    reconciliation_path = out_dir / "defense_and_report_pack.json"
    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")
    reconciliation_path.write_text(json.dumps(reconciliation, ensure_ascii=False, indent=2), encoding="utf-8")

    return (
        stats,
        audit_report,
        {
            "survey_report_md": md_path,
            "survey_report_html": html_path,
            "defense_and_report_pack": reconciliation_path,
        },
    )
