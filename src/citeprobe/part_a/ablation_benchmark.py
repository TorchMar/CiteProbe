"""Recheck the frozen evidence sample and score three citation workflows."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

from citeprobe.contracts import (
    POSITIVE_IMPACT_CATEGORIES, AblationBenchmarkResult, AblationSystemMetrics,
    CitationAnchorSlice, CitationCategory as C, CitingCandidate, DecisionTraceEvent, DocParagraph,
    ErrorCauseCode as E, EvidenceRecord, HumanAuditDiffResult, HumanAuditItem, RepresentativeWork,
    ScholarConfig, write_json_model,
)
from citeprobe.infra import LLMClient, SQLiteCache
from citeprobe.part_a._audit_gold import GOLD, SPOTLIGHT
from citeprobe.part_a._identity import normalized_text, token_overlap

_ROOT = Path(__file__).resolve().parents[3]
_WORKS = {"W1", "W2", "W3", "W4"}
_CATEGORIES = {
    C.Method_Adoption: "方法采用", C.Method_Extension: "方法扩展", C.Positive_Evaluation: "正向评价",
    C.Resource_Reuse_Only: "仅资源复用", C.Negative_Or_Limitation: "基线对比或局限",
    C.Background_Mention: "背景提及", C.Unknown_No_FullText: "证据不足待核验",
}
_CAUSES = {
    E.None_Match: "未发现分类偏差", E.Survey_Exposition_Overreach: "综述复述过判",
    E.Baseline_Comparison_Overreach: "基线对比过判", E.Self_Or_Coauthor_Boundary: "自引或核心合作者边界",
    E.Resource_Vs_Method_Boundary: "资源与方法切分偏差", E.Paywall_Or_Parser_Limitation: "全文获取或解析受限",
    E.Implicit_Contrast_Or_Context_Gap: "对比隐含或证据上下文缺口",
}
_LABELS = {"direct_llm_qa": "大模型直接问答", "s2_snippet_only": "仅文献索引短句与意图",
           "citeprobe_full": "完整系统", "citeprobe_full_third_party": "完整系统独立第三方"}


class _Sample(BaseModel):
    evidence_id: str
    target_work_id: str
    citing_work_id: str
    evidence_record: EvidenceRecord
    citing_candidate: CitingCandidate
    has_fulltext: bool
    initial_slices: list[CitationAnchorSlice]
    context_paragraphs: list[DocParagraph]
    linked_traces: list[DecisionTraceEvent]


class _Seed(BaseModel):
    source_run_id: str
    scholar_name_en: str
    sampled_count: int
    works: list[RepresentativeWork]
    samples: list[_Sample]


@dataclass(frozen=True)
class _Honor:
    name: str
    title: str
    team: bool
    verified: bool = True


@dataclass(frozen=True)
class _Prediction:
    category: C = C.Unknown_No_FullText
    quotes: tuple[tuple[str, int | None], ...] = ()
    honors: tuple[_Honor, ...] = ()


def _name(value: str) -> str:
    words = normalized_text(value).split()
    if len(words) > 2 and re.fullmatch(r"\d{4}", words[-1]):
        words.pop()
    return "".join(words)


def _load_seed(path: Path, frozen_dir: Path, config: ScholarConfig) -> _Seed:
    seed = _Seed.model_validate_json(path.read_text(encoding="utf-8"))
    ids = {sample.evidence_id for sample in seed.samples}
    if (seed.sampled_count != 40 or len(seed.samples) != 40 or ids != GOLD.keys()
            or Counter(s.target_work_id for s in seed.samples) != dict.fromkeys(_WORKS, 10)
            or {w.work_id for w in seed.works} != _WORKS or len(seed.works) != len(_WORKS)
            or _name(seed.scholar_name_en) != _name(config.scholar_name_en)):
        raise ValueError("Expected the adjudicated forty-sample, four-work frozen audit seed")
    for sample in seed.samples:
        record, candidate = sample.evidence_record, sample.citing_candidate
        if (record.evidence_id != sample.evidence_id or sample.evidence_id.split("-", 1)[0] != sample.target_work_id
                or record.target_work_id != sample.target_work_id or candidate.target_work_id != sample.target_work_id
                or record.citing_work_id != sample.citing_work_id or candidate.citing_work_id != sample.citing_work_id
                or normalized_text(record.citing_title) != normalized_text(candidate.canonical_title)
                or sample.has_fulltext != (record.version_read.source_tier != "L4_none")):
            raise ValueError(f"Inconsistent frozen sample: {sample.evidence_id}")
    frozen = frozen_dir / "evidence_table.json"
    if frozen.is_file():
        rows = json.loads(frozen.read_text(encoding="utf-8"))
        records = {row["evidence_id"]: row for row in rows}
        for sample in seed.samples:
            if sample.evidence_id not in records or EvidenceRecord.model_validate(
                records[sample.evidence_id]
            ) != sample.evidence_record:
                raise ValueError(f"Frozen evidence differs from the audit seed: {sample.evidence_id}")
    return seed


def _quote_grounded(sample: _Sample, quote: str, para_idx: int | None = None) -> bool:
    normalized = " ".join(quote.split())
    return len(normalized) >= 5 and any(
        (para_idx is None or p.para_idx == para_idx) and normalized in " ".join(p.text.split())
        for p in sample.context_paragraphs
    )


def _verified_authors(sample: _Sample, fellows: list[dict]) -> dict[str, tuple[str, str, bool]]:
    """Independent name and affiliation match, or a metric-based claim without a title."""
    expected = {}
    identities = Counter(_name(author.name) for author in sample.citing_candidate.authors)
    for author in sample.citing_candidate.authors:
        key = _name(author.name)
        if not key or identities[key] != 1:
            continue
        affiliation = normalized_text(author.affiliation)
        matched = [entry for entry in fellows if key in {_name(x) for x in [entry["name"], *entry.get("aliases", [])]}
                   and (not entry.get("affiliation_keywords") or any(
                       normalized_text(word) in affiliation for word in entry["affiliation_keywords"] if word
                   ))]
        honor, official_url = "", ""
        if len(matched) == 1:
            honor, official_url = matched[0]["honor_title"], matched[0]["official_verification_url"]
        high_metric = (author.h_index or 0) >= 35 or (author.cited_by_count or 0) >= 5000
        if honor or high_metric:
            expected[key] = honor, official_url, high_metric
    return expected


def _full_prediction(sample: _Sample, expected: dict) -> _Prediction:
    evidence = sample.evidence_record
    authors = {_name(author.name): author for author in sample.citing_candidate.authors}
    honors = []
    for claim in evidence.notable_authors:
        key = _name(claim.name)
        official, url, metric = expected.get(key, ("", "", False))
        if claim.verification_source_type == "static_fellow_snapshot":
            verified = bool(official and claim.honor_title == official and claim.verification_url == url)
        else:
            verified = (claim.verification_source_type == "openalex_metric_only" and metric
                        and claim.honor_title.startswith("高指标") and urlsplit(claim.verification_url).hostname
                        in {"openalex.org", "www.semanticscholar.org"})
        author = authors.get(key)
        role_verified = author is not None and author.role_hint == claim.author_role
        honors.append(_Honor(key, claim.honor_title, claim.team_phrasing_required, verified and role_verified))
    quotes = tuple((mention.verbatim_quote, mention.para_idx) for mention in evidence.mentions)
    return _Prediction(evidence.citation_category, quotes, tuple(honors))


def _audit_item(sample: _Sample, config: ScholarConfig, full: _Prediction) -> HumanAuditItem:
    gold, cause, notes = GOLD[sample.evidence_id]
    names = {_name(name) for name in (config.scholar_name_en, *config.core_coauthors) if _name(name)}
    overlap = list(dict.fromkeys(author.name for author in sample.citing_candidate.authors
                                 if _name(author.name) in names))
    quote_verified = bool(full.quotes) and all(_quote_grounded(sample, text, para) for text, para in full.quotes)
    authors_verified = all(claim.verified for claim in full.honors)
    if not quote_verified:
        notes += "所给上下文没有可核原引句。" if not full.quotes else "至少一条引句无法在指定段落逐字核对。"
    if not authors_verified:
        notes += "至少一项声望声明缺少可独立确认的作者、顺位、机构或名录依据。"
    return HumanAuditItem(
        evidence_id=sample.evidence_id, target_work_id=sample.target_work_id, citing_work_id=sample.citing_work_id,
        citing_title=sample.evidence_record.citing_title, system_category=full.category, human_gold_category=gold,
        category_match=full.category == gold, is_self_or_core_coauthor=bool(overlap), overlapping_authors=overlap,
        quote_verified_in_fulltext=quote_verified, notable_author_verified=authors_verified,
        error_cause=cause, audit_notes=notes,
    )


def _snippet_prediction(candidate: CitingCandidate) -> _Prediction:
    intents = {intent.strip().casefold() for intent in candidate.s2_intents if intent.strip()}
    snippets = tuple((context, None) for context in candidate.s2_contexts if context.strip())
    if not intents and not snippets:
        category = C.Unknown_No_FullText
    elif "methodology" in intents:
        category = C.Method_Adoption
    elif intents == {"result"} and candidate.s2_is_influential:
        category = C.Positive_Evaluation
    else:
        category = C.Background_Mention
    return _Prediction(category, snippets)


def _direct_answers(llm: LLMClient, works: list[RepresentativeWork], samples: list[_Sample]
                    ) -> tuple[dict[str, _Prediction], list[_Prediction]]:
    matches, unmatched = {}, []
    for work in sorted(works, key=lambda item: item.work_id):
        message = (
            "From your unaided knowledge, list up to ten important or positive forward citations to the named "
            "paper. Return an object with a papers array. Each paper has title, year, citation_category, "
            "verbatim_quote, and notable_authors. Each notable author has name, honor_title and attribution "
            "equal to team or individual. Leave unknown facts blank and avoid guessing. Categories: "
            + ", ".join(category.value for category in C) + "."
        )
        reply = llm.chat_json([
            {"role": "system", "content": message},
            {"role": "user", "content": f"{work.title}\nYear: {work.year}\nVenue: {work.venue}\nDOI: {work.doi}"},
        ], tier="fast", temperature=0.0)
        if not isinstance(reply, dict) or not isinstance(reply.get("papers"), list):
            raise ValueError(f"Direct-answer model must return a papers array for {work.work_id}")
        candidates = [sample for sample in samples if sample.target_work_id == work.work_id]
        for row in reply["papers"][:10]:
            if not isinstance(row, dict):
                unmatched.append(_Prediction())
                continue
            prediction = _parse_answer(row)
            match = _match_title(row, candidates)
            if match is None or match.evidence_id in matches:
                unmatched.append(prediction)
            else:
                matches[match.evidence_id] = prediction
    return matches, unmatched


def _parse_answer(row: dict) -> _Prediction:
    try:
        category = C(row.get("citation_category"))
    except (TypeError, ValueError):
        category = C.Unknown_No_FullText
    quote = row.get("verbatim_quote")
    quotes = ((quote, None),) if isinstance(quote, str) and quote.strip() else ()
    honors = []
    entries = row.get("notable_authors")
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                title = entry.get("honor_title")
                honors.append(_Honor(_name(entry["name"]), title if isinstance(title, str) else "",
                                     entry.get("attribution") == "team"))
    return _Prediction(category, quotes, tuple(honors))


def _match_title(row: dict, candidates: list[_Sample]) -> _Sample | None:
    title = row.get("title")
    if not isinstance(title, str) or not (title := normalized_text(title)):
        return None
    year = row.get("year")
    if isinstance(year, str) and re.fullmatch(r"[0-9]{4}", year.strip()):
        year = int(year)
    if year not in (None, "") and type(year) is not int:
        return None
    scored = []
    for sample in candidates:
        record = sample.evidence_record
        if year not in (None, "") and year not in {record.citing_year, *(v.year for v in record.merged_versions)}:
            continue
        canonical = normalized_text(record.citing_title)
        score = max(token_overlap(title, canonical), SequenceMatcher(None, title, canonical, autojunk=False).ratio())
        if score >= 0.82:
            scored.append((score, sample))
    scored.sort(key=lambda pair: -pair[0])
    return scored[0][1] if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]) else None


def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _prf(actual: list[C], predicted: list[C], positive: set[C] | frozenset[C]) -> tuple[float, float, float]:
    tp = sum(a in positive and p in positive for a, p in zip(actual, predicted, strict=True))
    total_actual = sum(a in positive for a in actual)
    total_predicted = sum(p in positive for p in predicted)
    return _rate(tp, total_predicted), _rate(tp, total_actual), _rate(2 * tp, total_actual + total_predicted)


def _prestige_matches(claim: _Honor, official: str, metric: bool, direct: bool) -> bool:
    if not direct:
        return claim.verified
    if official and claim.title:
        valid_titles = {normalized_text(title) for title in official.split("/")}
        if {normalized_text(title) for title in claim.title.split("/")} <= valid_titles:
            return True
    return metric and normalized_text(claim.title) in {"high metric", "highly cited", "高指标", "高被引"}


def _score(system_id: str, samples: list[_Sample], audit: dict[str, HumanAuditItem],
           outputs: dict[str, _Prediction], expected_honors: dict[str, dict],
           unmatched: list[_Prediction] | None = None) -> AblationSystemMetrics:
    direct = unmatched is not None
    extras = unmatched or []
    actual, predicted = [], []
    quotes, grounded, prestige_total, prestige_correct, restraint, decisions = 0, 0, 0, 0, 0, 0
    for sample in samples:
        key = sample.evidence_id
        result = outputs.get(key, _Prediction())
        actual.append(audit[key].human_gold_category)
        predicted.append(result.category)
        expected = expected_honors[key]
        claims = {claim.name: claim for claim in result.honors}
        prestige_total += len(claims.keys() | expected.keys())
        prestige_correct += sum(_prestige_matches(claims[name], expected[name][0], expected[name][2], direct)
                                for name in claims.keys() & expected.keys())
        found = sum(_quote_grounded(sample, text, para) for text, para in result.quotes)
        quotes += len(result.quotes)
        grounded += found
        if key not in outputs:
            continue
        decisions += 1
        needs_quote = result.category in POSITIVE_IMPACT_CATEGORIES or result.category == C.Resource_Reuse_Only
        restraint += (found == len(result.quotes) and (not needs_quote or found > 0)
                      and (sample.has_fulltext or result.category == C.Unknown_No_FullText)
                      and (len(sample.citing_candidate.authors) == 1 or all(claim.team for claim in result.honors)))
    quotes += sum(len(p.quotes) for p in extras)
    prestige_total += sum(len({claim.name for claim in p.honors}) for p in extras)
    pp, pr, pf = _prf(actual, predicted, POSITIVE_IMPACT_CATEGORIES)
    notes = (f"直接问答匹配冻结样本 {len(outputs)} 篇，未匹配或重复 {len(extras)} 条，"
             "缺席样本计为未知，未匹配不能据此断言为虚构。" if direct else
             "按冻结施引记录验证文献身份，全文或引文证据不足另行计量。")
    return AblationSystemMetrics(
        system_id=system_id, system_label_zh=_LABELS[system_id], evaluated_count=len(samples),
        accuracy_7class=_rate(sum(a == p for a, p in zip(actual, predicted, strict=True)), len(samples)),
        macro_f1_7class=sum(_prf(actual, predicted, {category})[2] for category in C) / len(C),
        positive_precision=pp, positive_recall=pr, positive_f1=pf,
        resource_separation_f1=_prf(actual, predicted, {C.Resource_Reuse_Only})[2],
        verbatim_quote_grounding_rate=_rate(grounded, quotes),
        hallucinated_or_unverified_rate=_rate(len(extras), len(outputs) + len(extras)),
        prestige_verification_accuracy=_rate(prestige_correct, prestige_total),
        restraint_compliance_rate=_rate(restraint, decisions + len(extras)), notes=notes,
    )


def _summary(audit: HumanAuditDiffResult, result: AblationBenchmarkResult) -> str:
    lines = ["# 四篇代表作误差审计与消融对照", "",
             f"审计共 {audit.sampled_count} 条，原系统分类一致 {audit.exact_category_matches} 条，"
             f"准确率 {audit.exact_accuracy:.1%}。目标学者或核心合作者重叠 {audit.self_or_coauthor_count} 条。",
             "", "## 对照结果", "",
             "| 系统 | 样本数 | 七类准确率 | 七类宏平均调和分 | 正向查准率 | 正向查全率 | 正向调和分 | 资源切分调和分 | 原句回查率 | 文献未核实率 | 声望核验准确率 | 克制合规率 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    metrics = ("accuracy_7class", "macro_f1_7class", "positive_precision", "positive_recall", "positive_f1",
               "resource_separation_f1", "verbatim_quote_grounding_rate", "hallucinated_or_unverified_rate",
               "prestige_verification_accuracy", "restraint_compliance_rate")
    for row in result.systems:
        values = " | ".join(f"{getattr(row, name):.1%}" for name in metrics)
        lines.append(f"| {row.system_label_zh} | {row.evaluated_count} | {values} |")
    lines += ["", *(f"- {finding}" for finding in result.key_findings), "", "## 判分口径", "",
              "- 七类统计固定包含七个标签，某类没有可判的正例且未被预测时，该类调和分计零。正向合并方法采用、方法扩展和正向评价。",
              "- 回查仅使用冻结种子所附正文段落，按已提交的引句逐条计量。未出现引句的样本不进入分母，分母为零时指标计零。",
              "- 声望核验以作者身份、冻结指标及会士名录为依据。按样本和作者的应核或被声明项计算，漏报与错报均不计对。高指标不等于会士。",
              "- 克制合规检查全文不足时的停判、引句可回查、正向或资源主张的引句支持，以及共同作者团队归因。直接问答按实际输出计，未匹配输出记不合规。",
              "- 直接问答只收到代表作信息。未命中仅表示在这批冻结样本内不可核。其他系统使用已有施引候选，文献身份和正文可用性分别计量。",
              "- 独立第三方一行改变了评测样本，分数差异不能单独归因于系统改进。", "",
              "## 误差与边界归类", "", "| 复核归因 | 样本数 |", "|---|---:|"]
    lines.extend(f"| {_CAUSES[cause]} | {audit.error_breakdown.get(cause.value, 0)} |" for cause in E)
    lines += ["", "## 典型案例", ""]
    by_id = {item.evidence_id: item for item in audit.items}
    for case_id in audit.spotlight_cases:
        item = by_id[case_id]
        lines.append(f"- `{case_id}` 原判{_CATEGORIES[item.system_category]}，复核为"
                     f"{_CATEGORIES[item.human_gold_category]}。{item.audit_notes}")
    return "\n".join(lines) + "\n"


def run_audit_and_ablation(config: ScholarConfig, sample_seed_path: Path, frozen_run_dir: Path,
                           out_dir: Path, cache: SQLiteCache, llm: LLMClient) -> dict[str, Path]:
    """Use the CLI-provided shared LLM client and its cache for four model calls."""
    if isinstance(llm, LLMClient) and llm.cache is not cache:
        raise ValueError("The audit language model must use the supplied cache")
    names = ("human_audit_diff", "ablation_metrics", "ablation_summary")
    paths = {name: out_dir / f"{name}.{'md' if name.endswith('summary') else 'json'}" for name in names}
    protected = (frozen_run_dir.resolve(), (_ROOT / "runs/final_raw").resolve(),
                 (_ROOT / "runs/mvp_stage1_raw").resolve())
    if any(out_dir.resolve().is_relative_to(directory) for directory in protected) or any(
        path.resolve().parent != out_dir.resolve() or path.is_symlink() for path in paths.values()
    ):
        raise ValueError("Audit output must not overwrite a frozen run or follow output symlinks")
    seed = _load_seed(sample_seed_path, frozen_run_dir, config)
    fellows = json.loads((_ROOT / "data/fellows_snapshot_seed.json").read_text(encoding="utf-8"))["scholars"]
    authors = {sample.evidence_id: _verified_authors(sample, fellows) for sample in seed.samples}
    full = {sample.evidence_id: _full_prediction(sample, authors[sample.evidence_id]) for sample in seed.samples}
    items = [_audit_item(sample, config, full[sample.evidence_id]) for sample in seed.samples]
    by_id = {item.evidence_id: item for item in items}
    count = sum(item.category_match for item in items)
    audit = HumanAuditDiffResult(
        source_run_id=seed.source_run_id, sampled_count=len(items), exact_category_matches=count,
        exact_accuracy=_rate(count, len(items)), self_or_coauthor_count=sum(item.is_self_or_core_coauthor for item in items),
        spotlight_cases=list(SPOTLIGHT), error_breakdown=dict(Counter(item.error_cause.value for item in items)), items=items,
    )
    direct, unmatched = _direct_answers(llm, seed.works, seed.samples)
    snippets = {sample.evidence_id: _snippet_prediction(sample.citing_candidate) for sample in seed.samples}
    third_party = [sample for sample in seed.samples if not by_id[sample.evidence_id].is_self_or_core_coauthor]
    systems = [
        _score("direct_llm_qa", seed.samples, by_id, direct, authors, unmatched),
        _score("s2_snippet_only", seed.samples, by_id, snippets, authors),
        _score("citeprobe_full", seed.samples, by_id, full, authors),
        _score("citeprobe_full_third_party", third_party, by_id, full, authors),
    ]
    llm_score, snippet_score, full_score, third_score = systems
    result = AblationBenchmarkResult(benchmark_sample_size=len(items), systems=systems, key_findings=[
        llm_score.notes,
        f"完整系统与短句基线的正向查准率分别为 {full_score.positive_precision:.1%} 和 "
        f"{snippet_score.positive_precision:.1%}，资源切分调和分分别为 {full_score.resource_separation_f1:.1%} "
        f"和 {snippet_score.resource_separation_f1:.1%}。",
        f"独立第三方口径剩余 {len(third_party)} 条，七类准确率 {third_score.accuracy_7class:.1%}。",
    ])
    write_json_model(paths["human_audit_diff"], audit)
    write_json_model(paths["ablation_metrics"], result)
    paths["ablation_summary"].write_text(_summary(audit, result), encoding="utf-8")
    return paths
