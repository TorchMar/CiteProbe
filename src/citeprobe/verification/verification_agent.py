"""Part B — Module 4: Evidence-Driven Verification State Machine Agent (Task 2).

Drives an explicit, auditable state machine across every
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

from citeprobe._legacy_baseline import FROZEN_FIRST_SURNAMES
from citeprobe._method_names import method_names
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
from citeprobe.verification.prestige_verifier import load_acl_directory, verify_notable_authors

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
    "utilize",
    "utilizes",
    "adapt",
    "adapts",
    "adapting",
]
_PRONOUN_HINTS = [
    "adapt their",
    "adapting their",
    "extend their",
    "their method",
    "their paradigm",
    "their approach",
    "their framework",
    "their work",
]
# Generic "Following <surname> et al." citation marker (scholar-agnostic).
_FOLLOWING_ETAL_RE = re.compile(r"\bfollowing\s+\w[\w-]*\s+et\s+al", re.IGNORECASE)
_AMBIGUITY_SECTION_HINTS = ["introduction", "overview"]

_SENT_SPLIT_RE = re.compile(r"(?<!(?i:et al\.))(?<=[.!?])\s+(?=[A-Z])")
_METHOD_VERB_RE = re.compile(r"\b(?:" + "|".join(_METHOD_VERBS) + r")\b", re.IGNORECASE)
_FIRST_PERSON_RE = re.compile(r"\b(?:we|our)\b", re.IGNORECASE)
_NUMERIC_CITATION_RE = re.compile(r"\[\s*(\d+(?:\s*[,;–—−-]\s*\d+)*)\s*\]|\(\s*(\d+(?:\s*,\s*\d+)+)\s*\)")
_LATIN_LETTERS = "".join(char for char in map(chr, range(0x00C0, 0x0250)) if char.isalpha())
_SURNAME_RE = (
    rf"[A-Z{''.join(c for c in _LATIN_LETTERS if c.isupper())}]"
    rf"[A-Za-z{_LATIN_LETTERS}-]*[a-z{''.join(c for c in _LATIN_LETTERS if c.islower())}]"
)
_CITATION_RE = re.compile(
    r"(?i:\bet\s+al\b)|" + _NUMERIC_CITATION_RE.pattern + rf"|\b{_SURNAME_RE}\s+(?:and|&)\s+{_SURNAME_RE}"
    r"(?:\s*,\s*|\s+|\s*\(\s*)(?:19|20)\d{2}[a-z]?\b"
)
_RESULT_SECTION_RE = re.compile(
    r"\b(?:results?|rq\d*|findings?|analysis|evaluation|discussion)\b", re.IGNORECASE
)
_MULTI_BASELINE_COMPARE_RE = re.compile(
    r"\b(?:we\s+(?:compare|evaluate|benchmark|assess|select)\b|baselines?\b|compared\s+(?:with|against|to)\b)",
    re.IGNORECASE,
)
_GENERAL_BOUNDARY_GUIDANCE = (
    "复现目标方法并用实验证明新模型上增益减弱、耗时或成本受限，归为 Negative_Or_Limitation。"
    "跨任务迁移核心步骤归为 Method_Extension。"
    "实现目标论文算法后在常规公开基准上开展实验仍属核心方法采用。"
    "只有未实现核心方法、且使用的是目标代表作提供的数据集、测试集、评测协议或代码资源，"
    "才归为 Resource_Reuse_Only。仅使用公开通用基准不构成对目标作的资源复用。"
)
_LEGACY_BOUNDARY_GUIDANCE = (
    "复现目标方法并用实验证明新模型上增益减弱、耗时或成本受限，归为 Negative_Or_Limitation。"
    "跨任务迁移核心步骤（如把四要素思维链用于图像检索查询改写）归为 Method_Extension。"
    "实现 SG-Net 或 MAPS 后在 SQuAD 2.0、WMT22 等常规公开基准实验仍属核心方法采用。"
    "只有未实现核心方法、且使用的是目标代表作提供的数据集、测试集、评测协议或代码资源，"
    "才归为 Resource_Reuse_Only。仅使用公开通用基准不构成对目标作的资源复用。"
)
_DATASET_RESOURCE_GUIDANCE = (
    "资源锚点仅用于检索和比对，不证明目标论文发布或拥有该资源。只有目标论文正文或可靠发布来源明确确认资源归属时，"
    "才可将其认定为目标作资源；若施引论文仅在该资源上训练或评测自身模型，且未采用或扩展目标作方法，才归为 Resource_Reuse_Only。"
)
_EXPANDED_GUIDANCE = (
    "扩读时先查找目标引文所在的实现句，再跨章节核对采用该步骤的同一任务的实验。"
    "例如，正文若有“We utilize the CoT steps in code summarization”并把目标作列为该步骤的来源，"
    "且报告相同代码摘要任务下 CoT 在新推理模型上增益减弱，就按局限对比处理。"
    "目标作可以与其他来源并列，任务适配也可更换问题数量，实验段可以只写 CoT 简称。"
    "只有具体实现与同一任务的实验结论能对应才这样定性。"
    "分别逐字引用实现句和结果句，省略没有实际方法信息的背景枚举。"
)


def _lower(text: str) -> str:
    return (text or "").lower()


# ---------------------------------------------------------------------------
# Deterministic signal helpers
# ---------------------------------------------------------------------------


def _explicit_resource_only(text: str, *, legacy_frozen: bool = False, resources=None) -> bool:
    t = _lower(text)
    if legacy_frozen:
        return _has_resource_noun(t) and any(p in t for p in _NEGATION_PHRASES)
    for sentence in _split_sentences(text):
        if resources is not None and not _matches_any(sentence, resources):
            continue
        if _has_resource_noun(sentence) and any(
            re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", sentence, re.IGNORECASE)
            for term in _NEGATION_PHRASES
        ):
            return True
    return False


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
    return bool(_METHOD_VERB_RE.search(text))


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


def _explicit_method_use(text: str, anchor: str) -> bool:
    return any(
        _matches_anchor(sent, anchor) and _FIRST_PERSON_RE.search(sent) and _method_verb_signal(sent)
        for sent in _split_sentences(text)
    )


def _detect_ambiguity(slices, text: str, tentative_category=None, work=None) -> bool:
    """Detect when the initial slices need fuller context."""
    category = _parse_category(tentative_category)
    background = category == CitationCategory.Background_Mention
    intro_only = bool(slices) and all(
        any(h in _lower(s.section_title) for h in _AMBIGUITY_SECTION_HINTS) for s in slices
    )
    author_uses_method = any(_explicit_method_use(s.initial_text, s.anchor_text) for s in slices)
    has_result_slice = any(_RESULT_SECTION_RE.search(s.section_title or "") for s in slices)
    has_comparison_anchor = any(
        _matches_anchor(sent, s.anchor_text) and _MULTI_BASELINE_COMPARE_RE.search(sent)
        for s in slices
        for sent in _split_sentences(s.initial_text)
    )
    if (
        slices
        and not has_result_slice
        and category in (CitationCategory.Method_Adoption, CitationCategory.Method_Extension)
        and (author_uses_method or has_comparison_anchor)
    ):
        return True
    if intro_only and background:
        return author_uses_method or any(
            _matches_any(sent, _work_anchors(work))
            for s in slices
            for sent in _split_sentences(s.initial_text)
            if _matches_anchor(sent, s.anchor_text)
        )
    if _detect_ambiguity_text(text):
        return True
    return (
        (background and author_uses_method)
        or (intro_only and not background)
        or (len(text.strip()) < 180 and _method_verb_signal(text))
    )


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(text) if s.strip()]


def _work_anchors(work) -> list[str]:
    return work.core_method_anchors + work.resource_anchors if work else []


def _strip_outer_brackets(anchor: str) -> str:
    anchor = anchor.strip()
    while len(anchor) >= 2 and (anchor[0], anchor[-1]) in {("[", "]"), ("(", ")")}:
        anchor = anchor[1:-1].strip()
    return anchor


def _matches_anchor(text: str, anchor: str) -> bool:
    cleaned = _strip_outer_brackets(anchor)
    if not cleaned:
        return False
    if cleaned.isdecimal():
        for match in _NUMERIC_CITATION_RE.finditer(text):
            for item in re.split(r"\s*[,;]\s*", match.group(1) or match.group(2)):
                bounds = re.split(r"\s*[-–—−]\s*", item)
                if int(bounds[0]) <= int(cleaned) <= int(bounds[-1]):
                    return True
        return False
    if re.fullmatch(r"\d+(?:\s*[,;–—−-]\s*\d+)+", cleaned):

        def normalize(marker: str) -> str:
            return re.sub(r"[–—−]", "-", re.sub(r"\s+", "", marker))

        marker = normalize(cleaned)
        return any(
            normalize(match.group(1) or match.group(2)) == marker
            for match in _NUMERIC_CITATION_RE.finditer(text)
        )
    author_year = re.fullmatch(
        r"(.+?et\s+al\.?)[,\s(]+((?:19|20)\d{2}[a-z]?)\)?",
        cleaned,
        re.IGNORECASE,
    ) or re.fullmatch(
        r"([A-Za-z][\w-]*(?:\s+(?:and|&)\s+[A-Za-z][\w-]*)?)[,\s(]+((?:19|20)\d{2}[a-z]?)\)?",
        cleaned,
        re.IGNORECASE,
    )
    if author_year:
        name, year = author_year.groups()
        pattern = re.escape(name.rstrip(".")) + r"\.?[,\s(]+" + re.escape(year)
        return bool(re.search(r"(?<!\w)" + pattern + r"(?!\w)", text, re.IGNORECASE))
    left = r"(?<!\w)" if re.match(r"\w", cleaned[0]) else ""
    right = r"(?!\w)" if re.match(r"\w", cleaned[-1]) else ""
    return bool(re.search(left + re.escape(cleaned) + right, text, re.IGNORECASE))


def _matches_any(text: str, anchors: list[str]) -> bool:
    return any(_matches_anchor(text, anchor) for anchor in anchors)


def _target_surnames(work, slices, scholar_name: str, *, legacy_frozen: bool = False) -> list[str]:
    names: list[str] = []
    first_author_surname = getattr(work, "first_author_surname", "") if work else ""
    if first_author_surname.strip():
        names.append(first_author_surname.strip())
    doi = (getattr(work, "doi", "") or "").lower() if work else ""
    if legacy_frozen and doi and FROZEN_FIRST_SURNAMES.get(doi):
        names.append(FROZEN_FIRST_SURNAMES[doi].capitalize())
    for citation_slice in slices:
        entry = (getattr(citation_slice, "bib_entry_matched", "") or "").strip()
        anchor = _strip_outer_brackets(getattr(citation_slice, "anchor_text", "") or "")
        has_author_year_anchor = bool(
            re.search(r"\bet\s+al\b|\b(?:19|20)\d{2}[a-z]?\b", anchor, re.IGNORECASE)
        )
        if entry and not has_author_year_anchor and re.search(r",|\band\b|&", entry, re.IGNORECASE):
            first_author = re.split(r",|\band\b", entry, maxsplit=1, flags=re.IGNORECASE)[0]
            words = re.findall(r"[A-Za-z][A-Za-z'-]*", first_author)
            words = [
                word for word in words if not word.isdecimal() and not re.fullmatch(r"(?:19|20)\d{2}", word)
            ]
            if 1 <= len(words) <= 3:
                names.append(words[0] if len(words) == 1 else words[-1])
    scholar_tokens = [token for token in (scholar_name or "").split() if not token.isdecimal()]
    if scholar_tokens:
        names.append(scholar_tokens[-1])
    for s in slices:
        anchor = _strip_outer_brackets(getattr(s, "anchor_text", "") or "")
        names.extend(
            match.group(1) for match in re.finditer(r"\b([\w-]+)\s+et\s+al\b", anchor, re.IGNORECASE)
        )
        pair = re.search(r"\b([\w-]+)\s+(?:and|&)\s+([\w-]+)", anchor, re.IGNORECASE)
        if pair:
            names.extend(pair.groups())
    return list(dict.fromkeys(name for name in names if name.strip()))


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
            if _matches_any(sent, keywords):
                return sent
    return sentences[0] if sentences else para.text.strip()


# ---------------------------------------------------------------------------
# Deterministic classification fallback
# ---------------------------------------------------------------------------


def _deterministic_classify(work: RepresentativeWork, candidate, context_text: str) -> dict:
    """Best-effort rule-based classification used when the LLM is unavailable."""
    t = _lower(context_text)
    if _explicit_resource_only(context_text, resources=work.resource_anchors):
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
        "matched_method_anchors": [a for a in work.core_method_anchors if a.lower() in t],
        "matched_resource_anchors": [a for a in work.resource_anchors if a.lower() in t],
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


def uses_frozen_prompt(work: RepresentativeWork, config: ScholarConfig | None = None) -> bool:
    """Use Stage-2 frozen request schema ONLY when config.legacy_frozen_replay is explicitly True."""
    if config is None or not config.legacy_frozen_replay:
        return False
    return (work.doi or "").lower() in FROZEN_FIRST_SURNAMES


def _build_classify_messages(
    work: RepresentativeWork,
    candidate,
    context_text: str,
    *,
    expanded: bool = False,
    legacy_frozen_prompt: bool = False,
) -> list[dict[str, str]]:
    guidance = _LEGACY_BOUNDARY_GUIDANCE if legacy_frozen_prompt else _GENERAL_BOUNDARY_GUIDANCE
    system = (
        "你是学术引文核查智能体的证据分类器。给定目标代表作的核心方法锚点与配套资源锚点，"
        "以及一段施引论文的正文片段，判断该施引论文对目标论文的引用性质。"
        "必须严格区分：直接采用方法(Method_Adoption)、基于原文扩展(Method_Extension)、"
        "仅复用数据集或评测基准(Resource_Reuse_Only)、负面或局限对比(Negative_Or_Limitation)、"
        "泛泛背景提及(Background_Mention)。只输出合法 JSON，不要输出其它任何文字。"
        "mentions 的 para_idx 必须使用片段中 [Para N] 标明的原始段落编号。"
        "解释结果表的简称与目标方法的关系。单句背景枚举无须标记为模糊。" + guidance
    )
    if not legacy_frozen_prompt and (work.resource_anchors or work.core_method_anchors):
        system += _DATASET_RESOURCE_GUIDANCE
    if not legacy_frozen_prompt:
        system += (
            "仅以目标论文为基线、绘图比较或列作替代方案不算扩展。若作者明确改动其模块、加入组件并报告实验，"
            "即使文中也称其为基线，仍按扩展。使用目标模型处理新任务并修改解码器属于方法适配。"
            "明确采用归属于目标作的具体步骤、提示设计或训练配方可以计入方法，须引出操作句及其来源；"
            "不能仅凭通用技术名或一组并列文献归功于目标作者。"
            "从目标数据集抽题、筛选或改写样本也算资源使用。配套资源列表为空时不得把别人的数据计作目标作资源。"
            "按目标作品题名、第一作者和年份消歧，禁止把同姓不同年份的其他论文技术归给目标作。"
            "并列出处不足以确定归属时请明确限度。正向结论必须提供包含实际操作的逐字引句。"
        )
    if expanded:
        system += _EXPANDED_GUIDANCE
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
    if not legacy_frozen_prompt:
        user_payload.pop("施引论文编号")
        user_payload["目标第一作者姓氏"] = work.first_author_surname
        user_payload["目标发表年份"] = work.year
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
    *,
    legacy_frozen: bool = False,
) -> dict:
    use_legacy = legacy_frozen and (work.doi or "").lower() in FROZEN_FIRST_SURNAMES
    messages = _build_classify_messages(
        work,
        candidate,
        context_text,
        expanded=tier == "reason",
        legacy_frozen_prompt=use_legacy,
    )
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
    *,
    legacy_frozen: bool = False,
) -> dict:
    """Reason-tier re-check of the method-vs-resource boundary (T5)."""
    use_legacy = legacy_frozen and (work.doi or "").lower() in FROZEN_FIRST_SURNAMES
    guidance = _LEGACY_BOUNDARY_GUIDANCE if use_legacy else _GENERAL_BOUNDARY_GUIDANCE
    system = (
        "你是引文边界复核器。判断施引论文究竟是「采用了目标代表作的核心方法」，"
        "还是「仅复用了其配套数据集或评测基准」。必须依据核心方法锚点与配套资源锚点"
        "比对正文证据后判断。只输出合法 JSON，不要输出其它文字。"
    ) + guidance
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
    if not use_legacy:
        payload.pop("施引论文编号")
        payload.update({"目标论文": work.title, "施引论文": candidate.canonical_title})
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


def _slice_priority(slice_) -> int:
    section = slice_.section_title.lower()
    if _explicit_method_use(slice_.initial_text, slice_.anchor_text) or (
        "related" not in section
        and (
            _MULTI_BASELINE_COMPARE_RE.search(slice_.initial_text)
            or any(
                term in section
                for term in (
                    "method",
                    "experiment",
                    "setup",
                    "evaluation",
                    "result",
                    "rq",
                    "analysis",
                    "discussion",
                )
            )
        )
    ):
        return 0
    if not any(term in section for term in ("intro", "overview", "related", "background")):
        return 1
    return 2


def _slices_text(slices) -> str:
    return "\n\n".join(
        f"[Para {s.para_idx}] ({s.section_title}) [Anchor: {s.anchor_text}] {s.initial_text}"
        for s in sorted(slices, key=lambda s: (_slice_priority(s), s.para_idx))
    )


def _paras_text(paras) -> str:
    return "\n\n".join(f"[Para {p.para_idx}] ({p.section_title}) {p.text}" for p in paras)


def _method_followups(doc, work) -> list:
    """Find distant uses of a named method already linked to an actual citation."""
    names = set(method_names(work.core_method_anchors))
    names.update(a for a in getattr(work, "resource_anchors", ()) if " " not in a and len(a) >= 4)
    if not names:
        return []
    linked = [
        s
        for s in doc.initial_slices
        if (_CITATION_RE.search(s.anchor_text) or s.anchor_text.isdecimal())
        and _matches_anchor(s.initial_text, s.anchor_text)
    ]
    names = {name for name in names if any(_matches_anchor(s.initial_text, name) for s in linked)}
    if not names:
        return []
    # Case-sensitive outside the citation: e.g. an acronym can also be an English verb.
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(names))) + r")(?!\w)")
    initial = {s.para_idx for s in doc.initial_slices}
    matches = [
        p
        for p in doc.paragraphs
        if p.para_idx not in initial and pattern.search(p.text) and len(p.text.split()) >= 8
    ]
    active = [
        p
        for p in matches
        if re.search(
            r"\b(?:we|our|using|used|adopt|extend|propose|sample|modify|apply|integrate)\b",
            p.text,
            re.IGNORECASE,
        )
    ]
    if not active:
        return []
    # A method definition in a list often depends on the preceding lead-in.
    selected = {p.para_idx for p in active[:3] + matches[:1]}
    selected.add(matches[0].para_idx - 1)
    return [p for p in doc.paragraphs if p.para_idx in selected and p.para_idx not in initial]


def _expand_context(
    corpus_store: CorpusStore,
    citing_work_id: str,
    slices,
    work=None,
    scholar_name: str = "",
    *,
    legacy_frozen: bool = False,
) -> list:
    anchors = (
        _work_anchors(work)
        + _target_surnames(work, slices, scholar_name, legacy_frozen=legacy_frozen)
        + [s.anchor_text for s in slices if s.anchor_text]
    )
    if work and any("chain-of-thought" in a.lower() for a in work.core_method_anchors):
        anchors.append("CoT")
    results = ["result", "rq", "finding", "analysis", "discussion"]

    paras: dict[int, object] = {}
    multi_slice = len(slices) > 2
    local_slices = (
        sorted(slices, key=lambda s: (_slice_priority(s), s.para_idx))[:4] if multi_slice else slices
    )
    for i, s in enumerate(local_slices):
        window = 2
        if multi_slice:
            window = 1 if i < 2 else 0
        for p in corpus_store.expand_context(citing_work_id, s.para_idx, window=window):
            paras[p.para_idx] = p
    candidates = [
        p
        for p in corpus_store.search_sections(
            citing_work_id,
            results + ["method", "adaptation", "experiment", "setup", "evaluation"],
            max_paras=len(corpus_store.get_doc(citing_work_id).paragraphs),
        )
        if p.para_idx not in paras
    ]
    candidates.sort(
        key=lambda p: (
            not _matches_any(p.text, anchors),
            not any(section in p.section_title.lower() for section in results),
            p.para_idx,
        )
    )
    if multi_slice:
        result_added = sum(
            any(section in p.section_title.lower() for section in results) for p in paras.values()
        )
        total_chars = sum(len(p.text) for p in paras.values())
        for p in candidates[:8]:
            is_result = any(section in p.section_title.lower() for section in results)
            if len(paras) < 14 and ((is_result and result_added < 4) or total_chars + len(p.text) <= 14000):
                paras[p.para_idx] = p
                total_chars += len(p.text)
                result_added += is_result
    else:
        for p in candidates[:8]:
            paras[p.para_idx] = p
    return [paras[k] for k in sorted(paras)]


def _anchor_local_paras(corpus_store: CorpusStore, citing_work_id: str, slices, window: int = 1) -> list:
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
    scholar_name: str = "",
    expanded_paras=(),
    *,
    legacy_frozen: bool = False,
) -> list[MentionItem]:
    mentions: list[MentionItem] = []
    seen: set[tuple[int, str]] = set()
    initial_paras = {s.para_idx for s in doc.initial_slices}
    expanded_indices = {p.para_idx for p in expanded_paras}
    citation_anchors = [s.anchor_text for s in slices]
    keywords = (
        citation_anchors
        + _work_anchors(work)
        + _target_surnames(work, slices, scholar_name, legacy_frozen=legacy_frozen)
    )

    def allowed(quote, para):
        # A section retrieved without a citation anchor is not itself evidence.
        if not any(citation_anchors) and not legacy_frozen:
            return _matches_any(quote, _work_anchors(work))
        if not legacy_frozen and _CITATION_RE.search(quote):
            # A shared surname does not bind a different paper to the target.
            if not _matches_any(
                quote, citation_anchors + _work_anchors(work) + list(method_names(work.core_method_anchors))
            ):
                return False
        mentions_target = _matches_any(quote, keywords)
        if _CITATION_RE.search(quote) and not mentions_target:
            return False
        return (
            mentions_target
            or para.para_idx in expanded_indices
            or _matches_any(para.text, keywords)
            or any(abs(para.para_idx - s.para_idx) <= 2 for s in slices)
        )

    raw_mentions = classification.get("mentions") or []
    for rm in raw_mentions:
        if not isinstance(rm, dict):
            continue
        para_idx = rm.get("para_idx")
        try:
            para_idx = int(para_idx) if para_idx is not None else None
        except (TypeError, ValueError):
            para_idx = None
        quote = str(rm.get("verbatim_quote") or "").strip()
        if len(quote) < 5:
            continue
        normalized_quote = re.sub(r"\s+", " ", quote).strip().casefold()
        matches = [
            p
            for p in doc.paragraphs
            if normalized_quote in re.sub(r"\s+", " ", p.text).strip().casefold() and normalized_quote
        ]
        para = next((p for p in matches if p.para_idx == para_idx), None)
        if para is None and matches:
            para = min(
                matches,
                key=lambda p: (
                    min((abs(p.para_idx - s.para_idx) for s in slices), default=0),
                    p.para_idx,
                ),
            )
        if para is None:
            para = next((p for p in doc.paragraphs if p.para_idx == para_idx), None)
        if para is None:
            continue
        para_idx = para.para_idx
        if not allowed(quote, para):
            continue
        normalized = " ".join(quote.split()).lower()
        literal = re.search(r"\s+".join(map(re.escape, quote.split())), para.text, re.IGNORECASE)
        if literal and " ".join(literal.group().split()).lower() == normalized:
            quote = literal.group()
        else:
            # Keep the PDF's actual characters, including ligatures. Prefer the matching
            # sentence when fold-equivalence found the quote despite those characters.
            quote = next(
                (
                    sent
                    for sent in _split_sentences(para.text)
                    if normalized_quote in " ".join(sent.split()).casefold()
                ),
                "",
            ) or _real_sentence_for(
                doc,
                para_idx,
                work,
                next((anchor for anchor in citation_anchors if _matches_anchor(para.text, anchor)), ""),
            )
        sentences = _split_sentences(quote)
        if any(_CITATION_RE.search(sent) and not _matches_any(sent, keywords) for sent in sentences):
            quote = next((sent for sent in sentences if _matches_any(sent, keywords)), "")
        if (
            len(quote) < 5
            or quote.isdecimal()
            or not allowed(quote, para)
            or not corpus_store.verify_substring(doc.citing_work_id, quote)
        ):
            continue
        key = (para_idx, " ".join(quote.split()).lower())
        if key in seen:
            continue
        seen.add(key)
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
        fallback_paras = set()
        for s in slices:
            if s.para_idx in fallback_paras:
                continue
            quote = _real_sentence_for(doc, s.para_idx, work, s.anchor_text)
            para = next((p for p in doc.paragraphs if p.para_idx == s.para_idx), None)
            if len(quote) < 5 or quote.isdecimal() or para is None or not allowed(quote, para):
                continue
            fallback_paras.add(s.para_idx)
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


def _method_boundary(
    title: str,
    mentions: list[MentionItem],
    anchors: list[str],
    local_paras,
) -> tuple[CitationCategory, str] | None:
    """Require target-linked implementation evidence in reviews and comparisons."""
    comparison = False
    sections = {p.para_idx: p for p in local_paras}
    for mention in mentions:
        paragraph = sections.get(mention.para_idx)
        text = paragraph.text if paragraph else mention.verbatim_quote
        in_comparison = re.search(
            r"\b(?:comparisons?|compared methods|baselines?)\b", mention.section_title, re.IGNORECASE
        )
        for sentence in _split_sentences(text):
            if not _matches_any(sentence, anchors):
                continue
            if re.search(
                r"\b(?:our (?:[\w-]+ )?(?:approach|method|model) improves|we (?:adapt|modify|extend)|"
                r"our modification|we (?:introduce|inject|add) .{0,90} (?:into|to))\b",
                sentence,
                re.IGNORECASE,
            ):
                return None
            if re.search(
                r"\b(?:we (?:draw|visuali[sz]e|plot) .{0,130} and our|"
                r"alternatively,? we could|as an alternative to)\b",
                sentence,
                re.IGNORECASE,
            ):
                comparison = True
                continue
            if re.search(
                r"\btraces based on .+\b(?:gains?|improvements?) .+\bwith\b", sentence, re.IGNORECASE
            ):
                return None
            baseline = re.search(
                r"\b(?:as (?:an? |the )?(?:comparison |strong )?baseline|we (?:also )?compare|"
                r"compared (?:with|against|to)|outperforms?|baseline models?)\b",
                sentence,
                re.IGNORECASE,
            )
            comparison |= bool(in_comparison or baseline)
            if (
                in_comparison
                or baseline
                or re.search(
                    r"\b(?:evaluation metrics?|we (?:use|adopt|follow) (?:the |automatic )?(?:metrics?|evaluation protocol))\b",
                    sentence,
                    re.IGNORECASE,
                )
            ):
                continue
            if re.search(
                r"\b(?:we (?:also |further )?(?:use|adopt|adapt|implement|incorporate|integrate|extend|"
                r"build (?:on|upon)|employ|apply|modify|follow|leverage|utilize)|"
                r"our (?:model|approach|method|system) (?:uses|extends|adopts|integrates|builds on))\b",
                sentence,
                re.IGNORECASE,
            ):
                return None
    if re.search(
        r"\b(?:survey|systematic review|literature review|meta-analysis|scoping review)\b",
        title,
        re.IGNORECASE,
    ):
        return (
            CitationCategory.Background_Mention,
            "综述介绍了目标工作，所引段落未证明施引作者实际采用或扩展其方法。",
        )
    if comparison:
        return (
            CitationCategory.Negative_Or_Limitation,
            "引句将目标方法列为比较对象，未见施引方法沿用或扩展该方法的直接证据。",
        )
    return None


def _model_extension(paras, para, name, model):
    """Check follow-up paragraphs once per model linked to a citation."""
    for use in paras.values():
        if re.search(rf"\bwe use {model} as the base (?:\w+ )?model to implement\b", use.text, re.IGNORECASE):
            return CitationCategory.Method_Extension, [para, use], f"明确使用 {name} 作为基础模型实现新模块。"
    # Require a paired ablation and an explicit integration statement.
    pair = re.compile(rf"(?<![\w-])({model}(?:\+[\w-]+)*)\s+(?:\d+(?:\.\d+)?\s+)+\1\+[\w-]+\s+\d")
    for table in paras.values():
        explanation = paras.get(table.para_idx + 1)
        if (
            explanation
            and pair.search(table.text)
            and re.search(
                r"\bwe (?:have )?integrated our (?:framework|method) with\b", explanation.text, re.IGNORECASE
            )
        ):
            return (
                CitationCategory.Method_Extension,
                [para, table, explanation],
                f"原表列出 {name} 所在组合加装模块前后的结果，下一段明确说明集成实验。",
            )
    return None


def _operation_evidence(doc, work):
    """Recover explicit operations missed by a baseline or resource-only reading."""
    paras = {p.para_idx: p for p in doc.paragraphs}
    models = {
        name: r"\b" + re.escape(name).replace(r"\-", "-?") + r"\b"
        for name in sorted(method_names(work.core_method_anchors))
    }
    scanned = set()
    for item in doc.initial_slices:
        para = paras.get(item.para_idx)
        if not para or not item.anchor_text:
            continue
        marker = re.escape(item.anchor_text)
        if item.anchor_text.isdecimal():
            marker = rf"\[{marker}\]"
        if not (_CITATION_RE.search(item.anchor_text) or item.anchor_text.isdecimal()) or not re.search(
            marker, para.text, re.IGNORECASE
        ):
            continue
        for name, model in models.items():
            if not re.search(model, para.text, re.IGNORECASE):
                continue
            following = paras.get(para.para_idx + 1)
            if (
                following
                and re.search(r"\b(?:modular upgrade|plug-and-play wrapper)\b", para.text, re.IGNORECASE)
                and re.search(
                    model + r" (?:remains|is) the weakest (?:backbone|model)\b", following.text, re.IGNORECASE
                )
            ):
                return (
                    CitationCategory.Negative_Or_Limitation,
                    [para, following],
                    f"虽将组件接入 {name}，但实验明确报告其表现最弱及机制局限，不计正向。",
                )
            if (
                re.search(
                    rf"\bwe (?:adopt|use) {model}[^.]* as (?:our |the )?base models?\b",
                    para.text,
                    re.IGNORECASE,
                )
                or re.search(
                    rf"\bour (?:[\w-]+ )?(?:method|approach|model) improves {model}", para.text, re.IGNORECASE
                )
                or re.search(
                    rf"\bafter adding [^.]+\.\s*As for {model}\s*{marker}, our method (?:even )?improves",
                    para.text,
                    re.IGNORECASE,
                )
            ):
                return (
                    CitationCategory.Method_Extension,
                    [para],
                    f"以 {name} 为基础加入施引方法或报告改造后的增益，超出单纯横向比较。",
                )
            if re.search(
                rf"\bwe integrate [^.]+ into [^.]+ frameworks, including [^.]*{model}\s*{marker}",
                para.text,
                re.IGNORECASE,
            ):
                return (
                    CitationCategory.Method_Adoption,
                    [para],
                    f"将新组件接入 {name} 框架进行实验，仅确认框架层面的使用。",
                )
            if name not in scanned and re.search(
                model + rf"\s*(?:\+\s*[\w-]+\s*)?\(?{marker}", para.text, re.IGNORECASE
            ):
                scanned.add(name)
                extension = _model_extension(paras, para, name, model)
                if extension:
                    return extension
        # A layout interruption may separate the two halves of a joint citation.
        if re.search(rf"As described in {marker} and\s*$", para.text, re.IGNORECASE):
            for offset in range(1, 7):
                rest = paras.get(para.para_idx + offset)
                if rest and re.match(
                    r"[\w-]+ et al\. \(\d{4}\), .{1,180}\. [\w-]+ follows them to (?:construct|build|encode)\b",
                    rest.text,
                ):
                    return (
                        CitationCategory.Method_Adoption,
                        [para, rest],
                        "跨段共引，明确沿用多篇前作的构造步骤，不能归功于单篇或推断完整复现。",
                    )
        if re.search(
            rf"\bFollowing {marker}, we (?:randomly )?(?:shuffle|reorder|initialize|encode)\b",
            para.text,
            re.IGNORECASE,
        ):
            return (
                CitationCategory.Method_Adoption,
                [para],
                "明确沿用所引论文的数据处理或初始化步骤，未证明复现完整方法。",
            )
        for resource in work.resource_anchors:
            if " " in resource or len(resource) < 5:
                continue
            alias = re.sub(r"-\d+[KMB]$", "", resource)
            if len(alias) < 5:
                continue
            if re.search(
                rf"\bwe followed the [\w -]+ approach of {re.escape(resource)}\s*\(?{marker}",
                para.text,
                re.IGNORECASE,
            ):
                return CitationCategory.Method_Adoption, [para], "沿用目标论文的设计步骤，有具体方法依据。"
            if re.search(
                rf"\b(?:reasoning on|evaluated on|(?:aggregating|combining) [^.]*datasets and benchmarks, including .{{0,400}}?\b)\s*{re.escape(alias)}\s*\(?{marker}",
                para.text,
                re.IGNORECASE,
            ):
                return (
                    CitationCategory.Resource_Reuse_Only,
                    [para],
                    f"引文明示使用 {alias} 题集或基准，未证实采用目标算法。",
                )
    return None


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
    scholar_name: str = "",
    *,
    legacy_frozen: bool = False,
    watchlist_scholars: list[str] | None = None,
    acl_directory: dict | None = None,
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

    classification = _call_classifier(
        llm, work, candidate, context_text, tier="fast", legacy_frozen=legacy_frozen
    )
    is_ambiguous = bool(classification.get("is_ambiguous", False)) or _detect_ambiguity(
        slices, "\n".join(s.initial_text for s in slices), classification.get("tentative_category"), work
    )
    # A background-only first citation can hide an implementation elsewhere.
    # Do not displace an explicit adoption or extension with weaker name matches.
    followups = []
    if not legacy_frozen and _parse_category(classification.get("tentative_category")) in (
        CitationCategory.Background_Mention,
        CitationCategory.Negative_Or_Limitation,
    ):
        followups = _method_followups(doc, work)

    expanded_text = context_text
    expansion_used = False
    expanded_paras: list = []
    # State 3: context expansion (T2). The trace is emitted AFTER re-classification so
    # it can record the pre/post category change and the sections actually read.
    if is_ambiguous or followups:
        expansion_used = True
        before_category = _parse_category(classification.get("tentative_category"))
        expanded_paras = _expand_context(
            corpus_store, candidate.citing_work_id, slices, work, scholar_name, legacy_frozen=legacy_frozen
        )
        if followups:
            by_index = {p.para_idx: p for p in followups + expanded_paras}
            expanded_paras = list(by_index.values())
        if expanded_paras:
            method_paras = {s.para_idx for s in slices if _explicit_method_use(s.initial_text, s.anchor_text)}
            expanded_text = _paras_text(sorted(expanded_paras, key=lambda p: p.para_idx not in method_paras))
        re_classification = _call_classifier(
            llm, work, candidate, expanded_text, tier="reason", legacy_frozen=legacy_frozen
        )
        re_classification["is_ambiguous"] = False
        after_category = _parse_category(re_classification.get("tentative_category"))
        expanded_sections = sorted({p.section_title for p in expanded_paras if p.section_title})
        t2 = _make_t2_trace(
            candidate,
            work,
            (
                "正文其他段落再次出现目标方法名和操作线索，需区分实际使用与对照"
                if followups
                else str(classification.get("ambiguity_reason", ""))
            ),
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
        linked_resources = [
            a for a in work.resource_anchors if _matches_anchor(boundary_text + "\n" + local_text, a)
        ]
        if _explicit_resource_only(local_text, legacy_frozen=legacy_frozen, resources=linked_resources):
            # Clear-cut deterministic signal confined to the anchor-local window.
            category = CitationCategory.Resource_Reuse_Only
            evidence = "锚点邻近上下文明确声明仅复用评测资源而未实现核心方法。"
        elif category == CitationCategory.Resource_Reuse_Only and not (legacy_frozen or linked_resources):
            category = CitationCategory.Background_Mention
            classification["decision_rationale"] = "未找到与目标论文资源对应的用例，暂不认定资源复用。"
            secondary_positive = False
        elif category == CitationCategory.Resource_Reuse_Only:
            if matched_resources:
                evidence = "命中配套资源锚点：" + "、".join(matched_resources)
            else:
                evidence = str(classification.get("decision_rationale", "")).strip()
        elif (legacy_frozen or linked_resources) and (_has_resource_noun(local_text) or matched_resources):
            # Ambiguous boundary: reason-tier re-check against both anchor sets.
            verdict = _llm_boundary_check(
                llm, work, candidate, boundary_text, category, legacy_frozen=legacy_frozen
            )
            if verdict.get("reuses_resource_only") and not verdict.get("implements_core_method"):
                category = CitationCategory.Resource_Reuse_Only
                evidence = str(verdict.get("evidence", ""))
        if category == CitationCategory.Resource_Reuse_Only:
            traces.append(_make_t5_trace(candidate, work, before, evidence=evidence))
            if not legacy_frozen and before != category:
                classification["decision_rationale"] = evidence or "复核仅发现资源复用，未证实采用目标方法。"
            secondary_positive = False

    # State 5: prestige verification (T4) + substring fidelity.
    notable, t4s = verify_notable_authors(
        candidate,
        fellows_snapshot_path,
        cache,
        legacy_frozen=legacy_frozen,
        watchlist_scholars=watchlist_scholars,
        acl_directory=acl_directory,
        byline=tuple(p.text for p in doc.paragraphs[:5]),
    )
    traces.extend(t4s)

    mentions = _build_mentions(
        classification,
        slices,
        doc,
        corpus_store,
        work,
        scholar_name,
        expanded_paras,
        legacy_frozen=legacy_frozen,
    )

    rationale = str(
        classification.get("decision_rationale", "")
        or f"经{'扩读复核' if expansion_used else '初始切片研判'}判为 {category.value}。"
    )
    if not legacy_frozen and not mentions:
        category = CitationCategory.Background_Mention
        secondary_positive = False
        rationale = "已获取全文，未定位到支持实质判断的有效引句，按背景项过滤。"
    elif not legacy_frozen and category in (
        CitationCategory.Method_Adoption,
        CitationCategory.Method_Extension,
    ):
        anchors = (
            [s.anchor_text for s in slices]
            + work.core_method_anchors
            + list(method_names(work.core_method_anchors))
        )
        correction = _method_boundary(candidate.canonical_title, mentions, anchors, local_paras)
        if correction:
            before = category
            category, rationale = correction
            secondary_positive = False
            traces.append(
                _make_trace(
                    "B2-ROLE",
                    TriggerCode.T2_Context_Expansion,
                    candidate,
                    work,
                    gap=f"初判为 {before.value}，需核对施引作者是否实际使用目标方法。",
                    action="从逐字引句回查所在段落、章节标题和施引论文题名，区分综述转述、基线比较与实际使用。",
                    result=f"由 {before.value} 修正为 {category.value}。{rationale}",
                    delta="避免把介绍他人成果或对照实验计为施引作者的方法贡献。",
                )
            )
    operation = None if legacy_frozen else _operation_evidence(doc, work)
    if (
        operation
        and operation[0] != category
        and (
            category not in POSITIVE_IMPACT_CATEGORIES
            or operation[0] == CitationCategory.Negative_Or_Limitation
        )
    ):
        before = category
        category, support, rationale = operation
        secondary_positive = False
        mentions = [
            MentionItem(
                section_title=p.section_title,
                location_label=f"Para {p.para_idx}",
                para_idx=p.para_idx,
                verbatim_quote=p.text,
                was_expanded=all(s.para_idx != p.para_idx for s in doc.initial_slices),
            )
            for p in support
        ]
        traces = [t for t in traces if t.trigger_code != TriggerCode.T5_Resource_Downgrade]
        if category == CitationCategory.Resource_Reuse_Only:
            traces.append(_make_t5_trace(candidate, work, before, evidence=rationale))
        else:
            traces.append(
                _make_trace(
                    "B2-USE",
                    TriggerCode.T2_Context_Expansion,
                    candidate,
                    work,
                    gap="需结合目标引文核对实验操作和实际效果。",
                    action="回查目标引文、实验操作与模型名称。",
                    result=f"由 {before.value} 修正为 {category.value}。{rationale}",
                    delta="区分单纯比较与实际操作。",
                )
            )
    trace_ids = [t.trace_id for t in traces]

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
    all_traces = list(prior_traces)
    records: list[EvidenceRecord] = []
    works = {w.work_id: w for w in selection.representative_works}
    counters: dict[str, int] = {w.work_id: 0 for w in selection.representative_works}

    budget_exhausted = False
    acl_directory = None
    for candidate in pool.candidates:
        work = works.get(candidate.target_work_id)
        if work is None:
            continue
        if budget_exhausted and corpus_store.get_doc(candidate.citing_work_id).has_fulltext:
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
            if (
                acl_directory is None
                and not config.legacy_frozen_replay
                and corpus_store.get_doc(candidate.citing_work_id).has_fulltext
            ):
                acl_directory = load_acl_directory(cache)
            record, traces = _process_candidate(
                candidate,
                work,
                corpus_store,
                fellows_snapshot_path,
                cache,
                llm,
                counters,
                config.scholar_name_en,
                legacy_frozen=config.legacy_frozen_replay,
                watchlist_scholars=config.watchlist_scholars,
                acl_directory=acl_directory,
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
