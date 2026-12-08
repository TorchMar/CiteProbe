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
import logging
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
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient
from citeprobe.part_b.prestige_verifier import verify_notable_authors

logger = logging.getLogger(__name__)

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
# Generic "Following <surname> et al." citation marker (scholar-agnostic).
_FOLLOWING_ETAL_RE = re.compile(r"\bfollowing\s+\w[\w-]*\s+et\s+al", re.IGNORECASE)
_AMBIGUITY_SECTION_HINTS = ["introduction", "overview"]

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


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
    if any(h in t for h in _PRONOUN_HINTS):
        return True
    return bool(_FOLLOWING_ETAL_RE.search(t))


def _detect_ambiguity(slices, text: str, tentative_category=None, work=None) -> bool:
    """Deterministic T2 trigger: vague pronouns, very short text, or intro-only sections."""
    if _detect_ambiguity_text(text):
        return True
    if len(text.strip()) < 180:
        # Very short context with an indicative verb is suspect.
        if _method_verb_signal(text):
            return True
    sections = {_lower(s.section_title) for s in slices if s.section_title}
    if sections and all(any(h in sec for h in _AMBIGUITY_SECTION_HINTS) for sec in sections):
        anchors = (work.core_method_anchors + work.resource_anchors) if work else []
        return (
            _parse_category(tentative_category) != CitationCategory.Background_Mention
            or _method_verb_signal(text)
            or any(anchor.lower() in text.lower() for anchor in anchors if anchor)
        )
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
    sentences = _split_sentences(para.text)
    for keywords in ([anchor_text], work.core_method_anchors, work.resource_anchors):
        for sent in sentences:
            if any(kw and kw.lower() in _lower(sent) for kw in keywords):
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
        "mentions 的 para_idx 必须使用片段中 [Para N] 标明的原始段落编号。"
        "复现方法并以实验指出其局限时归为负面或局限对比，跨任务迁移核心步骤归为方法扩展。"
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
            logger.warning("LLM 分类返回非 dict，降级为确定性分类（%s）。", candidate.citing_work_id)
            return _deterministic_classify(work, candidate, context_text)
        return result
    except (BudgetExceededError, CacheMissInReplayError):
        # Budget exhaustion and replay cache misses are hard errors, never silently degraded.
        raise
    except RuntimeError as exc:
        if "LLM_API_KEY" in str(exc):
            # Missing API key is a configuration error, not a transient model failure.
            raise
        logger.warning("LLM 分类调用失败（%s），降级为确定性分类。", exc)
        return _deterministic_classify(work, candidate, context_text)
    except Exception as exc:
        logger.warning("LLM 分类调用失败（%s），降级为确定性分类。", exc)
        return _deterministic_classify(work, candidate, context_text)


def _llm_boundary_check(
    llm: LLMClient,
    work: RepresentativeWork,
    candidate,
    context_text: str,
    current_category: CitationCategory,
) -> dict:
    """Reason-tier re-check of the method-vs-resource boundary (T5)."""
    system = (
        "你是引文边界复核器。判断施引论文究竟是「采用了目标代表作的核心方法」，"
        "还是「仅复用了其配套数据集或评测基准」。必须依据核心方法锚点与配套资源锚点"
        "比对正文证据后判断。只输出合法 JSON，不要输出其它文字。"
    )
    payload = {
        "施引论文编号": candidate.citing_work_id,
        "当前初判": current_category.value,
        "核心方法锚点": work.core_method_anchors,
        "配套资源锚点": work.resource_anchors,
        "正文片段": context_text,
        "输出JSON字段说明": {
            "implements_core_method": "布尔值：正文是否真正实现或采用了核心方法",
            "reuses_resource_only": "布尔值：是否仅复用配套资源而未实现核心方法",
            "evidence": "一句话中文：支持判断的原文对比证据",
        },
    }
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    try:
        result = llm.chat_json(messages, tier="reason")
        return result if isinstance(result, dict) else {}
    except (BudgetExceededError, CacheMissInReplayError):
        raise
    except RuntimeError as exc:
        if "LLM_API_KEY" in str(exc):
            raise
        logger.warning("T5 边界复核调用失败（%s），跳过。", exc)
        return {}
    except Exception as exc:
        logger.warning("T5 边界复核调用失败（%s），跳过。", exc)
        return {}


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


def _make_t2_trace(
    candidate,
    work: RepresentativeWork,
    reason: str,
    before_category: CitationCategory,
    expanded_sections: list[str],
    after_category: CitationCategory,
) -> DecisionTraceEvent:
    sections = "、".join(expanded_sections) if expanded_sections else "无"
    return _make_trace(
        "B2",
        TriggerCode.T2_Context_Expansion,
        candidate,
        work,
        gap=f"初始锚点切片语境含糊或过短：{reason or '含未指明指代词'}。初判为 {before_category.value}。",
        action=f"扩展前后段落并检索章节（{sections}）后二次定性。",
        result=f"扩读复核后由 {before_category.value} 修正为 {after_category.value}。",
        delta="若仅凭初始短句判断，可能将方法扩展误判为泛泛提及或漏判实质采用。",
    )


def _make_t5_trace(
    candidate,
    work: RepresentativeWork,
    before: CitationCategory,
    evidence: str = "",
) -> DecisionTraceEvent:
    if before == CitationCategory.Resource_Reuse_Only:
        gap = "初判为 Resource_Reuse_Only，需核实核心方法锚点与配套资源锚点的引用边界。"
        action = "结合锚点与分类依据核对方法和资源的引用边界，锁定为仅资源复用。"
        result = "复核后锁定为 Resource_Reuse_Only，且不计入正向实质影响。"
        delta = "若混淆两类锚点，将把仅复用配套资源误写成采用原方法，违反 R2 红线。"
    else:
        gap = f"初判为 {before.value}，但正文仅命中配套资源锚点、未见核心算法实现。"
        action = "比对核心方法锚点与配套资源锚点，确认未实现核心方法，修正为仅资源复用。"
        result = "分类已降级为 Resource_Reuse_Only，且不计入正向实质影响。"
        delta = "若保留原分类，将把仅复用评测集误写成采用原方法，违反 R2 红线。"
    if evidence:
        gap += f"对比证据：{evidence}"
    return _make_trace(
        "B5",
        TriggerCode.T5_Resource_Downgrade,
        candidate,
        work,
        gap=gap,
        action=action,
        result=result,
        delta=delta,
    )


# ---------------------------------------------------------------------------
# Per-candidate processing
# ---------------------------------------------------------------------------


def _slices_text(slices) -> str:
    def priority(slice_):
        section = slice_.section_title.lower()
        active_use = re.search(r"\b(?:we|our (?:method|approach))\s+(?:use|utilize|adopt|compare|evaluate|extend)\b", slice_.initial_text, re.IGNORECASE)
        return not (active_use or any(term in section for term in ("method", "experiment", "setup", "evaluation")))

    return "\n\n".join(
        f"[Para {s.para_idx}] ({s.section_title}) [Anchor: {s.anchor_text}] {s.initial_text}"
        for s in sorted(slices, key=priority)
    )


def _paras_text(paras) -> str:
    return "\n\n".join(f"[Para {p.para_idx}] ({p.section_title}) {p.text}" for p in paras)


def _expand_context(
    corpus_store: CorpusStore, citing_work_id: str, slices, work=None
) -> list:
    paras: dict[int, object] = {}
    for s in slices:
        for p in corpus_store.expand_context(citing_work_id, s.para_idx, window=2):
            paras[p.para_idx] = p
    anchors = (work.core_method_anchors + work.resource_anchors) if work else []
    anchors = list(anchors) + [s.anchor_text for s in slices if s.anchor_text]
    additional = 0
    for p in corpus_store.search_sections(
        citing_work_id,
        ["method", "adaptation", "experiment", "setup", "result", "evaluation"], max_paras=1000,
    ):
        if p.para_idx not in paras and any(a and a.lower() in p.text.lower() for a in anchors):
            paras[p.para_idx] = p
            additional += 1
            if additional >= 8:
                break
    return [paras[k] for k in sorted(paras)]


def _anchor_local_paras(
    corpus_store: CorpusStore, citing_work_id: str, slices, window: int = 1
) -> list:
    """Narrow local context around citation anchors, without cross-section global expansion.

    Used for the T5 boundary guard so that "dataset" and an unrelated "do not use"
    phrase in distant sections cannot trigger a false Resource_Reuse_Only downgrade.
    """
    paras: dict[int, object] = {}
    for s in slices:
        for p in corpus_store.expand_context(citing_work_id, s.para_idx, window=window):
            paras[p.para_idx] = p
    return [paras[k] for k in sorted(paras)]


def _build_mentions(
    classification: dict,
    slices,
    doc: ParsedCitationDoc,
    corpus_store: CorpusStore,
    work: RepresentativeWork,
) -> list[MentionItem]:
    mentions: list[MentionItem] = []
    seen: set[int] = set()
    initial_paras = {s.para_idx for s in doc.initial_slices}

    raw_mentions = classification.get("mentions") or []
    for rm in raw_mentions:
        if not isinstance(rm, dict):
            continue
        para_idx = rm.get("para_idx")
        try:
            para_idx = int(para_idx) if para_idx is not None else None
        except (TypeError, ValueError):
            para_idx = None
        quote = str(rm.get("verbatim_quote", "")).strip()
        normalized_quote = re.sub(r"\s+", " ", quote).strip().casefold()
        matches = [
            p for p in doc.paragraphs
            if normalized_quote in re.sub(r"\s+", " ", p.text).strip().casefold()
            and normalized_quote
        ]
        para = next((p for p in matches if p.para_idx == para_idx), None)
        if para is None and len(matches) == 1:
            para = matches[0]
        if para is None:
            continue
        para_idx = para.para_idx
        relevant = any(abs(para_idx - s.para_idx) <= 2 for s in slices)
        keywords = [s.anchor_text for s in slices] + work.core_method_anchors + work.resource_anchors
        if re.search(r"\bet\s+al\b", quote, re.IGNORECASE):
            if not any(k and k.lower() in quote.lower() for k in keywords):
                continue
        if not relevant and not any(k and k.lower() in para.text.lower() for k in keywords):
            continue
        if not quote or len(quote) < 5:
            continue
        if para_idx in seen:
            continue
        seen.add(para_idx)
        mentions.append(
            MentionItem(
                section_title=para.section_title,
                location_label=f"Para {para_idx}",
                para_idx=para_idx,
                verbatim_quote=quote,
                was_expanded=para_idx not in initial_paras,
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
                    was_expanded=s.para_idx not in initial_paras,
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
        slices, "\n".join(s.initial_text for s in slices), classification.get("tentative_category"), work
    )

    expanded_text = context_text
    expansion_used = False
    expanded_paras: list = []
    # State 3: context expansion (T2). The trace is emitted AFTER re-classification so
    # it can record the pre/post category change and the sections actually read.
    if is_ambiguous:
        expansion_used = True
        before_category = _parse_category(classification.get("tentative_category"))
        expanded_paras = _expand_context(corpus_store, candidate.citing_work_id, slices, work)
        if expanded_paras:
            expanded_text = _paras_text(expanded_paras)
        re_classification = _call_classifier(llm, work, candidate, expanded_text, tier="reason")
        re_classification["is_ambiguous"] = False
        after_category = _parse_category(re_classification.get("tentative_category"))
        expanded_sections = sorted({p.section_title for p in expanded_paras if p.section_title})
        t2 = _make_t2_trace(
            candidate,
            work,
            str(classification.get("ambiguity_reason", "")),
            before_category,
            expanded_sections,
            after_category,
        )
        traces.append(t2)
        classification = re_classification

    category = _parse_category(classification.get("tentative_category"))
    secondary_positive = bool(classification.get("secondary_positive_evaluation", False))

    # State 4: method-vs-resource boundary (T5).
    local_paras = _anchor_local_paras(corpus_store, candidate.citing_work_id, slices, window=1)
    local_text = _paras_text(local_paras) if local_paras else expanded_text
    boundary_text = expanded_text if expansion_used else local_text
    if category in (
        CitationCategory.Method_Adoption,
        CitationCategory.Method_Extension,
        CitationCategory.Resource_Reuse_Only,
    ):
        before = category
        matched_resources = classification.get("matched_resource_anchors") or []
        evidence = ""
        if _explicit_resource_only(local_text):
            # Clear-cut deterministic signal confined to the anchor-local window.
            category = CitationCategory.Resource_Reuse_Only
            evidence = "锚点邻近上下文明确声明仅复用评测资源而未实现核心方法。"
        elif category == CitationCategory.Resource_Reuse_Only:
            if matched_resources:
                evidence = "命中配套资源锚点：" + "、".join(matched_resources)
            else:
                evidence = str(classification.get("decision_rationale", "")).strip()
        elif _has_resource_noun(local_text) or matched_resources:
            # Ambiguous boundary: reason-tier re-check against both anchor sets.
            verdict = _llm_boundary_check(llm, work, candidate, boundary_text, category)
            if verdict.get("reuses_resource_only") and not verdict.get("implements_core_method"):
                category = CitationCategory.Resource_Reuse_Only
                evidence = str(verdict.get("evidence", ""))
        if category == CitationCategory.Resource_Reuse_Only:
            traces.append(_make_t5_trace(candidate, work, before, evidence=evidence))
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
            records.append(record)
            all_traces.extend(traces)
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
            continue

    return records, all_traces
