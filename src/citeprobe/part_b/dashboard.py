"""Self-contained, read-only evidence dashboard for stage three."""

from __future__ import annotations

import html
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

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

VERIFICATION_LABELS = {
    "Verified_FullText": "全文已核实",
    "Unverified_No_FullText": "未完成全文核实",
}

ROLE_LABELS = {
    "first": "第一作者",
    "last": "末位作者",
    "corresponding": "通讯作者",
    "sole": "独立作者",
    "coauthor": "共同作者",
}

PRESTIGE_SOURCE_LABELS = {
    "static_fellow_snapshot": "静态会士快照",
    "official_homepage": "受控官方主页",
    "openalex_metric_only": "高引学者指标",
}

TIER_LABELS = {
    "L1_arxiv_html": "L1 公开 HTML 全文",
    "L2_acl_pdf": "L2 公开正式版 PDF",
    "L3_preprint_fallback": "L3 预印本回退全文",
    "L4_none": "L4 未获取公开全文",
}

PARSER_LABELS = {
    "arxiv_html": "HTML 结构化解析",
    "grobid": "GROBID 学术版面解析",
    "pymupdf": "PyMuPDF 文本解析",
    "none": "未执行全文解析",
}

VERSION_SOURCE_LABELS = {
    "acl_anthology": "ACL Anthology",
    "arxiv": "arXiv 预印本",
    "openalex": "OpenAlex 索引",
    "openalex_preprint": "OpenAlex 预印本",
    "openalex_preprint_pdf": "OpenAlex 公开 PDF",
    "s2": "Semantic Scholar",
    "s2_pdf": "Semantic Scholar 公开 PDF",
    "doi": "DOI 官方记录",
}

PLATFORM_LABELS = {
    "github": "GitHub 开源仓库",
    "huggingface_dataset": "HuggingFace 数据集",
    "huggingface_model": "HuggingFace 模型",
}

FETCH_STATUS_LABELS = {
    "ok": "已获取",
    "unavailable": "未获取",
}

TRIGGER_LABELS = {
    "T1_Disambiguation": "T1 · 同名学者消歧",
    "T2_Context_Expansion": "T2 · 跨段上下文扩读",
    "T3_Preprint_Fallback": "T3 · 预印本全文回退",
    "T4_Prestige_Verification": "T4 · 高声望学者身份核验",
    "T5_Resource_Downgrade": "T5 · 仅资源复用边界降级",
    "T6_Stop_Unknown_Or_Budget": "T6 · 证据不足合规停判",
}

ERROR_CAUSE_LABELS = {
    "None_Match": "与人工金标准完全一致",
    "Survey_Exposition_Overreach": "综述复述与方法采纳边界",
    "Baseline_Comparison_Overreach": "实验对比基线与采纳边界",
    "Self_Or_Coauthor_Boundary": "自引或核心合作者延续边界",
    "Resource_Vs_Method_Boundary": "配套资源复用与方法采纳边界",
    "Paywall_Or_Parser_Limitation": "全文获取或解析通道受限",
    "Implicit_Contrast_Or_Context_Gap": "隐式对比或跨段上下文缺口",
}

_HYPHEN_RE = re.compile(r"[-‐‑‒–—―]+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CN_PAREN_INLINE_RE = re.compile(
    r"([\u4e00-\u9fff])\s*[（(]\s*([A-Za-z][A-Za-z0-9_,=:\s./+-]*)\s*[)）]"
)


def _name_keys(name: str) -> set[str]:
    """Generate strict cross-module aligned name keys.

    Rules:
    1. Strip diacritics, split on whitespace/dots, strip trailing numeric DBLP disambiguation suffix,
       and close intra-token hyphens (`Zhuo-Sheng Zhang` -> `spaced:zhuosheng zhang`,
       while `Rui-Lin Wang` -> `spaced:ruilin wang` != `spaced:rui wang`,
       and `Hai  Yan Zhao` -> `spaced:hai yan zhao` != `spaced:hai zhao`).
    2. Add full concatenation key `concat:<all>` so `Zhuo Sheng Zhang` == `Zhuo-Sheng Zhang` == `Zhuosheng Zhang`
       without ever equating `Hai Yan Zhao` with `Hai Zhao`.
    3. Only omit single-letter middle initials (`Christopher D. Manning` -> `spaced:christopher manning`),
       never dropping multi-letter middle tokens.
    """
    normalized = unicodedata.normalize("NFKD", (name or "").casefold())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    raw_parts = normalized.replace(".", " ").split()
    while len(raw_parts) >= 2 and raw_parts[-1].isdecimal():
        raw_parts = raw_parts[:-1]
    tokens = [_NON_ALNUM_RE.sub("", _HYPHEN_RE.sub("", part)) for part in raw_parts]
    tokens = [tok for tok in tokens if tok]
    if not tokens:
        return set()
    keys = {
        "spaced:" + " ".join(tokens),
        "concat:" + "".join(tokens),
    }
    if len(tokens) > 2:
        kept = [tokens[0], *[t for t in tokens[1:-1] if len(t) > 1], tokens[-1]]
        if len(kept) < len(tokens):
            keys.add("spaced:" + " ".join(kept))
    return keys


def detect_coauthor_overlap(config, pool) -> dict[str, list[str]]:
    """Detect citing candidates co-authored with the target scholar or core co-authors."""
    if pool is None:
        return {}
    target_keys: set[str] = set()
    for name in [config.scholar_name_en, *config.core_coauthors]:
        target_keys.update(_name_keys(name))
    overlaps: dict[str, list[str]] = {}
    for candidate in pool.candidates:
        matched = [
            author.name
            for author in candidate.authors
            if target_keys.intersection(_name_keys(author.name))
        ]
        if matched:
            overlaps[candidate.citing_work_id] = matched
    return overlaps


def independence_statement(records, overlap, pool) -> str:
    positive = [record for record in records if record.included_in_positive_impact]
    if pool is None:
        return (
            f"独立性口径说明：计入正向实质影响 {len(positive)} 篇，"
            "当前未提供候选作者清单，来源独立性待核验。"
        )
    known = {candidate.citing_work_id for candidate in pool.candidates if candidate.authors}
    related = sum(bool(overlap.get(record.citing_work_id)) for record in positive)
    unknown = sum(record.citing_work_id not in known for record in positive)
    independent = len(positive) - related - unknown
    return (
        f"独立性口径说明：计入正向实质影响的 {len(positive)} 篇施引中，"
        f"独立第三方团队 {independent} 篇，含目标学者或核心合作者合著的延续性工作 {related} 篇，"
        f"作者信息不足待核验 {unknown} 篇。"
    )


def safe_url(url) -> str:
    if not url or not isinstance(url, str):
        return ""
    try:
        parsed = urlsplit(url.strip())
        return url.strip() if parsed.scheme in ("https", "http") and parsed.hostname else ""
    except ValueError:
        return ""


def sanitize_external_text(text: str, max_len: int = 240) -> str:
    """Collapse raw whitespace/newlines and neutralize CN(EN) parenthetical glosses in external metadata."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    cleaned = _CN_PAREN_INLINE_RE.sub(r"\1 \2", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip() + "…"
    return cleaned


def clean_trace_text(text: str) -> str:
    """Localize internal debug markers and remove CN(EN) parenthetical notations in trace copy."""
    if not text:
        return ""
    out = text
    out = re.sub(r"[（(]\s*team_phrasing_required\s*[)）]", "，启用团队归因措辞", out)
    out = re.sub(r"[（(]\s*R[1-6]\s*[)）]", "", out)
    out = re.sub(r"检索章节\s*[（(]\s*Abstract\s*[)）]", "检索摘要章节", out, flags=re.IGNORECASE)
    out = re.sub(r"\b按作者顺位\s+first\b", "按作者顺位 第一作者", out)
    out = re.sub(r"\b按作者顺位\s+last\b", "按作者顺位 末位作者", out)
    out = re.sub(r"\b按作者顺位\s+corresponding\b", "按作者顺位 通讯作者", out)
    out = re.sub(r"\b按作者顺位\s+coauthor\b", "按作者顺位 共同作者", out)
    out = re.sub(r"\b按作者顺位\s+sole\b", "按作者顺位 独立作者", out)
    out = _CN_PAREN_INLINE_RE.sub(r"\1：\2", out)
    return out


def _word_to_ligature_pattern(word: str) -> str:
    escaped = re.escape(word)
    for ascii_seq, lig in (
        ("ffi", "\ufb03"),
        ("ffl", "\ufb04"),
        ("ff", "\ufb00"),
        ("fi", "\ufb01"),
        ("fl", "\ufb02"),
    ):
        escaped = escaped.replace(ascii_seq, f"(?:{ascii_seq}|{lig})")
    return escaped


def _quote_pattern(quote: str) -> str:
    normalized = unicodedata.normalize("NFKC", quote or "")
    words = normalized.split()
    if not words:
        return ""
    return r"(?:\s+|[-‐‑]\s*\n\s*)".join(_word_to_ligature_pattern(w) for w in words)


def _highlight_spans(text: str, quotes: list[str]) -> tuple[Markup, set[int]]:
    """Highlight one or more quotes inside text, returning escaped Markup and matched quote indices."""
    if not text:
        return Markup(""), set()
    spans: list[tuple[int, int]] = []
    matched_indices: set[int] = set()
    for idx, quote in enumerate(quotes):
        pat = _quote_pattern(quote)
        if not pat:
            continue
        found = list(re.finditer(pat, text, flags=re.IGNORECASE))
        if found:
            matched_indices.add(idx)
            for m in found:
                if m.start() < m.end():
                    spans.append((m.start(), m.end()))
    if not spans:
        return Markup(html.escape(text)), set()
    spans.sort(key=lambda item: (item[0], -item[1]))
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if not merged or start >= merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    chunks: list[str] = []
    cursor = 0
    for start, end in merged:
        if start > cursor:
            chunks.append(html.escape(text[cursor:start]))
        chunks.append("<mark>" + html.escape(text[start:end]) + "</mark>")
        cursor = end
    if cursor < len(text):
        chunks.append(html.escape(text[cursor:]))
    return Markup("".join(chunks)), matched_indices


def highlighted(text: str, quote: str) -> Markup:
    markup, _ = _highlight_spans(text, [quote] if quote else [])
    return markup


def _format_version_item(version_dict: dict) -> dict:
    raw_source = str(version_dict.get("source") or "")
    source_label = VERSION_SOURCE_LABELS.get(raw_source, raw_source or "文献记录")
    venue = str(version_dict.get("venue") or "").strip()
    year = version_dict.get("year")
    arxiv_id = str(version_dict.get("arxiv_id") or "").strip()
    doi = str(version_dict.get("doi") or "").strip()
    details = [
        part
        for part in (
            venue,
            str(year) if year else "",
            f"arXiv:{arxiv_id}" if arxiv_id else "",
            f"DOI:{doi}" if doi else "",
        )
        if part
    ]
    cleaned = dict(version_dict)
    for key, value in list(cleaned.items()):
        if key.endswith("url"):
            cleaned[key] = safe_url(value)
    cleaned["source_label"] = source_label
    cleaned["detail_label"] = " · ".join(details)
    return cleaned


def _build_record_contexts(record, corpus_store) -> list[dict]:
    """Build deduplicated contiguous paragraph windows with multi-quote highlighting and fallback."""
    if not record.mentions:
        return []
    para_map: dict[int, object] = {}
    target_paras: set[int] = set()
    expanded_paras: set[int] = set()
    quotes_by_para: dict[int, list[tuple[int, str]]] = {}

    for m_idx, mention in enumerate(record.mentions):
        if mention.para_idx is not None:
            target_paras.add(mention.para_idx)
            if mention.was_expanded:
                expanded_paras.add(mention.para_idx)
            quotes_by_para.setdefault(mention.para_idx, []).append((m_idx, mention.verbatim_quote))
        if corpus_store is not None and mention.para_idx is not None:
            try:
                neighbors = corpus_store.expand_context(record.citing_work_id, mention.para_idx, window=1)
            except KeyError:
                neighbors = []
            for para in neighbors:
                para_map[para.para_idx] = para

    matched_mention_ids: set[int] = set()
    windows: list[list[dict]] = []

    for para_idx in sorted(para_map):
        para = para_map[para_idx]
        candidate_mentions = quotes_by_para.get(para_idx, [])
        quote_texts = [q for _, q in candidate_mentions]
        markup, hit_local = _highlight_spans(para.text, quote_texts)
        for local_idx in hit_local:
            matched_mention_ids.add(candidate_mentions[local_idx][0])
        # Fallback: also test any hitherto unmatched mention against this paragraph
        if not hit_local and para_idx in target_paras:
            all_quotes = [m.verbatim_quote for m in record.mentions]
            markup_all, hit_all = _highlight_spans(para.text, all_quotes)
            if hit_all:
                markup = markup_all
                matched_mention_ids.update(hit_all)

        entry = {
            **para.model_dump(mode="json"),
            "is_target": para_idx in target_paras,
            "is_expanded_anchor": para_idx in expanded_paras,
            "highlight_html": str(markup),
        }
        if windows and windows[-1][-1]["para_idx"] + 1 == para_idx:
            windows[-1].append(entry)
        else:
            windows.append([entry])

    contexts: list[dict] = []
    for win in windows:
        win_indices = {p["para_idx"] for p in win}
        win_mentions = [
            m.model_dump(mode="json")
            for m in record.mentions
            if m.para_idx in win_indices
        ]
        first_m = win_mentions[0] if win_mentions else record.mentions[0].model_dump(mode="json")
        fallback_quotes = [
            {
                "location_label": m.location_label,
                "section_title": m.section_title,
                "was_expanded": m.was_expanded,
                "quote_html": "<mark>" + html.escape(m.verbatim_quote) + "</mark>",
            }
            for idx, m in enumerate(record.mentions)
            if m.para_idx in win_indices and idx not in matched_mention_ids
        ]
        contexts.append({
            "mention": first_m,
            "mentions_in_window": win_mentions,
            "paragraphs": win,
            "fallback_quotes": fallback_quotes,
        })

    # Any mention whose para_idx had no expanded paragraphs at all gets its own direct quote card
    covered_para_indices = set(para_map.keys())
    for idx, m in enumerate(record.mentions):
        if idx not in matched_mention_ids and (m.para_idx is None or m.para_idx not in covered_para_indices):
            contexts.append({
                "mention": m.model_dump(mode="json"),
                "mentions_in_window": [m.model_dump(mode="json")],
                "paragraphs": [],
                "fallback_quotes": [
                    {
                        "location_label": m.location_label,
                        "section_title": m.section_title,
                        "was_expanded": m.was_expanded,
                        "quote_html": "<mark>" + html.escape(m.verbatim_quote) + "</mark>",
                    }
                ],
            })
    return contexts


def ecosystem_markdown(ecosystem=None, human_audit=None, ablation=None) -> str:
    """Render properly closed GFM tables and Chinese-clean notes for optional stage-three sections."""
    blocks: list[str] = []

    def cell(value) -> str:
        text = str(value if value is not None and value != "" else "—")
        return re.sub(r"\s+", " ", text).replace("|", "｜").strip()

    if ecosystem and ecosystem.artifacts:
        blocks.append("## 延伸维度：开源项目与数据集生态概况")
        blocks.append(sanitize_external_text(ecosystem.isolation_statement, max_len=300))
        blocks.append(f"采集时间：{ecosystem.generated_at}")

        eco_table = [
            "| 项目 | 平台 | 关联代表作 | 星标 | 派生仓库 | 近三十日下载 | 点赞 | 下游模型 | 状态 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        detail_items: list[str] = []
        for artifact in ecosystem.artifacts:
            platform_zh = PLATFORM_LABELS.get(artifact.platform, artifact.platform)
            status_zh = FETCH_STATUS_LABELS.get(artifact.fetch_status, artifact.fetch_status)
            linked_zh = artifact.linked_work_id or "独立延伸成果"
            eco_table.append(
                "| "
                + " | ".join(
                    cell(v)
                    for v in (
                        f"{artifact.artifact_id} {artifact.name}",
                        platform_zh,
                        linked_zh,
                        artifact.stars,
                        artifact.forks,
                        artifact.downloads_30d,
                        artifact.likes,
                        artifact.downstream_model_count,
                        status_zh,
                    )
                )
                + " |"
            )
            role_note = sanitize_external_text(artifact.scholar_role_note, max_len=160)
            license_text = sanitize_external_text(artifact.license_name, max_len=60) or "未提供"
            updated_text = (artifact.last_updated or "")[:10] or "未提供"
            summary_parts = [
                part
                for part in (
                    sanitize_external_text(artifact.description, max_len=160),
                    sanitize_external_text(artifact.note, max_len=160),
                )
                if part
            ]
            line = (
                f"- **{artifact.artifact_id} {artifact.name}**（平台：{platform_zh}，关联：{linked_zh}，"
                f"许可证：{license_text}，更新：{updated_text}）：来源 {artifact.url}"
            )
            if role_note:
                line += f"；角色说明：{role_note}"
            if summary_parts:
                line += "；说明：" + "；".join(summary_parts)
            if artifact.downstream_examples:
                line += "；下游衍生示例：" + "、".join(artifact.downstream_examples[:5])
            detail_items.append(line)

        blocks.append("\n".join(eco_table))
        if detail_items:
            blocks.append("\n".join(detail_items))
        blocks.append("论文方法采纳依据正文证据判定，开源工具与数据集社区复用依据平台公开统计独立描述。")

    if human_audit:
        blocks.append("## 人工复核")
        blocks.append(
            f"人工抽样核查 {human_audit.sampled_count} 条，分类完全一致 {human_audit.exact_category_matches} 条，"
            f"一致率 {human_audit.exact_accuracy:.1%}，其中含自引或核心合作者样本 {human_audit.self_or_coauthor_count} 条。"
        )
        if human_audit.error_breakdown:
            breakdown_lines = [
                f"- {ERROR_CAUSE_LABELS.get(key, sanitize_external_text(key))}：{count} 条"
                for key, count in human_audit.error_breakdown.items()
            ]
            blocks.append("\n".join(breakdown_lines))

    if ablation:
        blocks.append("## 定量对照实验")
        ablation_table = [
            "| 系统方案 | 评估样本数 | 七类准确率 | 七类宏平均调和分 | 正向查准率 | 正向调和分 | 资源切分调和分 | 原文可回查率 | 克制合规率 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for system in ablation.systems:
            ablation_table.append(
                "| "
                + " | ".join(
                    cell(v)
                    for v in (
                        sanitize_external_text(system.system_label_zh, max_len=60),
                        system.evaluated_count,
                        f"{system.accuracy_7class:.1%}",
                        f"{system.macro_f1_7class:.1%}",
                        f"{system.positive_precision:.1%}",
                        f"{system.positive_f1:.1%}",
                        f"{system.resource_separation_f1:.1%}",
                        f"{system.verbatim_quote_grounding_rate:.1%}",
                        f"{system.restraint_compliance_rate:.1%}",
                    )
                )
                + " |"
            )
        blocks.append("\n".join(ablation_table))
        findings = [
            "- " + sanitize_external_text(finding, max_len=260)
            for finding in ablation.key_findings
            if finding and finding.strip()
        ]
        if findings:
            blocks.append("\n".join(findings))

    return "\n\n".join(blocks)


def _clean_trace_dict(trace) -> dict:
    dumped = trace.model_dump(mode="json")
    code = dumped.get("trigger_code", "")
    dumped["trigger_label"] = TRIGGER_LABELS.get(code, code)
    for field in ("observed_gap", "action_taken", "action_result", "conclusion_delta"):
        dumped[field] = clean_trace_text(dumped.get(field, ""))
    return dumped


def render_dashboard(
    config,
    body_html,
    stats,
    records,
    traces,
    selection=None,
    pool=None,
    corpus_store=None,
    ecosystem=None,
    human_audit=None,
    ablation=None,
    audit_report=None,
) -> str:
    overlap = detect_coauthor_overlap(config, pool)
    candidates = {c.citing_work_id: c for c in pool.candidates} if pool else {}
    cleaned_all_traces = [_clean_trace_dict(t) for t in traces]

    views = []
    for record in records:
        view = record.model_dump(mode="json")
        candidate = candidates.get(record.citing_work_id)
        view["authors"] = [a.model_dump(mode="json") for a in candidate.authors] if candidate else []
        raw_versions = (
            [v.model_dump(mode="json") for v in candidate.merged_versions]
            if candidate and candidate.merged_versions
            else [v.model_dump(mode="json") for v in record.merged_versions]
        )
        view["merged_versions"] = [_format_version_item(v) for v in raw_versions]
        view["overlap"] = overlap.get(record.citing_work_id, [])
        view["independence"] = (
            "含目标学者或合作团队"
            if view["overlap"]
            else "独立第三方"
            if (candidate and candidate.authors) or pool is not None
            else "待核验"
        )
        if pool is not None and (not candidate or not candidate.authors) and not view["overlap"]:
            view["independence"] = "待核验"

        view["category_label"] = CATEGORY_LABELS[record.citation_category.value]
        view["verification_label"] = VERIFICATION_LABELS.get(
            record.verification_status.value, record.verification_status.value
        )
        tier_code = record.version_read.source_tier
        view["version_read"]["read_url"] = safe_url(record.version_read.read_url)
        view["version_read"]["tier_label"] = TIER_LABELS.get(tier_code, tier_code)
        view["version_read"]["tier_short"] = tier_code.split("_", 1)[0]
        view["version_read"]["parser_label"] = PARSER_LABELS.get(
            record.version_read.parser_engine, record.version_read.parser_engine
        )
        view["has_fulltext"] = tier_code != "L4_none"

        for author in view["notable_authors"]:
            author["verification_url"] = safe_url(author["verification_url"])
            author["role_label"] = ROLE_LABELS.get(author["author_role"], author["author_role"])
            author["source_label"] = PRESTIGE_SOURCE_LABELS.get(
                author["verification_source_type"], author["verification_source_type"]
            )
            author["display_team_name"] = (
                f"{author['name']} 所在团队"
                if author.get("team_phrasing_required", True)
                else author["name"]
            )

        record_traces = [
            cleaned_all_traces[idx]
            for idx, t in enumerate(traces)
            if t.trace_id in record.linked_trace_ids
            or (t.citing_work_id and t.citing_work_id == record.citing_work_id)
            or (
                not t.citing_work_id
                and t.target_work_id == record.target_work_id
                and t.trigger_code.value == "T1_Disambiguation"
            )
        ]
        view["traces"] = record_traces
        view["has_t2_expansion"] = any(
            t["trigger_code"] == "T2_Context_Expansion" for t in record_traces
        )
        view["has_t5_downgrade"] = any(
            t["trigger_code"] == "T5_Resource_Downgrade" for t in record_traces
        )
        view["contexts"] = _build_record_contexts(record, corpus_store)
        views.append(view)

    works_view: list[dict] = []
    pos_by_work: dict[str, int] = {}
    for b in stats.per_work:
        pos_by_work[b.target_work_id] = b.positive_impact_count

    if selection and selection.representative_works:
        for w in selection.representative_works:
            wd = w.model_dump(mode="json")
            wd["positive_count"] = pos_by_work.get(w.work_id, 0)
            works_view.append(wd)
    else:
        for b in stats.per_work:
            works_view.append({
                "work_id": b.target_work_id,
                "title": b.target_work_id,
                "year": "",
                "venue": "",
                "core_method_anchors": [],
                "resource_anchors": [],
                "positive_count": b.positive_impact_count,
            })

    ecosystem_view = None
    if ecosystem and ecosystem.artifacts:
        eco_items = []
        for item in ecosystem.artifacts:
            d = item.model_dump(mode="json")
            d["url"] = safe_url(item.url)
            d["platform_label"] = PLATFORM_LABELS.get(item.platform, item.platform)
            d["status_label"] = FETCH_STATUS_LABELS.get(item.fetch_status, item.fetch_status)
            d["last_updated_short"] = (item.last_updated or "")[:10] or "—"
            d["clean_description"] = sanitize_external_text(item.description, max_len=160)
            d["clean_note"] = sanitize_external_text(item.note, max_len=160)
            d["clean_role_note"] = sanitize_external_text(item.scholar_role_note, max_len=140)
            eco_items.append(d)
        ecosystem_view = {
            "generated_at": ecosystem.generated_at,
            "isolation_statement": sanitize_external_text(ecosystem.isolation_statement, max_len=300),
            "artifacts": eco_items,
            "ok_count": sum(1 for a in ecosystem.artifacts if a.fetch_status == "ok"),
            "total_count": len(ecosystem.artifacts),
        }

    human_audit_view = None
    if human_audit:
        human_audit_view = {
            "sampled_count": human_audit.sampled_count,
            "exact_category_matches": human_audit.exact_category_matches,
            "exact_accuracy": human_audit.exact_accuracy,
            "self_or_coauthor_count": human_audit.self_or_coauthor_count,
            "spotlight_cases": human_audit.spotlight_cases,
            "breakdown_rows": [
                {
                    "code": key,
                    "label": ERROR_CAUSE_LABELS.get(key, sanitize_external_text(key)),
                    "count": count,
                    "is_match": key == "None_Match",
                }
                for key, count in human_audit.error_breakdown.items()
            ],
        }

    state = {
        "scholar": {
            "name_zh": config.scholar_name_zh,
            "name_en": config.scholar_name_en,
            "affiliations": config.affiliation_history,
        },
        "records": views,
        "traces": cleaned_all_traces,
        "breakdowns": [b.model_dump(mode="json") for b in stats.per_work],
        "works": works_view,
        "categories": CATEGORY_LABELS,
        "verification_labels": VERIFICATION_LABELS,
        "role_labels": ROLE_LABELS,
        "prestige_source_labels": PRESTIGE_SOURCE_LABELS,
        "tier_labels": TIER_LABELS,
        "trigger_labels": TRIGGER_LABELS,
        "audit": audit_report.model_dump(mode="json") if audit_report else None,
    }
    serialized = (
        json.dumps(state, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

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
        config=config,
        selection=selection,
        works=works_view,
        stats=stats,
        records=views,
        traces=cleaned_all_traces,
        categories=CATEGORY_LABELS,
        breakdowns=display_breakdowns,
        body_html=Markup(body_html),
        state=Markup(serialized),
        style=Markup((ASSETS / "dashboard.css").read_text(encoding="utf-8")),
        script=Markup((ASSETS / "dashboard.js").read_text(encoding="utf-8")),
        independence=independence_statement(records, overlap, pool),
        ecosystem=ecosystem_view,
        human_audit=human_audit_view,
        ablation=ablation,
        audit=audit_report,
    )
