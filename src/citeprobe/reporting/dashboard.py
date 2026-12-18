"""Self-contained, read-only evidence dashboard for CiteProbe."""

from __future__ import annotations

import base64
import html
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from citeprobe.contracts import CitationCategory, TriggerCode

ASSETS = Path(__file__).parent

CATEGORY_LABELS = {
    "Method_Adoption": "方法采用",
    "Method_Extension": "方法扩展",
    "Positive_Evaluation": "正面评价",
    "Resource_Reuse_Only": "仅资源复用",
    "Background_Mention": "背景提及",
    "Negative_Or_Limitation": "负面或局限",
    "Unknown_No_FullText": "未完成核查",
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
    "acl_directory": "ACL 官方会士名录",
    "official_homepage": "受控官方主页",
    "wikidata_verified": "Wikidata 权威奖项核验",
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
_CN_PAREN_INLINE_RE = re.compile(r"([\u4e00-\u9fff])\s*[（(]\s*([A-Za-z][A-Za-z0-9_,=:\s./+-]*)\s*[)）]")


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
    if name and name.count(",") == 1:
        last, first = name.split(",")
        name = f"{first} {last}"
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


def coauthor_keys(config, pool) -> set[str]:
    """Use the same target and collaborator aliases for attribution and disclosure."""
    if config is None:
        return set()
    discovered = getattr(pool, "discovered_coauthors", None) or []
    names = [config.scholar_name_en, *config.core_coauthors, *discovered]
    return {key for name in names for key in _name_keys(name)}


def detect_coauthor_overlap(config, pool) -> dict[str, list[str]]:
    """Detect citing candidates co-authored with the target scholar or core co-authors."""
    if pool is None:
        return {}
    target_keys = coauthor_keys(config, pool)
    overlaps: dict[str, list[str]] = {}
    for candidate in pool.candidates:
        matched = [
            author.name for author in candidate.authors if target_keys.intersection(_name_keys(author.name))
        ]
        if matched:
            overlaps[candidate.citing_work_id] = matched
    return overlaps


def unmatched_label(pool) -> str:
    # Older exports retain their original vocabulary for archived report checks.
    return "未见已知署名重叠" if getattr(pool, "retrieval_notes", None) else "独立第三方"


def independence_statement(records, overlap, pool) -> str:
    positive = [record for record in records if record.included_in_positive_impact]
    if pool is None:
        return (
            f"独立性口径说明：计入正向实质影响 {len(positive)} 篇，当前未提供候选作者清单，来源独立性待核验。"
        )
    known = {candidate.citing_work_id for candidate in pool.candidates if candidate.authors}
    related = sum(bool(overlap.get(record.citing_work_id)) for record in positive)
    unknown = sum(record.citing_work_id not in known for record in positive)
    independent = len(positive) - related - unknown
    return (
        f"独立性口径说明：计入正向实质影响的 {len(positive)} 篇施引中，"
        f"{unmatched_label(pool)}团队 {independent} 篇，含目标学者或核心合作者合著的延续性工作 {related} 篇，"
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
        win_mentions = [m.model_dump(mode="json") for m in record.mentions if m.para_idx in win_indices]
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
        contexts.append(
            {
                "mention": first_m,
                "mentions_in_window": win_mentions,
                "paragraphs": win,
                "fallback_quotes": fallback_quotes,
            }
        )

    # Any mention whose para_idx had no expanded paragraphs at all gets its own direct quote card
    covered_para_indices = set(para_map.keys())
    for idx, m in enumerate(record.mentions):
        if idx not in matched_mention_ids and (m.para_idx is None or m.para_idx not in covered_para_indices):
            contexts.append(
                {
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
                }
            )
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


_DEFENSE_TRIGGER_PRIORITY = {
    "T2_Context_Expansion": 0,
    "T3_Preprint_Fallback": 1,
    "T5_Resource_Downgrade": 2,
    "T4_Prestige_Verification": 3,
    "T1_Disambiguation": 4,
    "T6_Stop_Unknown_Or_Budget": 5,
}


def select_defense_cases(records, traces, config, pool) -> list[dict]:
    """Prefer supported positives, then show a concrete correction or stop decision."""
    overlap = detect_coauthor_overlap(config, pool)
    candidates = {candidate.citing_work_id: candidate for candidate in pool.candidates} if pool else {}
    traces_by_work: dict[str, list] = {}
    for trace in traces:
        traces_by_work.setdefault(trace.citing_work_id, []).append(trace)

    def make_case(record, slot: str) -> dict:
        relevant = [
            trace
            for trace in traces
            if trace.citing_work_id == record.citing_work_id
            or (
                trace.target_work_id == record.target_work_id
                and trace.trigger_code.value == "T1_Disambiguation"
            )
        ]
        if slot == "T6 止损回退":
            relevant = [
                trace for trace in relevant if trace.trigger_code.value == "T6_Stop_Unknown_Or_Budget"
            ]
        relevant = sorted(
            relevant, key=lambda trace: _DEFENSE_TRIGGER_PRIORITY.get(trace.trigger_code.value, 99)
        )
        if slot == "资源边界对照":
            relevant.sort(key=lambda t: t.trigger_code.value != "T5_Resource_Downgrade")
        if slot == "引文复核":
            relevant.sort(key=lambda t: not t.trace_id.startswith("TR-B2-ROLE-"))
        representative = relevant[0] if relevant else None
        main_mention = next((mention for mention in record.mentions if mention.was_expanded), None)
        if slot == "正向标杆" and any(t.trigger_code.value == "T2_Context_Expansion" for t in relevant):
            main_mention = main_mention or next(iter(record.mentions), None)
        mention = main_mention or (record.mentions[0] if record.mentions else None)
        citation_candidate = candidates.get(record.citing_work_id)
        independence = (
            "含目标学者或合作团队"
            if overlap.get(record.citing_work_id)
            else unmatched_label(pool)
            if citation_candidate and citation_candidate.authors
            else "待核验"
        )
        if slot == "T6 止损回退":
            counterfactual = (
                representative.conclusion_delta
                if representative
                else "预算耗尽时停止核查，将未完成项保留为未知，不计入正向影响。"
            )
        elif record.included_in_positive_impact:
            counterfactual = (
                representative.conclusion_delta
                if representative
                else "缺少正文与作者核验材料时，正向影响结论应降为待核验。"
            )
        elif record.citation_category.value == "Resource_Reuse_Only":
            counterfactual = (
                representative.conclusion_delta
                if representative
                else "若缺少方法执行证据，应仅记录资源复用，不计入正向方法影响。"
            )
        else:
            counterfactual = (
                representative.conclusion_delta
                if representative
                else "材料不足时保留未知，不据此推断学术影响。"
            )
        author_credentials = [
            {
                "name": author.name,
                "display_name": f"{author.name} 所在团队" if author.team_phrasing_required else author.name,
                "role": ROLE_LABELS.get(author.author_role.value, author.author_role.value),
                "title": author.honor_title,
                "source": PRESTIGE_SOURCE_LABELS.get(
                    author.verification_source_type, author.verification_source_type
                ),
                "url": safe_url(author.verification_url),
            }
            for author in record.notable_authors
        ]
        trace_view = None
        if representative:
            trace_view = _clean_trace_dict(representative)
        return {
            "slot": slot,
            "evidence_id": record.evidence_id,
            "citing_work_id": record.citing_work_id,
            "title": sanitize_external_text(record.citing_title, 300),
            "year": record.citing_year,
            "venue": sanitize_external_text(record.citing_venue, 120),
            "category": record.citation_category.value,
            "category_label": CATEGORY_LABELS.get(
                record.citation_category.value, record.citation_category.value
            ),
            "version_label": record.version_read.version_label,
            "version_tier": TIER_LABELS.get(record.version_read.source_tier, record.version_read.source_tier),
            "version_url": safe_url(record.version_read.read_url),
            "independence": independence,
            "authors": author_credentials,
            "section_title": sanitize_external_text(mention.section_title, 160)
            if mention
            else "未提供段落定位",
            "location_label": sanitize_external_text(mention.location_label, 120)
            if mention
            else "未提供段落定位",
            "quote": mention.verbatim_quote if mention else "未提供可回查短引。",
            "quote_expanded": bool(mention and mention.was_expanded),
            "evidence_quotes": [
                {
                    "section_title": sanitize_external_text(item.section_title, 160),
                    "location_label": sanitize_external_text(item.location_label, 120),
                    "para_idx": item.para_idx,
                    "quote": item.verbatim_quote,
                    "was_expanded": item.was_expanded,
                }
                for item in record.mentions
            ],
            "rationale": sanitize_external_text(record.decision_rationale, 500),
            "trace": trace_view,
            "trace_chain": [_clean_trace_dict(trace) for trace in relevant],
            "conclusion_delta": sanitize_external_text(counterfactual, 500),
            "boundary": "正向结论必须同时说明执行主体、方法步骤和可回查原句。"
            if record.included_in_positive_impact
            else "资源复用、全文缺失或预算止损均不得推断为正向方法影响。",
            "has_t2": any(t.trigger_code.value == "T2_Context_Expansion" for t in relevant),
            "has_t3": any(t.trigger_code.value == "T3_Preprint_Fallback" for t in relevant),
        }

    positive = [record for record in records if record.included_in_positive_impact]

    known_authors = {key for key, candidate in candidates.items() if candidate.authors}

    def score(record) -> int:
        related = traces_by_work.get(record.citing_work_id, [])
        value = 100
        if record.citing_work_id in known_authors and not overlap.get(record.citing_work_id):
            value += 35
        if any(t.trigger_code.value == "T2_Context_Expansion" for t in related):
            value += 30
        if any(t.trigger_code.value == "T3_Preprint_Fallback" for t in related):
            value += 25
        if record.notable_authors:
            value += 20
            if any(a.verification_source_type != "openalex_metric_only" for a in record.notable_authors):
                value += 15
        if len(record.mentions) > 1 or any(m.was_expanded for m in record.mentions):
            value += 15
        return value

    chosen = sorted(positive, key=lambda record: (-score(record), record.evidence_id))[:2]
    cases = [make_case(record, "正向标杆") for record in chosen]
    resource_cases = [record for record in records if record.citation_category.value == "Resource_Reuse_Only"]
    if resource_cases:

        def resource_score(record) -> tuple[int, int, int, int, str]:
            related = traces_by_work.get(record.citing_work_id, [])
            has_t5 = any(t.trigger_code.value == "T5_Resource_Downgrade" for t in related)
            independent = record.citing_work_id in known_authors and not overlap.get(record.citing_work_id)
            same_work = any(
                case["slot"] == "正向标杆" and case["evidence_id"].split("-E", 1)[0] == record.target_work_id
                for case in cases
            )
            # Multiple quotes from one paragraph count as one supporting passage.
            paragraphs = {m.para_idx for m in record.mentions if m.para_idx is not None}
            return (-int(has_t5), -int(same_work), -int(independent), -len(paragraphs), record.evidence_id)

        boundary = min(resource_cases, key=resource_score)
        cases.append(make_case(boundary, "资源边界对照"))
    elif not cases:
        corrected = [
            record
            for record in records
            if any(
                t.trace_id.startswith("TR-B2-ROLE-") for t in traces_by_work.get(record.citing_work_id, [])
            )
        ]
        cases.extend(make_case(record, "引文复核") for record in corrected[:2])
        t6_records = [
            record
            for record in records
            if any(
                t.trigger_code.value == "T6_Stop_Unknown_Or_Budget"
                for t in traces_by_work.get(record.citing_work_id, [])
            )
        ]
        if t6_records:
            cases.append(make_case(min(t6_records, key=lambda record: record.evidence_id), "T6 止损回退"))
    return cases[:3]


def fulltext_status(records, traces):
    stopped = {t.citing_work_id for t in traces if t.trigger_code == TriggerCode.T6_Stop_Unknown_Or_Budget}
    obtained = [r for r in records if r.version_read.source_tier != "L4_none"]
    return {
        "obtained": len(obtained),
        "verification_completed": sum(r.verification_status.value == "Verified_FullText" for r in records),
        "budget_stopped": sum(
            r.citing_work_id in stopped and r.citation_category == CitationCategory.Unknown_No_FullText
            for r in obtained
        ),
        "no_fulltext": len(records) - len(obtained),
    }


def build_report_reconciliation_pack(
    config,
    selection,
    pool,
    stats,
    records,
    traces,
    audit_report,
    defense_cases,
    corpus_store=None,
    ecosystem=None,
    human_audit=None,
    ablation=None,
) -> dict:
    """Build the deterministic cross-deliverable ledger for the course report."""
    overlap = detect_coauthor_overlap(config, pool)
    candidates_with_authors = {c.citing_work_id for c in pool.candidates if c.authors}
    candidate_counts = {
        work.work_id: sum(c.target_work_id == work.work_id for c in pool.candidates)
        for work in selection.representative_works
    }
    record_counts = {
        work.work_id: sum(r.target_work_id == work.work_id for r in records)
        for work in selection.representative_works
    }
    source_funnels = {funnel.target_work_id: funnel for funnel in pool.funnels}
    funnel_checks = {}
    selected_work_ids = {work.work_id for work in selection.representative_works}
    stats_work_ids = {breakdown.target_work_id for breakdown in stats.per_work}
    conservation_ok = selected_work_ids == stats_work_ids
    for breakdown in stats.per_work:
        work_id = breakdown.target_work_id
        source_funnel = source_funnels.get(work_id)
        try:
            breakdown.validate_conservation()
        except ValueError:
            conservation_ok = False
        work_records = [record for record in records if record.target_work_id == work_id]
        category_counts = {category.value: 0 for category in CitationCategory}
        for record in work_records:
            category_counts[record.citation_category.value] += 1
        category_match = (
            category_counts["Method_Adoption"] == breakdown.method_adoption_count
            and category_counts["Method_Extension"] == breakdown.method_extension_count
            and category_counts["Positive_Evaluation"] == breakdown.positive_eval_only_count
            and category_counts["Resource_Reuse_Only"] == breakdown.resource_reuse_only_count
            and category_counts["Background_Mention"] == breakdown.background_filtered_count
            and category_counts["Negative_Or_Limitation"] == breakdown.negative_filtered_count
            and category_counts["Unknown_No_FullText"] == breakdown.unknown_no_fulltext_count
        )
        source_matches = bool(source_funnel) and all(
            getattr(source_funnel, key) == getattr(breakdown, key)
            for key in (
                "raw_citation_records",
                "deduplicated_total",
                "selected_for_fulltext",
                "skipped_by_budget",
            )
        )
        consistent = (
            candidate_counts.get(work_id, 0) == breakdown.selected_for_fulltext
            and record_counts.get(work_id, 0) == breakdown.selected_for_fulltext
            and category_match
            and source_matches
        )
        funnel_checks[work_id] = {
            "candidate_count_matches_selected": candidate_counts.get(work_id, 0)
            == breakdown.selected_for_fulltext,
            "evidence_count_matches_selected": record_counts.get(work_id, 0)
            == breakdown.selected_for_fulltext,
            "category_counts_match_evidence": category_match,
            "stats_match_source_funnel": source_matches,
            "conserved": consistent,
        }
        conservation_ok = conservation_ok and consistent
    selected_candidate_ids = {candidate.citing_work_id for candidate in pool.candidates}
    evidence_ids_by_work = {record.citing_work_id for record in records}
    conservation_ok = conservation_ok and selected_candidate_ids == evidence_ids_by_work

    quotes_grounded = corpus_store is not None
    if corpus_store is not None:
        for record in records:
            try:
                paragraphs = {
                    p.para_idx: " ".join(p.text.split())
                    for p in corpus_store.get_doc(record.citing_work_id).paragraphs
                }
            except KeyError:
                paragraphs = {}
            for mention in record.mentions:
                quote = " ".join(mention.verbatim_quote.split())
                locations = (
                    [paragraphs.get(mention.para_idx, "")]
                    if mention.para_idx is not None
                    else list(paragraphs.values())
                )
                if not quote or not any(quote in paragraph for paragraph in locations):
                    quotes_grounded = False
                    break
            if not quotes_grounded:
                break
    trigger_counts: dict[str, int] = {trigger.value: 0 for trigger in TriggerCode}
    for trace in traces:
        trigger_counts[trace.trigger_code.value] = trigger_counts.get(trace.trigger_code.value, 0) + 1
    categories: dict[str, int] = {category.value: 0 for category in CitationCategory}
    for record in records:
        key = record.citation_category.value
        categories[key] = categories.get(key, 0) + 1
    tiers: dict[str, int] = {
        tier: 0 for tier in ("L1_arxiv_html", "L2_acl_pdf", "L3_preprint_fallback", "L4_none")
    }
    for record in records:
        key = record.version_read.source_tier
        tiers[key] = tiers.get(key, 0) + 1
    positive = [record for record in records if record.included_in_positive_impact]
    funnel_rows = [row.model_dump(mode="json") for row in stats.per_work]
    totals = {key: sum(row[key] for row in funnel_rows) for key in funnel_rows[0] if key != "target_work_id"}
    totals["target_work_id"] = "合计"
    fulltext_by_work = {}
    for work in selection.representative_works:
        work_records = [record for record in records if record.target_work_id == work.work_id]
        fulltext_by_work[work.work_id] = fulltext_status(work_records, traces)
    total_fulltext = {
        key: sum(row[key] for row in fulltext_by_work.values())
        for key in ("obtained", "verification_completed", "budget_stopped", "no_fulltext")
    }
    audit_zero_errors = bool(
        audit_report
        and audit_report.passed
        and not any(v.severity == "error" for v in audit_report.violations)
    )
    optional: dict = {}
    if ecosystem:
        optional["ecosystem"] = {
            "total": len(ecosystem.artifacts),
            "ok": sum(artifact.fetch_status == "ok" for artifact in ecosystem.artifacts),
            "artifacts": [artifact.model_dump(mode="json") for artifact in ecosystem.artifacts],
        }
    if human_audit:
        optional["human_audit"] = {
            "sampled_count": human_audit.sampled_count,
            "exact_category_matches": human_audit.exact_category_matches,
            "exact_accuracy": human_audit.exact_accuracy,
            "error_breakdown": human_audit.error_breakdown,
        }
    if ablation:
        optional["ablation"] = {
            "benchmark_sample_size": ablation.benchmark_sample_size,
            "systems": [system.model_dump(mode="json") for system in ablation.systems],
            "key_findings": ablation.key_findings,
        }
    return {
        "scholar_and_scope": {
            "scholar_name_zh": config.scholar_name_zh,
            "scholar_name_en": config.scholar_name_en,
            "disambiguation_anchor_count": sum(
                bool(value) for value in config.disambiguation_ids.model_dump().values()
            ),
            "excluded_homonym_count": len(selection.excluded_homonyms),
            "api_budget": config.api_budget.model_dump(mode="json"),
            "representative_work_limit": config.max_representative_works,
            "citing_sample_quota_per_work": config.max_citing_per_work,
            "year_range": list(config.year_range),
            "works": [work.model_dump(mode="json") for work in selection.representative_works],
        },
        "conservation_checks": {
            "all_funnels_conserved": conservation_ok,
            "all_quotes_grounded_in_corpus": quotes_grounded,
            "audit_passed_zero_errors": audit_zero_errors,
            "per_work_funnel_checks": funnel_checks,
        },
        "funnel_and_categories": {
            "per_work": funnel_rows,
            "total": totals,
            "fulltext_status_by_work": fulltext_by_work,
            "fulltext_status_total": total_fulltext,
            "fulltext_tiers": tiers,
            "positive_independence": {
                "independent_third_party": sum(
                    not overlap.get(r.citing_work_id) and r.citing_work_id in candidates_with_authors
                    for r in positive
                ),
                "coauthor_continuation": sum(bool(overlap.get(r.citing_work_id)) for r in positive),
                "pending_verification": sum(
                    r.citing_work_id not in candidates_with_authors for r in positive
                ),
            },
            "citation_categories": categories,
            "trigger_counts": trigger_counts,
        },
        "defense_cases": defense_cases,
        "optional_extensions": optional,
    }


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
            else unmatched_label(pool)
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
                f"{author['name']} 所在团队" if author.get("team_phrasing_required", True) else author["name"]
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
        view["has_t2_expansion"] = any(t["trigger_code"] == "T2_Context_Expansion" for t in record_traces)
        view["has_t5_downgrade"] = any(t["trigger_code"] == "T5_Resource_Downgrade" for t in record_traces)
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
            works_view.append(
                {
                    "work_id": b.target_work_id,
                    "title": b.target_work_id,
                    "year": "",
                    "venue": "",
                    "core_method_anchors": [],
                    "resource_anchors": [],
                    "positive_count": b.positive_impact_count,
                }
            )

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

    breakdowns = []
    for row in stats.per_work:
        status = fulltext_status([r for r in records if r.target_work_id == row.target_work_id], traces)
        status["fulltext_count"] = status.pop("obtained")
        breakdowns.append({**row.model_dump(mode="json"), **status})

    state = {
        "generated_at": stats.generated_at,
        "review": human_audit.model_dump(mode="json") if human_audit else None,
        "eco": ecosystem_view,
        "bench": ablation.model_dump(mode="json") if ablation else None,
        "scholar": {
            "name_zh": config.scholar_name_zh,
            "name_en": config.scholar_name_en,
            "affiliations": config.affiliation_history,
        },
        "records": views,
        "traces": cleaned_all_traces,
        "breakdowns": breakdowns,
        "defense_cases": select_defense_cases(records, traces, config, pool),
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

    display_breakdowns = list(breakdowns)
    if len(display_breakdowns) > 1:
        total = {"target_work_id": "合计"}
        for key in display_breakdowns[0]:
            if key != "target_work_id":
                total[key] = sum(row[key] for row in display_breakdowns)
        display_breakdowns.append(total)

    env = Environment(loader=FileSystemLoader(ASSETS), autoescape=select_autoescape(["html"]))
    image = base64.b64encode((ASSETS / "ginkgo.png").read_bytes()).decode("ascii")
    style = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    return env.get_template("dashboard.html").render(
        config=config,
        stats=stats,
        records=views,
        breakdowns=display_breakdowns,
        body_html=Markup(body_html),
        state=Markup(serialized),
        style=Markup(style.replace("url(ginkgo.png)", f"url(data:image/png;base64,{image})")),
        script=Markup((ASSETS / "dashboard.js").read_text(encoding="utf-8")),
        independence=independence_statement(records, overlap, pool),
    )
