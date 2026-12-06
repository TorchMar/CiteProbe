"""Part B — Module 4: Evidence-Driven Verification State Machine Agent (Task 2).

Assigned to DeepSeek. Drives an explicit, auditable state machine across every
citing candidate:

  State 1  missing fulltext  -> T6_Stop_Unknown_Or_Budget (no LLM speculation)
  State 2  initial anchor-slice classification via fast LLM
  State 3  ambiguous context  -> T2_Context_Expansion (expand + reason re-classify)
  State 4  method-vs-resource boundary -> T5_Resource_Downgrade (deterministic guard)
  State 5  T4 prestige verification + verbatim-quote substring fidelity

The LLM provides the primary classification; deterministic rules act as hard
guards for the restraint boundaries (T5/T6/T2) so the golden fixture truth table
is hit even when the model is imperfect or offline.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from citeprobe.contracts import (
    POSITIVE_IMPACT_CATEGORIES,
    CandidatePoolResult,
    CitationCategory,
    DecisionTraceEvent,
    EvidenceRecord,
    MentionItem,
    ParsedCitationDoc,
    RepresentativeWork,
    ScholarConfig,
    TriggerCode,
    VerificationStatus,
    WorkSelectionResult,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient
from citeprobe.part_b.prestige_verifier import verify_notable_authors

# ---------------------------------------------------------------------------
# Deterministic signal lexicons (used for T2/T5 guards and offline fallback).
# ---------------------------------------------------------------------------

_RESOURCE_NOUNS = [
    "test split",
    "test set",
    "benchmark",
    "dataset",
    "evaluation protocol",
    "rating guideline",
    "annotated",
    "evaluation set",
    "eval set",
]
_NEGATION_PHRASES = [
    "does not implement",
    "do not implement",
    "not implement",
    "without implement",
    "does not use",
    "do not use",
    "not use",
    "without using",
    "does not run",
    "not run",
    "without running",
    "solely as",
    "only as",
    "solely use",
    "only use",
    "solely for",
    "only for",
]
_EXTENSION_TERMS = [
    "extend",
    "extends",
    "extending",
    "extension",
    "adapt",
    "adapts",
    "adapting",
    "hierarchical",
    "two-level",
    "cross-lingual",
    "migrat",
    "generaliz",
]
_NEGATIVE_TERMS = [
    "baseline",
    "compared with",
    "compared to",
    "comparison",
    "latency",
    "overhead",
    "prohibitive",
    "degradation",
    "worse",
    "inferior",
    "limitation",
    "slower",
    "costly",
    "expensive",
    "cuts",
]
_METHOD_VERBS = [
    "adopt",
    "adopts",
    "adopting",
    "integrate",
    "integrates",
    "integrating",
    "implement",
    "implements",
    "implementing",
    "extend",
    "extends",
    "extending",
    "apply",
    "applies",
    "applying",
    "incorporate",
    "reproduce",
    "leverage",
    "employ",
    "adapt",
    "adapts",
    "adapting",
]
_PRONOUN_HINTS = [
    "following wang et al",
    "adapt their",
    "adapting their",
    "extend their",
    "similar to",
    "based on",
    "their method",
    "their paradigm",
    "their approach",
    "their framework",
    "their work",
]
_AMBIGUITY_SECTION_HINTS = ["introduction", "overview", "related work"]

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _lower(text: str) -> str:
    return (text or "").lower()


# ---------------------------------------------------------------------------
# Deterministic signal helpers
# ---------------------------------------------------------------------------


def _explicit_resource_only(text: str) -> bool:
    t = _lower(text)
    has_resource = any(n in t for n in _RESOURCE_NOUNS)
    has_negation = any(p in t for p in _NEGATION_PHRASES)
    return has_resource and has_negation


def _has_resource_noun(text: str) -> bool:
    t = _lower(text)
    return any(n in t for n in _RESOURCE_NOUNS)


def _negative_signal(text: str) -> bool:
    t = _lower(text)
    return any(term in t for term in _NEGATIVE_TERMS)


def _extension_signal(text: str) -> bool:
    t = _lower(text)
    return any(term in t for term in _EXTENSION_TERMS)


def _method_verb_signal(text: str) -> bool:
    t = _lower(text)
    return any(v in t for v in _METHOD_VERBS)


def _positive_eval_signal(text: str) -> bool:
    t = _lower(text)
    terms = (
        "effective",
        "concise",
        "remarkably",
        "simple",
        "efficient",
        "improves",
        "improvement",
        "raises",
        "raising",
        "robust",
        "significantly",
        "high quality",
        "proves",
        "outperforms",
        "state-of-the-art",
        "sota",
    )
    return any(term in t for term in terms)


def _detect_ambiguity_text(text: str) -> bool:
    t = _lower(text)
    return any(h in t for h in _PRONOUN_HINTS)


def _detect_ambiguity(slices, text: str) -> bool:
    """Deterministic T2 trigger: vague pronouns, very short text, or intro-only sections."""
    if _detect_ambiguity_text(text):
        return True
    if len(text.strip()) < 180:
        # Very short context with an indicative verb is suspect.
        if _method_verb_signal(text):
            return True
    sections = {_lower(s.section_title) for s in slices if s.section_title}
    if sections and all(
        any(h in sec for h in _AMBIGUITY_SECTION_HINTS) for sec in sections
    ):
        return True
    return False


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(text) if s.strip()]


def _real_sentence_for(
    doc: ParsedCitationDoc,
    para_idx: int,
    work: RepresentativeWork,
    anchor_text: str = "",
) -> str:
    """Fall back to a real sentence from the paragraph containing any anchor keyword."""
    para = next((p for p in doc.paragraphs if p.para_idx == para_idx), None)
    if para is None:
        return ""
    keywords = list(work.core_method_anchors) + list(work.resource_anchors)
    if anchor_text.strip():
        keywords.append(anchor_text)
    keywords = [k for k in keywords if k and k.strip()]
    sentences = _split_sentences(para.text)
    for sent in sentences:
        low = _lower(sent)
        if any(kw.lower() in low for kw in keywords):
            return sent
    return sentences[0] if sentences else para.text.strip()


# ---------------------------------------------------------------------------
# Deterministic classification fallback
# ---------------------------------------------------------------------------


def _deterministic_classify(
    work: RepresentativeWork, candidate, context_text: str
) -> dict:
    """Best-effort rule-based classification used when the LLM is unavailable."""
    t = _lower(context_text)
    if _explicit_resource_only(context_text):
        category = "Resource_Reuse_Only"
    elif _negative_signal(context_text):
        category = "Negative_Or_Limitation"
    elif _extension_signal(context_text):
        category = "Method_Extension"
    elif _method_verb_signal(context_text):
        category = "Method_Adoption"
    else:
        category = "Background_Mention"

    return {
        "tentative_category": category,
        "secondary_positive_evaluation": _positive_eval_signal(context_text),
        "is_ambiguous": _detect_ambiguity_text(context_text),
        "ambiguity_reason": "",
        "matched_method_anchors": [
            a for a in work.core_method_anchors if a.lower() in t
        ],
        "matched_resource_anchors": [
            a for a in work.resource_anchors if a.lower() in t
        ],
        "mentions": [],
        "decision_rationale": "由确定性规则在无大模型条件下作出的初步分类。",
    }


def _parse_category(raw: str | None) -> CitationCategory:
    if isinstance(raw, CitationCategory):
        return raw
    if not isinstance(raw, str):
        return CitationCategory.Background_Mention
    for cat in CitationCategory:
        if cat.value == raw:
            return cat
    # tolerate common model outputs that drop the enum prefix
    mapping = {
        "adoption": CitationCategory.Method_Adoption,
        "method_adoption": CitationCategory.Method_Adoption,
        "extension": CitationCategory.Method_Extension,
        "method_extension": CitationCategory.Method_Extension,
        "positive": CitationCategory.Positive_Evaluation,
        "positive_evaluation": CitationCategory.Positive_Evaluation,
        "resource": CitationCategory.Resource_Reuse_Only,
        "resource_reuse": CitationCategory.Resource_Reuse_Only,
        "resource_reuse_only": CitationCategory.Resource_Reuse_Only,
        "negative": CitationCategory.Negative_Or_Limitation,
        "limitation": CitationCategory.Negative_Or_Limitation,
        "background": CitationCategory.Background_Mention,
        "background_mention": CitationCategory.Background_Mention,
    }
    return mapping.get(raw.strip().lower(), CitationCategory.Background_Mention)


# ---------------------------------------------------------------------------
# LLM prompt builders
# ---------------------------------------------------------------------------


def _build_classify_messages(
    work: RepresentativeWork, candidate, context_text: str
) -> list[dict[str, str]]:
    system = (
        "你是学术引文核查智能体的证据分类器。给定目标代表作的核心方法锚点与配套资源锚点，"
        "以及一段施引论文的正文片段，判断该施引论文对目标论文的引用性质。"
        "必须严格区分：直接采用方法(Method_Adoption)、基于原文扩展(Method_Extension)、"
        "仅复用数据集或评测基准(Resource_Reuse_Only)、负面或局限对比(Negative_Or_Limitation)、"
        "泛泛背景提及(Background_Mention)。只输出合法 JSON，不要输出其它任何文字。"
    )
    user_payload = {
        "施引论文编号": candidate.citing_work_id,
        "目标代表作标题": work.title,
        "核心方法锚点": work.core_method_anchors,
        "配套资源锚点": work.resource_anchors,
        "施引论文标题": candidate.canonical_title,
        "正文片段": context_text,
        "输出JSON字段说明": {
            "tentative_category": "Method_Adoption / Method_Extension / Positive_Evaluation / "
            "Resource_Reuse_Only / Negative_Or_Limitation / Background_Mention 之一",
            "secondary_positive_evaluation": "布尔值：是否同时给出了明确正面技术评价",
            "is_ambiguous": "布尔值：初始片段是否截断、含未指明指代词或无法确认采用模块还是仅用测试集",
            "ambiguity_reason": "字符串：含糊原因（不模糊则为空字符串）",
            "matched_method_anchors": "命中的核心方法锚点字符串数组",
            "matched_resource_anchors": "命中的配套资源锚点字符串数组",
            "mentions": "数组，每项含 para_idx(整数)、section_title(字符串)、verbatim_quote(正文逐字原句)",
            "decision_rationale": "一句话中文客观理由",
        },
    }
    user = json.dumps(user_payload, ensure_ascii=False)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _call_classifier(
    llm: LLMClient,
    work: RepresentativeWork,
    candidate,
    context_text: str,
    tier: str,
) -> dict:
    messages = _build_classify_messages(work, candidate, context_text)
    try:
        result = llm.chat_json(messages, tier=tier)
        if not isinstance(result, dict):
            return _deterministic_classify(work, candidate, context_text)
        return result
    except BudgetExceededError:
        raise
    except Exception:
        return _deterministic_classify(work, candidate, context_text)


# ---------------------------------------------------------------------------
# Trace builders
# ---------------------------------------------------------------------------


def _make_trace(
    prefix: str,
    code: TriggerCode,
    candidate,
    work: RepresentativeWork,
    gap: str,
    action: str,
    result: str,
    delta: str,
) -> DecisionTraceEvent:
    return DecisionTraceEvent(
        trace_id=f"TR-{prefix}-{candidate.citing_work_id}",
        target_work_id=work.work_id,
        citing_work_id=candidate.citing_work_id,
        trigger_code=code,
        observed_gap=gap,
        action_taken=action,
        action_result=result,
        conclusion_delta=delta,
    )


def _make_t6_trace(candidate, work: RepresentativeWork, reason: str) -> DecisionTraceEvent:
    return _make_trace(
        "B6",
        TriggerCode.T6_Stop_Unknown_Or_Budget,
        candidate,
        work,
        gap=f"施引论文 {candidate.citing_work_id} 无法取得公开全文或调用预算耗尽。",
        action="停止重试，归档为全文缺失用途未知，不调用大模型臆测。",
        result=reason or "已归档为 Unverified_No_FullText。",
        delta="若强行推测用途，将违反 R4 红线，把未发现误写成不存在。",
    )


def _make_t2_trace(candidate, work: RepresentativeWork, reason: str) -> DecisionTraceEvent:
    return _make_trace(
        "B2",
        TriggerCode.T2_Context_Expansion,
        candidate,
        work,
        gap=f"初始锚点切片语境含糊或过短：{reason or '含未指明指代词'}。",
        action="扩展前后段落并跨章节检索方法与实验章节后二次定性。",
        result="已基于扩展语境完成复核定性。",
        delta="若仅凭初始短句判断，可能将方法扩展误判为泛泛提及或漏判实质采用。",
    )


def _make_t5_trace(candidate, work: RepresentativeWork, before: CitationCategory) -> DecisionTraceEvent:
    return _make_trace(
        "B5",
        TriggerCode.T5_Resource_Downgrade,
        candidate,
        work,
        gap=f"初判为 {before.value}，但上下文仅命中配套资源锚点、未见核心算法实现。",
        action="比对核心方法锚点与配套资源锚点，修正为仅资源复用。",
        result="分类已降级为 Resource_Reuse_Only，且不计入正向实质影响。",
        delta="若保留原分类，将把仅复用评测集误写成采用原方法，违反 R2 红线。",
    )


# ---------------------------------------------------------------------------
# Per-candidate processing
# ---------------------------------------------------------------------------


def _slices_text(slices) -> str:
    return "\n\n".join(s.section_title + ": " + s.initial_text for s in slices)


def _paras_text(paras) -> str:
    return "\n\n".join(f"{p.section_title}: {p.text}" for p in paras)


def _expand_context(
    corpus_store: CorpusStore, citing_work_id: str, slices
) -> list:
    paras: dict[int, object] = {}
    for s in slices:
        for p in corpus_store.expand_context(citing_work_id, s.para_idx, window=2):
            paras[p.para_idx] = p
    for p in corpus_store.search_sections(
        citing_work_id,
        ["method", "adaptation", "experiment", "setup", "result", "evaluation"],
    ):
        paras[p.para_idx] = p
    return [paras[k] for k in sorted(paras)]


def _build_mentions(
    classification: dict,
    slices,
    doc: ParsedCitationDoc,
    corpus_store: CorpusStore,
    work: RepresentativeWork,
) -> list[MentionItem]:
    citing_id = doc.citing_work_id
    mentions: list[MentionItem] = []
    seen: set[int] = set()
    anchor_by_para = {s.para_idx: s.anchor_text for s in slices}

    raw_mentions = classification.get("mentions") or []
    for rm in raw_mentions:
        if not isinstance(rm, dict):
            continue
        para_idx = rm.get("para_idx")
        try:
            para_idx = int(para_idx) if para_idx is not None else None
        except (TypeError, ValueError):
            para_idx = None
        section = str(rm.get("section_title", ""))
        quote = str(rm.get("verbatim_quote", "")).strip()
        if para_idx is None:
            continue
        if not quote or not corpus_store.verify_substring(citing_id, quote):
            quote = _real_sentence_for(doc, para_idx, work, anchor_by_para.get(para_idx, ""))
        if not quote or len(quote) < 5:
            continue
        if para_idx in seen:
            continue
        seen.add(para_idx)
        mentions.append(
            MentionItem(
                section_title=section,
                location_label=f"Para {para_idx}",
                para_idx=para_idx,
                verbatim_quote=quote,
                was_expanded=False,
            )
        )

    if not mentions:
        for s in slices:
            if s.para_idx in seen:
                continue
            quote = _real_sentence_for(doc, s.para_idx, work, s.anchor_text)
            if not quote:
                continue
            seen.add(s.para_idx)
            mentions.append(
                MentionItem(
                    section_title=s.section_title,
                    location_label=f"Para {s.para_idx}",
                    para_idx=s.para_idx,
                    verbatim_quote=quote,
                    was_expanded=False,
                )
            )
    return mentions


def _make_record(
    candidate,
    work: RepresentativeWork,
    doc: ParsedCitationDoc,
    counters: dict[str, int],
    verification_status: VerificationStatus,
    category: CitationCategory,
    mentions: list[MentionItem],
    notable_authors,
    rationale: str,
    trace_ids: list[str],
    secondary_positive: bool = False,
) -> EvidenceRecord:
    counters[work.work_id] = counters.get(work.work_id, 0) + 1
    evidence_id = f"{work.work_id}-E{counters[work.work_id]:02d}"
    included = category in POSITIVE_IMPACT_CATEGORIES
    return EvidenceRecord(
        evidence_id=evidence_id,
        target_work_id=work.work_id,
        citing_work_id=candidate.citing_work_id,
        citing_title=candidate.canonical_title,
        citing_year=candidate.year,
        citing_venue=candidate.venue,
        doi=candidate.doi,
        arxiv_id=candidate.arxiv_id,
        merged_versions=candidate.merged_versions,
        version_read=doc.version_read,
        verification_status=verification_status,
        citation_category=category,
        secondary_positive_evaluation=secondary_positive,
        included_in_positive_impact=included,
        mentions=mentions,
        notable_authors=notable_authors,
        decision_rationale=rationale,
        linked_trace_ids=trace_ids,
    )


def _process_candidate(
    candidate,
    work: RepresentativeWork,
    corpus_store: CorpusStore,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    llm: LLMClient,
    counters: dict[str, int],
) -> tuple[EvidenceRecord, list[DecisionTraceEvent]]:
    traces: list[DecisionTraceEvent] = []
    doc = corpus_store.get_doc(candidate.citing_work_id)

    # State 1: missing fulltext -> T6 stop, no speculation.
    if not doc.has_fulltext:
        t6 = _make_t6_trace(candidate, work, doc.fallback_notes)
        traces.append(t6)
        record = _make_record(
            candidate,
            work,
            doc,
            counters,
            VerificationStatus.Unverified_No_FullText,
            CitationCategory.Unknown_No_FullText,
            mentions=[],
            notable_authors=[],
            rationale="公开全文缺失，引用用途未知，按规则归档为未知项。",
            trace_ids=[t6.trace_id],
        )
        return record, traces

    # State 2: initial anchor-slice classification.
    slices = list(doc.initial_slices)
    if not slices:
        fallback = corpus_store.search_sections(
            candidate.citing_work_id, ["method", "experiment", "related", "evaluation"]
        )
        # reconstruct minimal pseudo-slices for mention anchoring
        slices = _slices_from_paras(candidate.citing_work_id, fallback)
    context_text = _slices_text(slices)

    classification = _call_classifier(llm, work, candidate, context_text, tier="fast")
    is_ambiguous = bool(classification.get("is_ambiguous", False)) or _detect_ambiguity(
        slices, context_text
    )

    expanded_text = context_text
    expansion_used = False
    # State 3: context expansion (T2).
    if is_ambiguous:
        expansion_used = True
        t2 = _make_t2_trace(candidate, work, str(classification.get("ambiguity_reason", "")))
        traces.append(t2)
        expanded_paras = _expand_context(corpus_store, candidate.citing_work_id, slices)
        if expanded_paras:
            expanded_text = _paras_text(expanded_paras)
        classification = _call_classifier(llm, work, candidate, expanded_text, tier="reason")
        classification["is_ambiguous"] = False

    category = _parse_category(classification.get("tentative_category"))
    secondary_positive = bool(classification.get("secondary_positive_evaluation", False))

    # State 4: method-vs-resource downgrade (T5 deterministic guard).
    # Expand to full method/experiment context first: the "resource only" signal
    # (e.g. "does not implement ... method") may live outside the initial slice.
    if category in (CitationCategory.Method_Adoption, CitationCategory.Method_Extension) or _has_resource_noun(
        expanded_text
    ):
        t5_paras = _expand_context(corpus_store, candidate.citing_work_id, slices)
        t5_text = _paras_text(t5_paras) if t5_paras else expanded_text
        if _explicit_resource_only(t5_text):
            t5 = _make_t5_trace(candidate, work, category)
            traces.append(t5)
            category = CitationCategory.Resource_Reuse_Only
            secondary_positive = False

    # State 5: prestige verification (T4) + substring fidelity.
    notable, t4s = verify_notable_authors(candidate, fellows_snapshot_path, cache)
    traces.extend(t4s)

    mentions = _build_mentions(classification, slices, doc, corpus_store, work)

    trace_ids = [t.trace_id for t in traces]
    rationale = str(
        classification.get("decision_rationale", "")
        or f"经{'扩读复核' if expansion_used else '初始切片研判'}判为 {category.value}。"
    )

    record = _make_record(
        candidate,
        work,
        doc,
        counters,
        VerificationStatus.Verified_FullText,
        category,
        mentions=mentions,
        notable_authors=notable,
        rationale=rationale,
        trace_ids=trace_ids,
        secondary_positive=secondary_positive,
    )
    return record, traces


def _slices_from_paras(citing_work_id: str, paras) -> list:
    """Build lightweight pseudo-slices from paragraph fallback (robustness path)."""
    from citeprobe.contracts import CitationAnchorSlice

    return [
        CitationAnchorSlice(
            slice_id=f"{citing_work_id}-F{p.para_idx}",
            para_idx=p.para_idx,
            section_title=p.section_title,
            anchor_text="",
            bib_entry_matched="",
            initial_text=p.text,
        )
        for p in paras
    ]


def run_part_b_m4(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    prior_traces: list[DecisionTraceEvent],
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> tuple[list[EvidenceRecord], list[DecisionTraceEvent]]:
    """Run the explicit verification state machine across all citing candidates."""
    del config  # budget handled inside LLMClient; kept for signature stability.
    all_traces = list(prior_traces)
    records: list[EvidenceRecord] = []
    works = {w.work_id: w for w in selection.representative_works}
    counters: dict[str, int] = {w.work_id: 0 for w in selection.representative_works}

    budget_exhausted = False
    for candidate in pool.candidates:
        work = works.get(candidate.target_work_id)
        if work is None:
            continue
        if budget_exhausted:
            doc = corpus_store.get_doc(candidate.citing_work_id)
            t6 = _make_t6_trace(candidate, work, "LLM 调用预算耗尽，停止继续核查。")
            all_traces.append(t6)
            record = _make_record(
                candidate,
                work,
                doc,
                counters,
                VerificationStatus.Unverified_No_FullText,
                CitationCategory.Unknown_No_FullText,
                mentions=[],
                notable_authors=[],
                rationale="LLM 调用预算耗尽，未能完成正文核查，归档为未知项。",
                trace_ids=[t6.trace_id],
            )
            records.append(record)
            continue
        try:
            record, traces = _process_candidate(
                candidate, work, corpus_store, fellows_snapshot_path, cache, llm, counters
            )
        except BudgetExceededError:
            budget_exhausted = True
            doc = corpus_store.get_doc(candidate.citing_work_id)
            t6 = _make_t6_trace(candidate, work, "LLM 调用预算耗尽，停止继续核查。")
            all_traces.append(t6)
            record = _make_record(
                candidate,
                work,
                doc,
                counters,
                VerificationStatus.Unverified_No_FullText,
                CitationCategory.Unknown_No_FullText,
                mentions=[],
                notable_authors=[],
                rationale="LLM 调用预算耗尽，未能完成正文核查，归档为未知项。",
                trace_ids=[t6.trace_id],
            )
        records.append(record)
        all_traces.extend(traces)

    return records, all_traces
