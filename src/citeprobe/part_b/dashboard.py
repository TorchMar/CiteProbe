"""Self-contained, read-only evidence dashboard for stage three."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from citeprobe.part_b.prestige_verifier import _name_key

ASSETS = Path(__file__).parent
CATEGORY_LABELS = {
    "Method_Adoption": "方法采用",
    "Method_Extension": "方法扩展",
    "Positive_Evaluation": "正面评价",
    "Resource_Reuse_Only": "仅资源复用",
    "Background_Mention": "背景提及",
    "Negative_Or_Limitation": "负面或局限",
    "Unknown_No_FullText": "全文缺失",
}


def detect_coauthor_overlap(config, pool):
    if pool is None:
        return {}
    names = set()
    for name in [config.scholar_name_en, *config.core_coauthors]:
        names.update(_name_keys(name))
    return {
        candidate.citing_work_id: [
            author.name for author in candidate.authors if names.intersection(_name_keys(author.name))
        ]
        for candidate in pool.candidates
        if any(names.intersection(_name_keys(author.name)) for author in candidate.authors)
    }


def _name_keys(name):
    """Create comparable forms with hyphens and optional middle names normalized."""
    forms = {name, name.replace("-", " ")}
    keys = set()
    for form in forms:
        keys.add(_name_key(form))
        parts = form.split()
        if len(parts) > 2:
            keys.add(_name_key(" ".join((parts[0], parts[-1]))))
    return {key for key in keys if key}


def independence_statement(records, overlap, pool):
    positive = [record for record in records if record.included_in_positive_impact]
    if pool is None:
        return "独立性口径说明：未提供完整作者列表，来源独立性待核验。"
    known = {candidate.citing_work_id for candidate in pool.candidates if candidate.authors}
    related = sum(bool(overlap.get(record.citing_work_id)) for record in positive)
    unknown = sum(record.citing_work_id not in known for record in positive)
    return (
        f"独立性口径说明：计入正向实质影响 {len(positive)} 篇，其中独立第三方团队 "
        f"{len(positive) - related - unknown} 篇，含目标学者或核心合作者 {related} 篇，"
        f"作者信息不足待核验 {unknown} 篇。"
    )


def safe_url(url):
    try:
        parsed = urlsplit(url)
        return url if parsed.scheme in ("https", "http") and parsed.hostname else ""
    except ValueError:
        return ""


def highlighted(text, quote):
    pattern = r"\s+".join(map(re.escape, quote.split()))
    match = re.search(pattern, text, re.IGNORECASE) if pattern else None
    if match is None:
        return Markup(html.escape(text))
    return Markup(
        html.escape(text[:match.start()]) + "<mark>" + html.escape(match.group())
        + "</mark>" + html.escape(text[match.end():])
    )


def ecosystem_markdown(ecosystem=None, human_audit=None, ablation=None):
    lines = []
    def cell(value):
        return str(value if value is not None else "—").replace("|", "｜").replace("\n", " ")
    if ecosystem and ecosystem.artifacts:
        lines += [
            "## 延伸维度：开源项目与数据集生态概况", ecosystem.isolation_statement,
            f"采集时间 {ecosystem.generated_at}",
            "| 项目 | 平台 | 星标 | 派生仓库 | 近三十日下载 | 喜欢 | 下游模型 | 状态 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for artifact in ecosystem.artifacts:
            lines.append("| " + " | ".join(cell(value) for value in [
                artifact.artifact_id + " " + artifact.name, artifact.platform, artifact.stars,
                artifact.forks, artifact.downloads_30d, artifact.likes,
                artifact.downstream_model_count, artifact.fetch_status,
            ]) + " |")
            lines += [
                f"- {artifact.name} 来源 {artifact.url}",
                f"- 论文关联 {artifact.linked_work_id or '未关联代表作'}，{artifact.scholar_role_note}",
                f"- 许可证 {artifact.license_name or '未提供'}，更新时间 {artifact.last_updated or '未提供'}",
                f"- {artifact.description} {artifact.note}",
            ]
            if artifact.downstream_examples:
                lines.append("- 下游示例 " + "、".join(artifact.downstream_examples))
        lines.append("论文方法采纳依据正文证据判定，开源工具与数据集社区复用依据平台统计独立描述。")
    if human_audit:
        lines += [
            "## 人工复核",
            f"抽样 {human_audit.sampled_count} 条，分类一致 {human_audit.exact_category_matches} 条，"
            f"准确率 {human_audit.exact_accuracy:.1%}。",
        ]
        lines += [f"- {key} {count} 条" for key, count in human_audit.error_breakdown.items()]
    if ablation:
        lines += [
            "## 定量对照实验",
            "| 系统 | 样本数 | 七类准确率 | 宏平均 F1 | 正向精确率 | 资源切分 F1 | 原文可回查率 | 克制合规率 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for system in ablation.systems:
            lines.append("| " + " | ".join(cell(value) for value in [
                system.system_label_zh, system.evaluated_count, f"{system.accuracy_7class:.1%}",
                f"{system.macro_f1_7class:.1%}", f"{system.positive_precision:.1%}",
                f"{system.resource_separation_f1:.1%}", f"{system.verbatim_quote_grounding_rate:.1%}",
                f"{system.restraint_compliance_rate:.1%}",
            ]) + " |")
        lines.extend("- " + finding for finding in ablation.key_findings)
    return "\n\n".join(lines)


def render_dashboard(config, body_html, stats, records, traces, selection=None, pool=None,
                     corpus_store=None, ecosystem=None, human_audit=None, ablation=None,
                     audit_report=None):
    overlap = detect_coauthor_overlap(config, pool)
    candidates = {c.citing_work_id: c for c in pool.candidates} if pool else {}
    views = []
    for record in records:
        view = record.model_dump(mode="json")
        candidate = candidates.get(record.citing_work_id)
        view["authors"] = [a.model_dump(mode="json") for a in candidate.authors] if candidate else []
        view["merged_versions"] = [v.model_dump(mode="json") for v in candidate.merged_versions] if candidate else []
        view["overlap"] = overlap.get(record.citing_work_id, [])
        view["independence"] = (
            "含目标学者或合作团队" if view["overlap"]
            else "独立第三方" if candidate and candidate.authors else "待核验"
        )
        view["category_label"] = CATEGORY_LABELS[record.citation_category.value]
        view["version_read"]["read_url"] = safe_url(record.version_read.read_url)
        for author in view["notable_authors"]:
            author["verification_url"] = safe_url(author["verification_url"])
        for version in view["merged_versions"]:
            for key, value in version.items():
                if key.endswith("url"):
                    version[key] = safe_url(value)
        view["contexts"] = []
        for mention in record.mentions:
            neighbors = []
            if corpus_store:
                try:
                    neighbors = corpus_store.expand_context(record.citing_work_id, mention.para_idx, window=1)
                except KeyError:
                    pass
            view["contexts"].append({
                "mention": mention.model_dump(mode="json"),
                "paragraphs": [
                    {**p.model_dump(mode="json"),
                     "highlight_html": str(highlighted(p.text, mention.verbatim_quote))
                     if p.para_idx == mention.para_idx else html.escape(p.text)}
                    for p in neighbors
                ],
            })
        view["traces"] = [
            t.model_dump(mode="json") for t in traces
            if t.trace_id in record.linked_trace_ids or t.citing_work_id == record.citing_work_id
            or (t.target_work_id == record.target_work_id and t.trigger_code.value == "T1_Disambiguation")
        ]
        views.append(view)
    state = {
        "records": views, "traces": [t.model_dump(mode="json") for t in traces],
        "breakdowns": [b.model_dump(mode="json") for b in stats.per_work],
        "works": [w.model_dump(mode="json") for w in selection.representative_works] if selection else [],
        "categories": CATEGORY_LABELS,
        "audit": audit_report.model_dump(mode="json") if audit_report else None,
    }
    serialized = json.dumps(state, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    display_breakdowns = [b.model_dump(mode="json") for b in stats.per_work]
    if len(display_breakdowns) > 1:
        total = {"target_work_id": "合计"}
        for key in display_breakdowns[0]:
            if key != "target_work_id":
                total[key] = sum(row[key] for row in display_breakdowns)
        display_breakdowns.append(total)
    env = Environment(loader=FileSystemLoader(ASSETS), autoescape=select_autoescape(["html"]))
    env.filters["safe_url"] = safe_url
    env.filters["highlighted"] = highlighted
    return env.get_template("dashboard.html").render(
        config=config, stats=stats, records=views, traces=traces,
        categories=CATEGORY_LABELS,
        breakdowns=display_breakdowns,
        body_html=Markup(body_html), state=Markup(serialized),
        style=Markup((ASSETS / "dashboard.css").read_text(encoding="utf-8")),
        script=Markup((ASSETS / "dashboard.js").read_text(encoding="utf-8")),
        independence=independence_statement(records, overlap, pool),
        ecosystem=ecosystem, human_audit=human_audit, ablation=ablation,
        audit=audit_report,
    )
