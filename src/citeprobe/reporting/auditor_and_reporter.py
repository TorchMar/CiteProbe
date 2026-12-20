"""Generate evidence-linked reports from verified citations."""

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
from citeprobe.reporting.audit import RestraintAuditor
from citeprobe.reporting.coverage import _compute_coverage_stats, _coverage_total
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
from citeprobe.verification.verification_agent import uses_frozen_prompt

logger = logging.getLogger(__name__)

# Compatibility alias for callers of the original report helper
_detect_coauthor_overlap = detect_coauthor_overlap

_CHIP_INJECT_RE = re.compile(r"(?<![A-Za-z0-9_-])\[?(W\d+-E\d+)\]?(?![A-Za-z0-9_-])")
_ORDERED_ITEM_RE = re.compile(r"^\d+[.、]\s+(.*)$")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)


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
