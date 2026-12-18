"""Validate quotation fidelity, attributions and report claims."""

from __future__ import annotations

import re

from citeprobe.contracts import (
    AblationBenchmarkResult,
    AuditViolation,
    CandidatePoolResult,
    CitationCategory,
    EcosystemImpactResult,
    EvidenceRecord,
    HumanAuditDiffResult,
    ScholarConfig,
)
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.reporting.dashboard import (
    _name_keys,
    detect_coauthor_overlap,
    ecosystem_markdown,
)
from citeprobe.verification.prestige_verifier import _name_pattern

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
_SENT_BOUNDARY_RE = re.compile(r"[。！？!?\n]")
# 中文词后紧跟括号英文注释（如「机器翻译（Machine Translation）」「某边界（R3）」「人工智能（AI）」），违反克制格式铁律。
_CN_PAREN_EN_RE = re.compile(r"[\u4e00-\u9fff]\s*[（(]\s*[A-Za-z][A-Za-z0-9_\s./-]{1,}\s*[)）]")


_INDEPENDENCE_DISCLOSURES = ("延续", "合著", "合作团队", "共同署名", "参与署名", "联合团队", "课题组延续")
_INDEPENDENCE_CONTRADICTIONS = ("独立第三方", "无合著关系", "没有合著关系", "不属于合作团队", "非合作团队")


def _sections_named(text: str, keyword: str) -> list[str]:
    """Return bodies of all '####' sections whose heading contains keyword, stopping at any 1-4 level heading."""
    headings = list(re.finditer(r"(?m)^(#{1,4})\s+([^\n]*)$", text))
    result: list[str] = []
    for idx, match in enumerate(headings):
        if match.group(1) != "####":
            continue
        heading = match.group(2).strip()
        if keyword in heading:
            end = headings[idx + 1].start() if idx + 1 < len(headings) else len(text)
            result.append(text[match.end() : end])
    return result


class RestraintAuditor:
    """Pure-Python rule auditor enforcing the restraint red-lines."""

    def __init__(self, corpus_store: CorpusStore) -> None:
        self.corpus_store = corpus_store

    def audit(
        self,
        report_text: str,
        evidence_records: list[EvidenceRecord],
        ecosystem: EcosystemImpactResult | None = None,
        human_audit: HumanAuditDiffResult | None = None,
        ablation: AblationBenchmarkResult | None = None,
        config: ScholarConfig | None = None,
        pool: CandidatePoolResult | None = None,
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        violations += self._audit_tag(report_text, evidence_records)
        violations += self._audit_claims(report_text, evidence_records)
        violations += self._audit_quote(evidence_records)
        violations += self._audit_hype(report_text)
        violations += self._audit_coauthor(report_text, evidence_records)
        violations += self._audit_resource(report_text, evidence_records)
        violations += self._audit_cn_paren(report_text)
        violations += self._audit_ecosystem(report_text, ecosystem)
        if config is not None and pool is not None:
            violations += self._audit_independence(report_text, evidence_records, config, pool)
        if (ecosystem and ecosystem.artifacts) or human_audit or ablation:
            extension = ecosystem_markdown(ecosystem, human_audit, ablation)
            violations += self._audit_hype(extension)
            violations += self._audit_cn_paren(extension)
        return violations

    def _audit_independence(
        self,
        report_text: str,
        evidence_records: list[EvidenceRecord],
        config: ScholarConfig,
        pool: CandidatePoolResult,
    ) -> list[AuditViolation]:
        overlaps = detect_coauthor_overlap(config, pool)
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        disclosure_terms = _INDEPENDENCE_DISCLOSURES
        violations: list[AuditViolation] = []
        for record in evidence_records:
            if not record.included_in_positive_impact or not overlaps.get(record.citing_work_id):
                continue
            tagged_sentences = [
                sentence
                for section in positive_sections
                for sentence in re.split(r"(?<=[。！？!?])\s*|\n", section)
                for _ in range(sentence.count(f"[{record.evidence_id}]"))
                if f"[{record.evidence_id}]" in sentence
            ]
            target_keys = _name_keys(config.scholar_name_en)
            target_is_author = any(
                target_keys.intersection(_name_keys(name)) for name in overlaps[record.citing_work_id]
            )
            acceptable = all(
                any(term in sentence for term in disclosure_terms)
                and not any(term in sentence for term in _INDEPENDENCE_CONTRADICTIONS)
                and not re.search(
                    r"(?:无|没有|并非|不是|不属于|未见).{0,8}(?:合著|合作团队|延续|共同署名)", sentence
                )
                and (
                    target_is_author
                    or not any(
                        term in sentence
                        for term in (
                            "本人参与署名",
                            "目标学者参与署名",
                            f"{config.scholar_name_zh}本人",
                            "目标学者本人",
                            f"{config.scholar_name_zh}参与署名",
                            f"{config.scholar_name_en}参与署名",
                        )
                    )
                )
                for sentence in tagged_sentences
            )
            if not tagged_sentences or not acceptable:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-INDEPENDENCE",
                        severity="error",
                        location=record.evidence_id,
                        message="合著延续性正向证据必须在引用所在句披露合作关系。",
                    )
                )
        return violations

    def _audit_ecosystem(
        self, report_text: str, ecosystem: EcosystemImpactResult | None = None
    ) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        positive_sections = _sections_named(report_text, "正向实质学术影响核查结论")
        repo_patterns = [
            re.escape(art.repo_id)
            for art in (ecosystem.artifacts if ecosystem else [])
            if art.repo_id and "/" in art.repo_id
        ]
        terms = [
            r"GitHub\s*(?:Stars?|星标|仓库|Forks?)",
            r"Hugging\s*Face",
            r"近三十日下载",
            r"下载量",
            r"派生仓库",
            r"下游模型数量",
            r"ECO-\d+",
            *repo_patterns,
        ]
        ecosystem_terms = re.compile("|".join(terms), re.IGNORECASE)
        for section in positive_sections:
            match = ecosystem_terms.search(section)
            if match:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-ECOSYSTEM",
                        severity="error",
                        location=match.group(0),
                        message="开源生态指标不得混入论文正向学术影响结论。",
                    )
                )
        return violations

    def _audit_tag(self, report_text: str, evidence_records: list[EvidenceRecord]) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        valid_ids = {r.evidence_id for r in evidence_records}
        positive_ids = {r.evidence_id for r in evidence_records if r.included_in_positive_impact}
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
        for eid in sorted(positive_ids):
            if eid not in seen:
                violations.append(
                    AuditViolation(
                        rule_id="AUD-TAG",
                        severity="error",
                        location=eid,
                        message=f"正向实质影响证据 [{eid}] 未在正文中被引用。",
                    )
                )
        if positive_ids and re.search(r"(?m)^#{3,4}\s+", report_text):
            positive_body = "\n".join(_sections_named(report_text, "正向实质学术影响核查结论"))
            pos_seen = {m.group(0)[1:-1] for m in _TAG_RE.finditer(positive_body)}
            for eid in sorted(positive_ids):
                if eid in seen and eid not in pos_seen:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-TAG",
                            severity="error",
                            location=eid,
                            message=f"正向实质影响证据 [{eid}] 必须在「正向实质学术影响核查结论」小节内引用。",
                        )
                    )
        return violations

    def _audit_claims(self, text: str, records: list[EvidenceRecord]) -> list[AuditViolation]:
        """Check the claim next to a real tag, even if every ID appears somewhere."""
        by_id = {r.evidence_id: r for r in records}
        categories = {
            CitationCategory.Method_Adoption: r"直接采用了|采用了(?:该|原|目标)方法",
            CitationCategory.Method_Extension: r"方法扩展|进行了扩展|扩展了(?:该|原|目标)方法",
            CitationCategory.Positive_Evaluation: r"给出了明确的正面技术评价",
            CitationCategory.Resource_Reuse_Only: r"仅复用|仅资源复用",
            CitationCategory.Background_Mention: r"属于背景提及|为背景提及",
            CitationCategory.Unknown_No_FullText: r"引用用途未知|因公开全文缺失",
        }
        violations = []
        work_id = ""
        section = ""
        for line in text.splitlines():
            if line.startswith("#"):
                section = line.lstrip("# ").strip()
                heading = re.match(r"^###\s+(W\d+)\b", line)
                if heading:
                    work_id = heading[1]
                continue
            for claim in re.split(r"[。！？；]", line):
                tags = _TAG_RE.findall(claim)
                if not tags:
                    continue
                titles = re.findall(r"《([^》]+)》", claim)
                prose = re.sub(r"《[^》]+》", "", claim)
                for tag in tags:
                    record = by_id.get(tag[1:-1])
                    if not record:
                        continue
                    error = ""
                    if work_id and work_id != record.target_work_id:
                        error = "证据属于其他代表作"
                    elif len(titles) == 1 and record.citing_title.strip() != titles[0].strip():
                        error = "施引论文题名与证据不符"
                    elif (
                        "正向实质学术影响核查结论" in section
                        and not record.included_in_positive_impact
                        and not re.search(r"未计入|不计入|背景提及|负面|未知|无全文", prose)
                    ):
                        error = "正向结论引用了未计入正向影响的记录"
                    elif (
                        "配套资源复用独立说明" in section
                        and record.citation_category != CitationCategory.Resource_Reuse_Only
                    ):
                        error = "资源复用小节引用了其他类别"
                    elif record.included_in_positive_impact and re.search(r"不计入正向|未计入正向", prose):
                        error = "正文排除了已计入正向影响的证据"
                    elif any(
                        cat != record.citation_category and re.search(pattern, prose)
                        for cat, pattern in categories.items()
                    ):
                        error = "正文的引用性质与证据分类不符"
                    if error:
                        violations.append(
                            AuditViolation(
                                rule_id="AUD-CLAIM",
                                severity="error",
                                location=record.evidence_id,
                                message=f"{error}，请核对 {tag} 对应的《{record.citing_title}》。",
                            )
                        )
        return violations

    def _audit_quote(self, evidence_records: list[EvidenceRecord]) -> list[AuditViolation]:
        violations: list[AuditViolation] = []
        for r in evidence_records:
            if not r.mentions:
                if r.included_in_positive_impact:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-QUOTE",
                            severity="error",
                            location=r.evidence_id,
                            message="正向判断缺少可定位的原文短引。",
                        )
                    )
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
        boundaries = [m.start() for m in _SENT_BOUNDARY_RE.finditer(report_text)]
        for name in names:
            for m in re.finditer(_name_pattern(name), report_text, flags=re.IGNORECASE):
                sent_start = 0
                sent_end = len(report_text)
                for b in boundaries:
                    if b < m.start():
                        sent_start = b + 1
                    elif b >= m.end():
                        sent_end = b
                        break
                sentence = report_text[sent_start:sent_end]
                start = max(sent_start, m.start() - 25)
                end = min(sent_end, m.end() + 25)
                window = report_text[start:end]
                has_team = any(t in window for t in TEAM_TERMS)
                has_personal = any(p in sentence for p in PERSONAL_TERMS)
                # A byline in the selection rationale reports authorship, not an endorsement.
                byline = report_text[sent_start : m.start()].rstrip().endswith("第一作者为") and (
                    report_text[m.end() : sent_end]
                    .lstrip()
                    .startswith(("，双库最高被引", "，可用来源最高被引"))
                )
                if (not has_team and not byline) or has_personal:
                    violations.append(
                        AuditViolation(
                            rule_id="AUD-COAUTHOR",
                            severity="error",
                            location=name,
                            message=(
                                f"高声望学者「{name}」作为共同作者被个人化表述（同句邻近未见团队措辞或含个人化赞誉词），"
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
        for eid in resource_ids:
            for sent in re.split(r"(?<=[。；;.!?])\s*", report_text):
                if f"[{eid}]" not in sent:
                    continue
                mislabeled = False
                if (
                    "采用了原方法" in sent
                    and not re.search(
                        r"(?:未显示|未发现|不能证明|并未|未|没有|不)\s*(?:其)?采用了原方法", sent
                    )
                    or "采用原方法" in sent
                    and not re.search(r"(?:未显示|未发现|不能证明|并未|未|没有|不).{0,6}采用原方法", sent)
                ):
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
