"""Part B — Module 5: Deterministic Coverage Stats, Restraint Auditor & Report Renderer.

Assigned to DeepSeek. Implements three responsibilities:

1. Pure-Python deterministic ``CoverageStats`` aggregation with conservation checks.
2. ``RestraintAuditor``: 5 hard rules (AUD-TAG / AUD-QUOTE / AUD-HYPE /
   AUD-COAUTHOR / AUD-RESOURCE) with up to 2 automatic revision rounds.
3. Rendering of ``survey_report.md`` and a single-file, offline ``survey_report.html``.
"""

from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path

from jinja2 import Template
from markupsafe import Markup

from citeprobe.contracts import (
    AuditReport,
    AuditViolation,
    CandidatePoolResult,
    CitationCategory,
    CoverageStats,
    DecisionTraceEvent,
    EvidenceRecord,
    EcosystemImpactResult,
    HumanAuditDiffResult,
    AblationBenchmarkResult,
    POSITIVE_IMPACT_CATEGORIES,
    ScholarConfig,
    TriggerCode,
    WorkCoverageBreakdown,
    WorkSelectionResult,
)
from citeprobe.infra.cache import CacheMissInReplayError
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient
from citeprobe.part_b.prestige_verifier import _name_pattern
from citeprobe.part_b.dashboard import ecosystem_markdown, render_dashboard, detect_coauthor_overlap, independence_statement

logger = logging.getLogger(__name__)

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
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
# 中文词后紧跟括号英文注释（如「机器翻译（Machine Translation）」），违反克制格式铁律。
_CN_PAREN_EN_RE = re.compile(r"[一-鿿]\s*[（(][A-Za-z][A-Za-z\s-]{2,}[)）]")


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
    return {"target_work_id": "合计", **{name: sum(getattr(b, name) for b in stats.per_work) for name in fields}}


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
    """Return bodies of all '####' sections whose heading contains keyword."""
    blocks = re.split(r"(?m)^####\s+", text)
    result: list[str] = []
    for block in blocks[1:]:
        lines = block.split("\n", 1)
        heading = lines[0].strip()
        body = lines[1] if len(lines) > 1 else ""
        if keyword in heading:
            result.append(body)
    return result


class RestraintAuditor:
    """Pure-Python rule auditor enforcing the 5 restraint red-lines."""

    def __init__(self, corpus_store: CorpusStore) -> None:
        self.corpus_store = corpus_store

    def audit(
        self, report_text: str, evidence_records: list[EvidenceRecord],
        ecosystem: EcosystemImpactResult | None = None,
        human_audit: HumanAuditDiffResult | None = None,
        ablation: AblationBenchmarkResult | None = None,
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        violations += self._audit_tag(report_text, evidence_records)
        violations += self._audit_quote(evidence_records)
        violations += self._audit_hype(report_text)
        violations += self._audit_coauthor(report_text, evidence_records)
        violations += self._audit_resource(report_text, evidence_records)
        violations += self._audit_cn_paren(report_text)
        violations += self._audit_ecosystem(report_text, ecosystem)
        if (ecosystem and ecosystem.artifacts) or human_audit or ablation:
            extension = ecosystem_markdown(ecosystem, human_audit, ablation)
            violations += self._audit_hype(extension)
            violations += self._audit_cn_paren(extension)
        return violations

    def _audit_ecosystem(self, report_text: str, ecosystem=None) -> list[AuditViolation]:
        violations = []
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        ecosystem_terms = re.compile(r"GitHub\s+Stars?|Hugging\s*Face|下载量|ECO-\d+", re.IGNORECASE)
        for section in positive_sections:
            match = ecosystem_terms.search(section)
            if match:
                violations.append(AuditViolation(
                    rule_id="AUD-ECOSYSTEM", severity="error", location=match.group(),
                    message="开源生态指标不得混入论文正向学术影响结论。",
                ))
        return violations

    def _audit_tag(
        self, report_text: str, evidence_records: list[EvidenceRecord]
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        valid_ids = {r.evidence_id for r in evidence_records}
        positive_ids = {
            r.evidence_id for r in evidence_records if r.included_in_positive_impact
        }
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
        for eid in positive_ids:
            if eid not in seen:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-TAG",
                        severity="error",
                        location=eid,
                        message=f"正向实质影响证据 [{eid}] 未在正文中被引用。",
                    )
                )
        return violations

    def _audit_quote(self, evidence_records: list[EvidenceRecord]) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        for r in evidence_records:
            if not r.mentions:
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
        for name in names:
            for m in re.finditer(_name_pattern(name), report_text, flags=re.IGNORECASE):
                start = max(0, m.start() - 25)
                end = min(len(report_text), m.end() + 25)
                window = report_text[start:end]
                has_team = any(t in window for t in TEAM_TERMS)
                if not has_team:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-COAUTHOR",
                            severity="error",
                            location=name,
                            message=(
                                f"高声望学者「{name}」作为共同作者被个人化表述（邻近 25 字内未见团队措辞），"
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
        # Also forbid mixing a POSITIVE "adopted the method" claim with a resource-only tag.
        for eid in resource_ids:
            for sent in re.split(r"(?<=[。；;.!?])\s*", report_text):
                if f"[{eid}]" not in sent:
                    continue
                mislabeled = False
                if "采用了原方法" in sent:
                    mislabeled = True
                elif "采用原方法" in sent and "未采用原方法" not in sent and "不采用原方法" not in sent:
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
)


def _actor_phrase(record: EvidenceRecord) -> str:
    for na in record.notable_authors:
        if na.team_phrasing_required:
            return f"{na.name} 所在团队"
    return "后续研究团队"


_CATEGORY_VERB = {
    CitationCategory.Method_Adoption: "直接采用了该工作的核心方法",
    CitationCategory.Method_Extension: "在该工作基础上对核心方法进行了扩展",
    CitationCategory.Positive_Evaluation: "给出了明确的正面技术评价",
}


def _deterministic_section(
    work, breakdown: WorkCoverageBreakdown, records: list[EvidenceRecord]
) -> str:
    work_records = [r for r in records if r.target_work_id == work.work_id]
    pos_records = [r for r in work_records if r.included_in_positive_impact]
    resource_records = [
        r for r in work_records
        if r.citation_category == CitationCategory.Resource_Reuse_Only
    ]

    lines: list[str] = []
    lines.append(f"### {work.work_id} {work.title}（{work.year}）")
    lines.append("")
    lines.append("#### 代表作遴选依据与核心贡献拆解")
    lines.append(f"本工作作为目标学者代表作纳入核查，遴选依据：{work.selection_rationale}")
    lines.append("其核心方法贡献包括：" + "、".join(work.core_method_anchors) + "；")
    lines.append("其配套资源包括：" + "、".join(work.resource_anchors) + "。")
    lines.append("")

    lines.append("#### 正向实质学术影响核查结论")
    if pos_records:
        for r in pos_records:
            actor = _actor_phrase(r)
            verb = _CATEGORY_VERB[r.citation_category]
            lines.append(f"- {actor}在《{r.citing_title}》中{verb} [{r.evidence_id}]。")
    else:
        lines.append("- 本次核查范围内未发现可计入正向实质影响的证据。")
    lines.append("")

    lines.append("#### 配套资源复用独立说明")
    if resource_records:
        for r in resource_records:
            lines.append(
                f"- 《{r.citing_title}》仅复用配套评测资源，未采用原方法本身，"
                f"不计入方法采用 [{r.evidence_id}]。"
            )
    else:
        lines.append("- 无仅资源复用记录。")
    lines.append("")

    lines.append("#### 过滤项、未知项与覆盖边界声明")
    lines.append(
        f"本次核查去重前双库施引记录 {breakdown.raw_citation_records} 条，"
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
        f"全文缺失用途未知 {breakdown.unknown_no_fulltext_count} 篇。"
    )
    lines.append("本次结论严格限定于实际核查材料。")
    lines.append("")
    return "\n".join(lines)


def _llm_report_section(
    llm: LLMClient,
    work,
    breakdown: WorkCoverageBreakdown,
    records: list[EvidenceRecord],
) -> str:
    evidence_cards = [
        {
            "evidence_id": r.evidence_id,
            "category": r.citation_category.value,
            "included_in_positive_impact": r.included_in_positive_impact,
            "citing_title": r.citing_title,
            "rationale": r.decision_rationale,
            "secondary_positive_evaluation": r.secondary_positive_evaluation,
            "version_read": r.version_read.version_label,
            "mentions": [
                {"section_title": m.section_title, "verbatim_quote": m.verbatim_quote}
                for m in r.mentions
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
        for r in records
        if r.target_work_id == work.work_id
    ]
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
    ) + _REPORT_AUDIT_RULES
    payload = {
        "代表作": work.title,
        "核心方法": work.core_method_anchors,
        "配套资源": work.resource_anchors,
        "覆盖统计": breakdown.model_dump(mode="json"),
        "证据卡": evidence_cards,
    }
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
) -> str:
    breakdown_by_work = {b.target_work_id: b for b in stats.per_work}
    sections: list[str] = []
    for work in selection.representative_works:
        breakdown = breakdown_by_work[work.work_id]
        section = _llm_report_section(llm, work, breakdown, records)
        if not section:
            section = _deterministic_section(work, breakdown, records)
        sections.append(section)
    return "\n\n".join(sections)


def _revise_report(
    llm: LLMClient, report_text: str, violations: list[AuditViolation]
) -> str:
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
# 4. Rendering (Markdown + single-file HTML)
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
) -> str:
    header = (
        f"# 学者正向学术影响力调研报告\n\n"
        f"- 目标学者：{config.scholar_name_zh}\n"
        f"- 英文署名：{config.scholar_name_en}\n"
        f"- 生成时间：{stats.generated_at}\n\n"
    )
    coverage_lines = ["## 覆盖漏斗统计\n", "| 代表作 | 去重前 | 去重后 | 精查 | 未抽样 | 正向 | 方法采用 | 方法扩展 | 正面评价 | 资源复用 | 背景过滤 | 负向过滤 | 未知 |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for b in stats.per_work:
        coverage_lines.append(
            f"| {b.target_work_id} | {b.raw_citation_records} | {b.deduplicated_total} | "
            f"{b.selected_for_fulltext} | {b.skipped_by_budget} | {b.positive_impact_count} | "
            f"{b.method_adoption_count} | {b.method_extension_count} | {b.positive_eval_only_count} | "
            f"{b.resource_reuse_only_count} | {b.background_filtered_count} | "
            f"{b.negative_filtered_count} | {b.unknown_no_fulltext_count} |"
        )
    if len(stats.per_work) > 1:
        totals = _coverage_total(stats)
        coverage_lines.append("| " + " | ".join(str(value) for value in totals.values()) + " |")
    coverage_md = "\n".join(coverage_lines) + "\n\n"

    overlap = detect_coauthor_overlap(config, pool)
    candidate_ids = {candidate.citing_work_id for candidate in pool.candidates if candidate.authors} if pool else set()
    positive_ids = {record.citing_work_id for record in evidence_records if record.included_in_positive_impact}
    independent = len([item for item in positive_ids if item in candidate_ids and item not in overlap])
    related = len([item for item in positive_ids if item in overlap])
    unknown = len(positive_ids - candidate_ids)
    independence = (
        f"- 独立性口径说明：计入正向实质影响 {len(positive_ids)} 篇，独立第三方团队 {independent} 篇，"
        f"含目标学者或核心合作者 {related} 篇，作者信息不足待核验 {unknown} 篇。"
    )
    coverage_md += independence + "\n\n"
    evidence_lines = ["## 证据表\n", "| 证据编号 | 施引论文 | 年份 | 核查状态 | 引用性质 | 计入正向 | 来源独立性 | 高声望学者 |", "|---|---|---|---|---|---|---|---|"]
    for r in evidence_records:
        notable = "; ".join(f"{a.name}，{a.honor_title}" for a in r.notable_authors) or "—"
        evidence_lines.append(
            f"| [{r.evidence_id}] | {r.citing_title} | {r.citing_year} | "
            f"{r.verification_status.value} | {r.citation_category.value} | "
            f"{'是' if r.included_in_positive_impact else '否'} | "
            f"{'含目标学者或合作团队' if overlap.get(r.citing_work_id) else ('独立第三方' if r.citing_work_id in candidate_ids else '待核验')} | {notable} |"
        )
    evidence_md = "\n".join(evidence_lines) + "\n"

    optional = ecosystem_markdown(ecosystem, human_audit, ablation)
    return header + report_body + "\n\n" + coverage_md + evidence_md + ("\n\n" + optional if optional else "")


_HTML_TEMPLATE = Template(
    """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CiteProbe 调研报告 — {{ scholar_zh }}</title>
<style>
:root { --ink: #1a1a2e; --muted: #666; --line: #e5e7eb; --accent: #2563eb; --bg: #fafafa; --card: #ffffff; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; color: var(--ink); background: var(--bg); line-height: 1.65; }
.wrap { max-width: 960px; margin: 0 auto; padding: 32px 20px 80px; }
h1 { font-size: 26px; margin: 0 0 6px; }
h2 { font-size: 20px; margin: 32px 0 12px; border-bottom: 2px solid var(--line); padding-bottom: 6px; }
h3 { font-size: 17px; margin: 24px 0 8px; }
h4 { font-size: 15px; margin: 18px 0 6px; color: #333; }
.meta { color: var(--muted); font-size: 13px; margin-bottom: 20px; }
table { width: 100%; border-collapse: collapse; background: var(--card); font-size: 13px; }
th, td { border: 1px solid var(--line); padding: 7px 9px; text-align: left; vertical-align: top; }
th { background: #f1f5f9; font-weight: 600; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 18px 20px; margin: 14px 0; }
.tag { color: var(--accent); font-weight: 600; white-space: nowrap; }
blockquote { margin: 0; padding: 8px 14px; background: #f8fafc; border-left: 3px solid var(--accent); border-radius: 4px; font-size: 14px; }
.quote { font-family: Georgia, serif; font-style: italic; color: #333; }
details { border: 1px solid var(--line); border-radius: 8px; margin: 8px 0; background: var(--card); }
summary { cursor: pointer; padding: 10px 14px; font-weight: 600; }
.detail-body { padding: 0 14px 14px; font-size: 14px; }
.trace { margin: 6px 0; padding: 8px 12px; border-radius: 6px; background: #f8fafc; font-size: 13px; }
.trace b { color: var(--accent); }
</style>
</head>
<body>
<div class="wrap">
  <h1>学者正向学术影响力调研报告</h1>
  <div class="meta">目标学者：{{ scholar_zh }} · 英文署名：{{ scholar_en }} · 生成时间：{{ generated_at }}</div>

  <h2>覆盖漏斗统计</h2>
  <table>
    <thead><tr><th>代表作</th><th>去重前</th><th>去重后</th><th>精查</th><th>未抽样</th><th>正向</th><th>方法采用</th><th>方法扩展</th><th>正面评价</th><th>资源复用</th><th>背景过滤</th><th>负向过滤</th><th>未知</th></tr></thead>
    <tbody>
    {% for b in breakdowns %}
      <tr><td>{{ b.target_work_id }}</td><td>{{ b.raw_citation_records }}</td><td>{{ b.deduplicated_total }}</td><td>{{ b.selected_for_fulltext }}</td><td>{{ b.skipped_by_budget }}</td><td>{{ b.positive_impact_count }}</td><td>{{ b.method_adoption_count }}</td><td>{{ b.method_extension_count }}</td><td>{{ b.positive_eval_only_count }}</td><td>{{ b.resource_reuse_only_count }}</td><td>{{ b.background_filtered_count }}</td><td>{{ b.negative_filtered_count }}</td><td>{{ b.unknown_no_fulltext_count }}</td></tr>
    {% endfor %}
    </tbody>
  </table>

  <h2>调研正文</h2>
  {{ body_html }}

  <h2>证据溯源表</h2>
  {% for r in records %}
  <details>
    <summary><span class="tag">[{{ r.evidence_id }}]</span> {{ r.citing_title }}（{{ r.citing_year }}）— {{ r.category_label }}</summary>
    <div class="detail-body">
      <p><b>核查状态：</b>{{ r.verification_status }} · <b>计入正向：</b>{{ '是' if r.included_in_positive_impact else '否' }} · <b>所读版本：</b>{{ r.version_label }}</p>
      {% if r.version_url %}<p><b>版本链接：</b><a href="{{ r.version_url }}">{{ r.version_url }}</a></p>{% endif %}
      {% if r.notable_authors %}
      <p><b>高声望学者：</b>
        {% for a in r.notable_authors %}{{ a.name }}（{{ a.author_role }} · {{ a.honor_title }}）<a href="{{ a.url }}">核验</a>{% if not loop.last %}；{% endif %}{% endfor %}
      </p>
      {% endif %}
      {% for m in r.mentions %}
      <blockquote><span class="quote">“{{ m.verbatim_quote }}”</span><br><small>— {{ m.location_label }}{% if m.section_title %} · {{ m.section_title }}{% endif %}</small></blockquote>
      {% endfor %}
      <p><b>判定理由：</b>{{ r.decision_rationale }}</p>
    </div>
  </details>
  {% endfor %}

  <h2>动态决策轨迹</h2>
  {% for t in traces %}
  <div class="trace"><b>{{ t.trigger_code }}</b>（{{ t.citing_work_id or '全局' }}）
    <div><b>触发缺口：</b>{{ t.observed_gap }}</div>
    <div><b>执行动作：</b>{{ t.action_taken }}</div>
    <div><b>动作结果：</b>{{ t.action_result }}</div>
    <div><b>反事实影响：</b>{{ t.conclusion_delta }}</div>
  </div>
  {% endfor %}
</div>
</body>
</html>
""",
    autoescape=True,
)


def _md_to_html(md: str) -> str:
    out: list[str] = []
    in_list = False
    for line in md.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h2>{html.escape(stripped[3:])}</h2>")
        elif stripped.startswith("#### "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h4>{html.escape(stripped[5:])}</h4>")
        elif stripped.startswith("### "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h3>{html.escape(stripped[4:])}</h3>")
        elif stripped.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{html.escape(stripped[2:])}</li>")
        elif stripped == "":
            if in_list:
                out.append("</ul>")
                in_list = False
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            escaped = html.escape(stripped)
            escaped = re.sub(r"\[(W\d+-E\d+)\]", r'<button type="button" class="ev-chip tag" data-eid="\1">[\1]</button>', escaped)
            out.append(f"<p>{escaped}</p>")
    if in_list:
        out.append("</ul>")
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
        config, _md_to_html(report_body), stats, evidence_records, all_traces,
        selection, pool, corpus_store, ecosystem, human_audit, ablation, audit_report,
    )
    # Legacy renderer retained below for callers introspecting the old static layout.
    records_view = [
        {
            "evidence_id": r.evidence_id,
            "citing_title": r.citing_title,
            "citing_year": r.citing_year,
            "category_label": r.citation_category.value,
            "verification_status": r.verification_status.value,
            "included_in_positive_impact": r.included_in_positive_impact,
            "version_label": r.version_read.version_label,
            "version_url": r.version_read.read_url,
            "decision_rationale": r.decision_rationale,
            "notable_authors": [
                {
                    "name": a.name,
                    "author_role": a.author_role.value,
                    "honor_title": a.honor_title,
                    "url": a.verification_url,
                }
                for a in r.notable_authors
            ],
            "mentions": [
                {
                    "verbatim_quote": m.verbatim_quote,
                    "location_label": m.location_label,
                    "section_title": m.section_title,
                }
                for m in r.mentions
            ],
        }
        for r in evidence_records
    ]
    traces_view = [
        {
            "trigger_code": t.trigger_code.value,
            "citing_work_id": t.citing_work_id,
            "observed_gap": t.observed_gap,
            "action_taken": t.action_taken,
            "action_result": t.action_result,
            "conclusion_delta": t.conclusion_delta,
        }
        for t in all_traces
    ]
    return _HTML_TEMPLATE.render(
        scholar_zh=config.scholar_name_zh,
        scholar_en=config.scholar_name_en,
        generated_at=stats.generated_at,
        breakdowns=[b.model_dump(mode="json") for b in stats.per_work]
        + ([_coverage_total(stats)] if len(stats.per_work) > 1 else []),
        body_html=Markup(_md_to_html(report_body)),
        records=records_view,
        traces=traces_view,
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
    report_body = _generate_report_body(llm, selection, evidence_records, stats)

    violations = auditor.audit(report_body, evidence_records, ecosystem, human_audit, ablation)
    revision_rounds = 0
    while violations and revision_rounds < 2:
        revised = _revise_report(llm, report_body, violations)
        if not revised:
            break
        report_body = revised
        revision_rounds += 1
        violations = auditor.audit(report_body, evidence_records, ecosystem, human_audit, ablation)

    if any(v.severity == "error" for v in violations):
        headings = list(re.finditer(r"^###\s+(W\d+)\b[^\n]*", report_body, re.MULTILINE))
        generated = {
            heading.group(1): report_body[heading.start():end].strip()
            for heading, end in zip(headings, [h.start() for h in headings[1:]] + [len(report_body)])
        }
        breakdowns = {item.target_work_id: item for item in stats.per_work}
        sections = []
        for work in selection.representative_works:
            work_records = [r for r in evidence_records if r.target_work_id == work.work_id]
            section = generated.get(work.work_id, "")
            if not section or any(v.severity == "error" for v in auditor.audit(section, work_records)):
                section = _deterministic_section(work, breakdowns[work.work_id], work_records)
            sections.append(section)
        report_body = "\n\n".join(sections)
        violations = auditor.audit(report_body, evidence_records, ecosystem, human_audit, ablation)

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

    md_text = _render_markdown(config, report_body, stats, evidence_records, pool, ecosystem, human_audit, ablation)
    html_text = _render_html(
        config, report_body, stats, evidence_records, all_traces, selection, pool,
        corpus_store, ecosystem, human_audit, ablation, audit_report,
    )

    md_path = out_dir / "survey_report.md"
    html_path = out_dir / "survey_report.html"
    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")

    return stats, audit_report, {
        "survey_report_md": md_path,
        "survey_report_html": html_path,
    }
