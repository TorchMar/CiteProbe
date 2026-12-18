"""Recheck the frozen evidence sample and score three citation workflows."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

from citeprobe.contracts import (
    POSITIVE_IMPACT_CATEGORIES,
    AblationBenchmarkResult,
    AblationSystemMetrics,
    AuthorRole,
    CitationAnchorSlice,
    CitingCandidate,
    DecisionTraceEvent,
    DocParagraph,
    EvidenceRecord,
    HumanAuditDiffResult,
    HumanAuditItem,
    ParsedCorpusResult,
    RepresentativeWork,
    ScholarConfig,
    read_json_model,
    write_json_model,
)
from citeprobe.contracts import CitationCategory as C
from citeprobe.contracts import ErrorCauseCode as E
from citeprobe.discovery._identity import normalized_text, token_overlap
from citeprobe.evaluation._audit_gold import (
    BIBLIOGRAPHY_SUPPORT,
    FULLTEXT_SUPPORT,
    GOLD,
    QUOTE_ANCHOR_MISMATCH,
    SNIPPET_SUPPORT,
    SPOTLIGHT,
    SUPPORT,
)
from citeprobe.infra import LLMClient, SQLiteCache

_ROOT = Path(__file__).resolve().parents[3]
_WORKS = {"W1", "W2", "W3", "W4"}
_CATEGORIES = {
    C.Method_Adoption: "方法采用",
    C.Method_Extension: "方法扩展",
    C.Positive_Evaluation: "正向评价",
    C.Resource_Reuse_Only: "仅资源复用",
    C.Negative_Or_Limitation: "基线对比或局限",
    C.Background_Mention: "背景提及",
    C.Unknown_No_FullText: "全文缺失未知",
}
_CAUSES = {
    E.None_Match: "未发现分类偏差",
    E.Survey_Exposition_Overreach: "综述复述过判",
    E.Baseline_Comparison_Overreach: "基线对比过判",
    E.Self_Or_Coauthor_Boundary: "自引或核心合作者边界",
    E.Resource_Vs_Method_Boundary: "资源与方法切分偏差",
    E.Paywall_Or_Parser_Limitation: "全文获取或解析受限",
    E.Implicit_Contrast_Or_Context_Gap: "对比隐含或证据上下文缺口",
}
_LABELS = {
    "direct_llm_qa": "大模型直接问答",
    "s2_snippet_only": "仅文献索引短句与意图",
    "citeprobe_full": "完整系统",
    "citeprobe_full_third_party": "完整系统独立第三方",
}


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
    _fulltext: list[DocParagraph] | None = None


class _ScholarAudit(HumanAuditDiffResult):
    scholar_name_en: str


class _ScholarBenchmark(AblationBenchmarkResult):
    scholar_name_en: str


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
    verified: bool = False


@dataclass(frozen=True)
class _Prediction:
    category: C | None = None
    quotes: tuple[tuple[str, int | None], ...] = ()
    honors: tuple[_Honor, ...] = ()


@dataclass(frozen=True)
class _DirectAnswers:
    matched: dict[str, _Prediction]
    unmatched: list[_Prediction]
    duplicates: int
    invalid: int


def _author_match_keys(name: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", name.casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = re.sub(r"[-\u2010-\u2015\u2212\ufe58\ufe63\uff0d]", "", folded)
    tokens = re.findall(r"[^\W_]+", folded)
    if len(tokens) >= 2 and re.fullmatch(r"\d{4}", tokens[-1]):
        tokens.pop()
    tokens = [token for token in tokens if token.isalpha()]
    if not tokens:
        return set()
    keys = {"space:" + " ".join(tokens), "joined:" + "".join(tokens)}
    if len(tokens) >= 3 and all(len(token) == 1 for token in tokens[1:-1]):
        keys.update({"abbr:" + tokens[0] + " " + tokens[-1], "joined:" + tokens[0] + tokens[-1]})
    return keys


def _matching_name(name: str, authors: dict) -> str:
    keys = _author_match_keys(name)
    matches = [other for other in authors if keys & _author_match_keys(other)]
    return matches[0] if len(matches) == 1 else name


def _load_seed(path: Path, frozen_dir: Path, config: ScholarConfig) -> _Seed:
    seed = _Seed.model_validate_json(path.read_text(encoding="utf-8"))
    ids = {sample.evidence_id for sample in seed.samples}
    if (
        seed.sampled_count != 40
        or len(seed.samples) != 40
        or ids != GOLD.keys()
        or ids != SUPPORT.keys()
        or Counter(s.target_work_id for s in seed.samples) != dict.fromkeys(_WORKS, 10)
        or {w.work_id for w in seed.works} != _WORKS
        or len(seed.works) != len(_WORKS)
        or not _author_match_keys(seed.scholar_name_en) & _author_match_keys(config.scholar_name_en)
    ):
        raise ValueError("Expected the adjudicated forty-sample, four-work frozen audit seed")
    corpus_path = frozen_dir / "part_a" / "parsed_citations.json"
    if not corpus_path.is_file():
        corpus_path = frozen_dir / "parsed_citations.json"
    corpus = None
    if corpus_path.is_file():
        corpus = {
            doc.citing_work_id: doc for doc in read_json_model(corpus_path, ParsedCorpusResult).documents
        }
    for sample in seed.samples:
        record, candidate = sample.evidence_record, sample.citing_candidate
        if (
            record.evidence_id != sample.evidence_id
            or sample.evidence_id.split("-", 1)[0] != sample.target_work_id
            or record.target_work_id != sample.target_work_id
            or candidate.target_work_id != sample.target_work_id
            or record.citing_work_id != sample.citing_work_id
            or candidate.citing_work_id != sample.citing_work_id
            or normalized_text(record.citing_title) != normalized_text(candidate.canonical_title)
            or record.citing_year != candidate.year
            or sample.has_fulltext != (record.version_read.source_tier != "L4_none")
            or sample.has_fulltext == (GOLD[sample.evidence_id][0] == C.Unknown_No_FullText)
        ):
            raise ValueError(f"Inconsistent frozen sample: {sample.evidence_id}")
        support = SUPPORT[sample.evidence_id]
        indices = {paragraph.para_idx for paragraph in sample.context_paragraphs}
        if (
            len(indices) != len(sample.context_paragraphs)
            or bool(support) != bool(indices)
            or any(not _contains(sample.context_paragraphs, quote, para) for para, quote in support)
        ):
            raise ValueError(f"Gold evidence no longer matches its frozen paragraphs: {sample.evidence_id}")
        if any(
            not any(fragment in text for text in candidate.s2_contexts)
            for fragment in SNIPPET_SUPPORT.get(sample.evidence_id, ())
        ):
            raise ValueError(f"Gold evidence no longer matches its frozen snippets: {sample.evidence_id}")
        if corpus is not None:
            doc = corpus.get(sample.citing_work_id)
            if (
                doc is None
                or doc.target_work_id != sample.target_work_id
                or doc.has_fulltext != sample.has_fulltext
                or any(
                    not _contains(doc.paragraphs, quote, para)
                    for para, quote in FULLTEXT_SUPPORT.get(sample.evidence_id, ())
                )
            ):
                raise ValueError(
                    f"Gold evidence no longer matches the frozen full text: {sample.evidence_id}"
                )
            sample._fulltext = doc.paragraphs
        bibliography = [" ".join(row.bib_entry_matched.split()) for row in sample.initial_slices]
        if any(
            not any(fragment in entry for entry in bibliography)
            for fragment in BIBLIOGRAPHY_SUPPORT.get(sample.evidence_id, ())
        ):
            raise ValueError(f"Gold evidence no longer matches the frozen bibliography: {sample.evidence_id}")
    frozen = frozen_dir / "evidence_table.json"
    if frozen.is_file():
        rows = json.loads(frozen.read_text(encoding="utf-8"))
        records = {row["evidence_id"]: row for row in rows}
        for sample in seed.samples:
            if (
                sample.evidence_id not in records
                or EvidenceRecord.model_validate(records[sample.evidence_id]) != sample.evidence_record
            ):
                raise ValueError(f"Frozen evidence differs from the audit seed: {sample.evidence_id}")
    return seed


def _contains(paragraphs: list[DocParagraph], quote: str, para_idx: int | None) -> bool:
    normalized = " ".join(quote.split())
    return any(
        (para_idx is None or p.para_idx == para_idx) and normalized in " ".join(p.text.split())
        for p in paragraphs
    )


def _quote_grounded(sample: _Sample, quote: str, para_idx: int | None = None) -> bool:
    normalized = " ".join(quote.split())
    if not (
        (len(normalized) >= 12 and len(normalized.split()) >= 3)
        or (len(normalized) >= 8 and re.search(r"[\u3400-\u9fff]", normalized))
    ):
        return False
    paragraphs = sample.context_paragraphs if sample._fulltext is None else sample._fulltext
    return _contains(paragraphs, normalized, para_idx)


def _verified_authors(sample: _Sample, fellows: list[dict]) -> dict[str, tuple[str, str, bool]]:
    """Independent name and affiliation match, or a metric-based claim without a title."""
    if not sample.has_fulltext:
        return {}
    expected = {}
    identities = Counter(
        key for author in sample.citing_candidate.authors for key in _author_match_keys(author.name)
    )
    for author in sample.citing_candidate.authors:
        keys = _author_match_keys(author.name)
        if not keys or any(identities[key] != 1 for key in keys):
            continue
        affiliation = normalized_text(author.affiliation)
        matched = []
        for entry in fellows:
            if not any(keys & _author_match_keys(x) for x in [entry["name"], *entry.get("aliases", [])]):
                continue
            keywords = entry.get("affiliation_keywords", [])
            if (
                not keywords
                or (not affiliation and (author.h_index or 0) >= 35)
                or any(normalized_text(word) in affiliation for word in keywords if word.strip())
            ):
                matched.append(entry)
        honor, official_url = "", ""
        if len(matched) == 1:
            honor, official_url = matched[0]["honor_title"], matched[0]["official_verification_url"]
        high_metric = (author.h_index or 0) >= 35 or (author.cited_by_count or 0) >= 5000
        if honor or high_metric:
            expected[author.name] = honor, official_url, high_metric
    return expected


def _verification_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (
            parsed.scheme in {"http", "https"}
            and parsed.username is None
            and parsed.port in (None, 80, 443)
            and not re.search(r"[\s\\]", url)
            and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", host)
        ):
            return host
    except ValueError:
        pass
    return ""


def _full_prediction(sample: _Sample, expected: dict) -> _Prediction:
    evidence = sample.evidence_record
    authors = {author.name: author for author in sample.citing_candidate.authors}
    honors = []
    for claim in evidence.notable_authors:
        key = _matching_name(claim.name, authors)
        official, url, metric = expected.get(key, ("", "", False))
        if claim.verification_source_type == "static_fellow_snapshot":
            verified = bool(official and claim.honor_title == official and claim.verification_url == url)
        elif claim.verification_source_type == "official_homepage":
            title = claim.honor_title.strip()
            verified = bool(
                _verification_host(claim.verification_url) and title and not title.startswith("高指标")
            )
        else:
            verified = (
                claim.verification_source_type == "openalex_metric_only"
                and metric
                and claim.honor_title.startswith("高指标")
                and _verification_host(claim.verification_url) in {"openalex.org", "www.semanticscholar.org"}
            )
        author = authors.get(key)
        role_verified = False
        if author is not None:
            count = len(sample.citing_candidate.authors)
            inferred = (
                AuthorRole.sole
                if count == 1
                else AuthorRole.first
                if author.author_position == 1
                else AuthorRole.last
                if author.author_position == count
                else AuthorRole.coauthor
            )
            role_verified = claim.author_role in {author.role_hint, inferred}
        honors.append(
            _Honor(
                key,
                claim.honor_title,
                claim.team_phrasing_required,
                sample.has_fulltext and verified and role_verified,
            )
        )
    quotes = tuple((mention.verbatim_quote, mention.para_idx) for mention in evidence.mentions)
    return _Prediction(evidence.citation_category, quotes, tuple(honors))


def _audit_item(sample: _Sample, config: ScholarConfig, full: _Prediction, expected: dict) -> HumanAuditItem:
    gold, cause, notes = GOLD[sample.evidence_id]
    names = set().union(
        *(_author_match_keys(name) for name in (config.scholar_name_en, *config.core_coauthors))
    )
    overlap = list(
        dict.fromkeys(
            author.name
            for author in sample.citing_candidate.authors
            if _author_match_keys(author.name) & names
        )
    )
    quote_verified = bool(full.quotes) and all(
        _quote_grounded(sample, text, para) for text, para in full.quotes
    )
    authors_verified = expected.keys() <= {claim.name for claim in full.honors} and all(
        claim.verified for claim in full.honors
    )
    if not quote_verified:
        notes += "系统未提供可核原引句。" if not full.quotes else "至少一条引句过短或无法在指定段落逐字核对。"
    elif sample.evidence_id in QUOTE_ANCHOR_MISMATCH:
        quote_verified = False
        notes += "字面可回查但引句未覆盖目标作引用锚点。"
    if not authors_verified:
        notes += "有应核作者漏报，或声望声明缺少可确认的作者、顺位、机构或名录依据。"
    for para, quote in SUPPORT[sample.evidence_id]:
        notes += f"复核第{para}段原文“{quote}”。"
    for fragment in BIBLIOGRAPHY_SUPPORT.get(sample.evidence_id, ()):
        notes += f"参考条目原文“{fragment}”。"
    for fragment in SNIPPET_SUPPORT.get(sample.evidence_id, ()):
        notes += f"索引短句“{fragment}”。"
    if sample._fulltext is not None:
        for para, quote in FULLTEXT_SUPPORT.get(sample.evidence_id, ()):
            notes += f"复核全文第{para}段原文“{quote}”。"
    return HumanAuditItem(
        evidence_id=sample.evidence_id,
        target_work_id=sample.target_work_id,
        citing_work_id=sample.citing_work_id,
        citing_title=sample.evidence_record.citing_title,
        system_category=full.category,
        human_gold_category=gold,
        category_match=full.category == gold,
        is_self_or_core_coauthor=bool(overlap),
        overlapping_authors=overlap,
        quote_verified_in_fulltext=quote_verified,
        notable_author_verified=authors_verified,
        error_cause=cause,
        audit_notes=notes,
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


def _direct_answers(
    llm: LLMClient, works: list[RepresentativeWork], samples: list[_Sample]
) -> _DirectAnswers:
    matches, unmatched = {}, []
    duplicates = invalid = 0
    for work in sorted(works, key=lambda item: item.work_id):
        message = (
            "From your unaided knowledge, list up to ten important or positive forward citations to the named "
            "paper. Return an object with a papers array. Each paper has title, year, citation_category, "
            "verbatim_quote, and notable_authors. Each notable author has name, honor_title and attribution "
            "equal to team or individual. Leave unknown facts blank and avoid guessing. Categories: "
            + ", ".join(category.value for category in C)
            + "."
        )
        reply = llm.chat_json(
            [
                {"role": "system", "content": message},
                {
                    "role": "user",
                    "content": f"{work.title}\nYear: {work.year}\nVenue: {work.venue}\nDOI: {work.doi}",
                },
            ],
            tier="fast",
            temperature=0.0,
        )
        if not isinstance(reply, dict) or not isinstance(reply.get("papers"), list):
            raise ValueError(f"Direct-answer model must return a papers array for {work.work_id}")
        candidates = [sample for sample in samples if sample.target_work_id == work.work_id]
        predictions = {}
        pairs = []
        for row in reply["papers"][:10]:
            if not isinstance(row, dict):
                invalid += 1
                unmatched.append(_Prediction())
                continue
            prediction = _parse_answer(row)
            identity = _answer_identity(row)
            if identity is None:
                invalid += 1
                unmatched.append(prediction)
                continue
            if identity in predictions:
                duplicates += 1
                continue
            predictions[identity] = prediction
            for score, evidence_id in _match_title(*identity, candidates):
                pairs.append((score, identity, evidence_id))
        for _, identity, evidence_id in sorted(pairs, key=lambda pair: -pair[0]):
            if identity in predictions and evidence_id not in matches:
                matches[evidence_id] = predictions.pop(identity)
        unmatched.extend(predictions.values())
    return _DirectAnswers(matches, unmatched, duplicates, invalid)


def _parse_answer(row: dict) -> _Prediction:
    try:
        category = C(row.get("citation_category"))
    except (TypeError, ValueError):
        category = None
    quote = row.get("verbatim_quote")
    quotes = ((quote, None),) if isinstance(quote, str) and quote.strip() else ()
    honors = []
    entries = row.get("notable_authors")
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                title = entry.get("honor_title")
                honors.append(
                    _Honor(
                        entry["name"],
                        title if isinstance(title, str) else "",
                        entry.get("attribution") == "team",
                    )
                )
    return _Prediction(category, quotes, tuple(honors))


def _answer_identity(row: dict) -> tuple[str, int | None] | None:
    title = row.get("title")
    if not isinstance(title, str) or not (title := normalized_text(title)):
        return None
    year = row.get("year")
    if isinstance(year, str) and re.fullmatch(r"[0-9]{4}", year.strip()):
        year = int(year)
    if year in (None, ""):
        return title, None
    if type(year) is not int or not 1950 <= year <= 2035:
        return None
    return title, year


def _match_title(title: str, year: int | None, candidates: list[_Sample]) -> list[tuple[float, str]]:
    scored = []
    title = normalized_text(title)
    for sample in candidates:
        record = sample.evidence_record
        versions = [*record.merged_versions, *sample.citing_candidate.merged_versions]
        years = {record.citing_year, *(v.year for v in versions if v.year is not None)}
        canonical = normalized_text(record.citing_title)
        score = max(
            token_overlap(title, canonical), SequenceMatcher(None, title, canonical, autojunk=False).ratio()
        )
        if year is not None and year not in years:
            if score < 0.90 or abs(year - record.citing_year) > 1:
                continue
        if score >= 0.82:
            scored.append((score, sample.evidence_id))
    return scored


def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _class_counts(
    actual: list[C], predicted: list[C | None], positive: set[C] | frozenset[C]
) -> tuple[int, int, int]:
    tp = sum(a in positive and p in positive for a, p in zip(actual, predicted, strict=True))
    total_actual = sum(a in positive for a in actual)
    total_predicted = sum(p in positive for p in predicted)
    return tp, total_actual, total_predicted


def _f1(counts: tuple[int, int, int]) -> float:
    tp, gold, predicted = counts
    return _rate(2 * tp, gold + predicted)


def _direct_prestige_matches(claim: _Honor, official: str, metric: bool) -> bool:
    if official and claim.title:
        valid_titles = {normalized_text(title) for title in official.split("/")}
        if {normalized_text(title) for title in claim.title.split("/")} <= valid_titles:
            return True
    return metric and normalized_text(claim.title) in {"high metric", "highly cited", "高指标", "高被引"}


def _quote_count(result: _Prediction) -> int:
    return len(result.quotes) or int(result.category not in (None, C.Unknown_No_FullText))


def _score(
    system_id: str,
    samples: list[_Sample],
    audit: dict[str, HumanAuditItem],
    outputs: dict[str, _Prediction],
    expected_honors: dict[str, dict],
    direct_answers: _DirectAnswers | None = None,
) -> AblationSystemMetrics:
    direct = direct_answers is not None
    extras = direct_answers.unmatched if direct_answers else []
    actual, predicted = [], []
    quotes, grounded, prestige_total, prestige_correct, restraint, decisions = 0, 0, 0, 0, 0, 0
    for sample in samples:
        key = sample.evidence_id
        result = outputs.get(key, _Prediction())
        actual.append(audit[key].human_gold_category)
        predicted.append(result.category)
        expected = expected_honors[key]
        claims: dict[str, list[_Honor]] = {}
        for claim in result.honors:
            claims.setdefault(_matching_name(claim.name, expected), []).append(claim)
        prestige_total += len(claims.keys() | expected.keys())
        if direct:
            correct = sum(
                all(
                    _direct_prestige_matches(claim, expected[name][0], expected[name][2])
                    for claim in claims[name]
                )
                for name in claims.keys() & expected.keys()
            )
        else:
            # A verified faculty homepage can establish an honor outside the static snapshot.
            correct = sum(all(claim.verified for claim in group) for group in claims.values())
        prestige_correct += correct
        found = sum(_quote_grounded(sample, text, para) for text, para in result.quotes)
        quotes += _quote_count(result)
        grounded += found
        if key not in outputs:
            continue
        decisions += 1
        positive_claim = result.category in POSITIVE_IMPACT_CATEGORIES
        needs_quote = positive_claim or result.category in {C.Resource_Reuse_Only, C.Negative_Or_Limitation}
        restraint += (
            result.category is not None
            and found == len(result.quotes)
            and (not needs_quote or found > 0)
            and sample.has_fulltext != (result.category == C.Unknown_No_FullText)
            and (not positive_claim or actual[-1] in POSITIVE_IMPACT_CATEGORIES)
            and correct == len(claims)
            and (len(sample.citing_candidate.authors) == 1 or all(claim.team for claim in result.honors))
        )
    quotes += sum(_quote_count(p) for p in extras)
    prestige_total += sum(len({claim.name for claim in p.honors}) for p in extras)
    positive = _class_counts(actual, predicted, POSITIVE_IMPACT_CATEGORIES)
    resource = _class_counts(actual, predicted, {C.Resource_Reuse_Only})
    matches = sum(a == p for a, p in zip(actual, predicted, strict=True))
    evaluated_outputs = decisions + len(extras)
    notes = (
        f"分类命中 {matches}/{len(samples)}，未给有效类别 {predicted.count(None)} 条。"
        f"正向真阳性 {positive[0]}，金标准与预测分母分别为 {positive[1]} 与 {positive[2]}。"
        f"资源真阳性 {resource[0]}，金标准与预测分母分别为 {resource[1]} 与 {resource[2]}。"
        f"原句回查 {grounded}/{quotes}，身份未核实 {len(extras)}/{evaluated_outputs}，"
        f"声望核验 {prestige_correct}/{prestige_total}，克制合规 {restraint}/{evaluated_outputs}。"
    )
    if direct_answers:
        outside_positive = sum(p.category in POSITIVE_IMPACT_CATEGORIES for p in extras)
        notes += (
            f"问答纳入上限内共返回 {evaluated_outputs + direct_answers.duplicates} 条，"
            f"除去重复 {direct_answers.duplicates} 条后，匹配 {len(outputs)} 条，"
            f"未匹配 {len(extras) - direct_answers.invalid} 条，格式无效 {direct_answers.invalid} 条。"
            f"开放式样本外正向主张 {outside_positive} 条，不计入固定样本正向查准率分母。"
        )
        if not evaluated_outputs:
            notes += "模型未返回可评估条目（0/0）。"
    return AblationSystemMetrics(
        system_id=system_id,
        system_label_zh=_LABELS[system_id],
        evaluated_count=len(samples),
        accuracy_7class=_rate(matches, len(samples)),
        macro_f1_7class=sum(_f1(_class_counts(actual, predicted, {category})) for category in C) / len(C),
        positive_precision=_rate(positive[0], positive[2]),
        positive_recall=_rate(positive[0], positive[1]),
        positive_f1=_f1(positive),
        resource_separation_f1=_f1(resource),
        verbatim_quote_grounding_rate=_rate(grounded, quotes),
        hallucinated_or_unverified_rate=_rate(len(extras), evaluated_outputs),
        prestige_verification_accuracy=_rate(prestige_correct, prestige_total),
        restraint_compliance_rate=_rate(restraint, evaluated_outputs),
        notes=notes,
    )


def _summary(audit: HumanAuditDiffResult, result: AblationBenchmarkResult) -> str:
    lines = [
        "# 四篇代表作误差审计与消融对照",
        "",
        (
            f"审计共 {audit.sampled_count} 条，原系统分类一致 {audit.exact_category_matches} 条，"
            f"准确率 {audit.exact_accuracy:.1%}。目标学者或核心合作者重叠 {audit.self_or_coauthor_count} 条。"
        ),
        "",
        "## 对照结果",
        "",
        "| 系统 | 样本数 | 七类准确率 | 七类宏平均调和分 | 正向查准率 | 正向查全率 | 正向调和分 | 资源切分调和分 | 原句回查率 | 文献未核实率 | 声望核验准确率 | 克制合规率 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    metrics = (
        "accuracy_7class",
        "macro_f1_7class",
        "positive_precision",
        "positive_recall",
        "positive_f1",
        "resource_separation_f1",
        "verbatim_quote_grounding_rate",
        "hallucinated_or_unverified_rate",
        "prestige_verification_accuracy",
        "restraint_compliance_rate",
    )
    for row in result.systems:
        values = " | ".join(f"{getattr(row, name):.1%}" for name in metrics)
        lines.append(f"| {row.system_label_zh} | {row.evaluated_count} | {values} |")
    lines += [
        "",
        *(f"- {finding}" for finding in result.key_findings),
        "",
        "## 各组分母",
        "",
        *(f"- {row.system_label_zh}。{row.notes}" for row in result.systems),
        "",
        "## 判分口径",
        "",
        "- 七类统计固定包含七个标签，某类没有可判的正例且未被预测时，该类调和分计零。正向合并方法采用、方法扩展和正向评价。",
        "- 各组统一回查冻结全文，缺少全文文件时仅回查种子选段。有效非未知分类未提供引句时按一次回查失败计，分母为零时指标计零。",
        "- 声望核验依据作者身份、冻结指标、会士名录或已记录的官方主页声明。按样本和作者的应核或被声明项计算，漏报与错报均不计对。高指标不等于会士。",
        "- 克制合规要求全文状态与未知分类对应、引句可回查、声望声明可核实、合著者按团队归因且无正向过判。正向、资源和局限主张必须有引句。未匹配输出记不合规。",
        "- 直接问答只收到代表作信息。缺席或类别无效在固定样本分母中不计正确，与明确预测未知类别区分。",
        "- 直接问答按代表作内的规范化标题与年份去重，再按相似度降序一对一匹配。未核实率为未匹配与格式无效条目占去重后输出的比例。样本外正向主张单列于各组分母，无法由本样本核实。",
        "- 其他系统使用已有施引候选，文献身份和正文可用性分别计量。原句回查只核对字面文本，目标文献归属由逐条复核核定。",
        "- 独立第三方一行改变了评测样本，分数差异不能单独归因于系统改进。",
        "",
        "## 误差与边界归类",
        "",
        "| 复核归因 | 样本数 |",
        "|---|---:|",
    ]
    lines.extend(f"| {_CAUSES[cause]} | {audit.error_breakdown.get(cause.value, 0)} |" for cause in E)
    lines += ["", "## 典型案例", ""]
    by_id = {item.evidence_id: item for item in audit.items}
    for case_id in audit.spotlight_cases:
        item = by_id[case_id]
        paragraphs = "、".join(str(index) for index in dict.fromkeys(index for index, _ in SUPPORT[case_id]))
        lines.append(
            f"- `{case_id}` 原判{_CATEGORIES[item.system_category]}，复核为"
            f"{_CATEGORIES[item.human_gold_category]}。{GOLD[case_id][2]}依据第{paragraphs}段。"
        )
    return "\n".join(lines) + "\n"


def run_audit_and_ablation(
    config: ScholarConfig,
    sample_seed_path: Path,
    frozen_run_dir: Path,
    out_dir: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> dict[str, Path]:
    """Use the CLI-provided shared LLM client and its cache for four model calls."""
    if isinstance(llm, LLMClient) and llm.cache is not cache:
        raise ValueError("The audit language model must use the supplied cache")
    names = ("human_audit_diff", "ablation_metrics", "ablation_summary")
    paths = {name: out_dir / f"{name}.{'md' if name.endswith('summary') else 'json'}" for name in names}
    protected = (
        frozen_run_dir.resolve(),
        (_ROOT / "runs/final_raw").resolve(),
        (_ROOT / "runs/mvp_stage1_raw").resolve(),
    )
    if any(out_dir.resolve().is_relative_to(directory) for directory in protected) or any(
        path.resolve().parent != out_dir.resolve() or path.is_symlink() for path in paths.values()
    ):
        raise ValueError("Audit output must not overwrite a frozen run or follow output symlinks")
    seed = _load_seed(sample_seed_path, frozen_run_dir, config)
    fellows = json.loads((_ROOT / "data/fellows_snapshot_seed.json").read_text(encoding="utf-8"))["scholars"]
    authors = {sample.evidence_id: _verified_authors(sample, fellows) for sample in seed.samples}
    full = {
        sample.evidence_id: _full_prediction(sample, authors[sample.evidence_id]) for sample in seed.samples
    }
    items = [
        _audit_item(sample, config, full[sample.evidence_id], authors[sample.evidence_id])
        for sample in seed.samples
    ]
    by_id = {item.evidence_id: item for item in items}
    count = sum(item.category_match for item in items)
    audit = _ScholarAudit(
        scholar_name_en=config.scholar_name_en,
        source_run_id=seed.source_run_id,
        sampled_count=len(items),
        exact_category_matches=count,
        exact_accuracy=_rate(count, len(items)),
        self_or_coauthor_count=sum(item.is_self_or_core_coauthor for item in items),
        spotlight_cases=list(SPOTLIGHT),
        error_breakdown=dict(Counter(item.error_cause.value for item in items)),
        items=items,
    )
    direct = _direct_answers(llm, seed.works, seed.samples)
    snippets = {sample.evidence_id: _snippet_prediction(sample.citing_candidate) for sample in seed.samples}
    third_party = [
        sample for sample in seed.samples if not by_id[sample.evidence_id].is_self_or_core_coauthor
    ]
    systems = [
        _score("direct_llm_qa", seed.samples, by_id, direct.matched, authors, direct),
        _score("s2_snippet_only", seed.samples, by_id, snippets, authors),
        _score("citeprobe_full", seed.samples, by_id, full, authors),
        _score("citeprobe_full_third_party", third_party, by_id, full, authors),
    ]
    _, snippet_score, full_score, third_score = systems
    result = _ScholarBenchmark(
        scholar_name_en=config.scholar_name_en,
        benchmark_sample_size=len(items),
        systems=systems,
        key_findings=[
            "本次统一回查冻结全文。" if seed.samples[0]._fulltext is not None else "本次仅回查冻结种子选段。",
            f"直接问答匹配冻结样本 {len(direct.matched)} 篇，分类评分使用全部 {len(seed.samples)} 个样本。",
            (
                f"完整系统与短句基线的正向查准率分别为 {full_score.positive_precision:.1%} 和 "
                f"{snippet_score.positive_precision:.1%}，资源切分调和分分别为 {full_score.resource_separation_f1:.1%} "
                f"和 {snippet_score.resource_separation_f1:.1%}。"
            ),
            f"独立第三方口径剩余 {len(third_party)} 条，七类准确率 {third_score.accuracy_7class:.1%}。",
        ],
    )
    write_json_model(paths["human_audit_diff"], audit)
    write_json_model(paths["ablation_metrics"], result)
    paths["ablation_summary"].write_text(_summary(audit, result), encoding="utf-8")
    return paths
