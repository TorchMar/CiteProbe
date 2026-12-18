"""Unit tests for Part B: prestige verifier, verification state machine, auditor & reporter.

All tests are offline (deterministic FakeLLM), exercising the state-machine guards
(T2 / T4 / T5 / T6), substring fidelity fallback, and the 5 audit red-lines.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from citeprobe.contracts import (
    AuditReport,
    AuthorRole,
    CandidatePoolResult,
    CitationCategory,
    CoverageStats,
    DecisionTraceEvent,
    MentionItem,
    ParsedCorpusResult,
    TriggerCode,
    VerificationStatus,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError
from citeprobe.part_b import run_part_b
from citeprobe.reporting.auditor_and_reporter import RestraintAuditor, run_part_b_m5
from citeprobe.verification.prestige_verifier import verify_notable_authors
from citeprobe.verification.verification_agent import (
    _explicit_resource_only,
    _method_followups,
    run_part_b_m4,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MOCK_DIR = REPO_ROOT / "tests" / "fixtures" / "mvp_mock"
FELLOWS = REPO_ROOT / "data" / "fellows_snapshot_seed.json"


class FakeLLM:
    """Deterministic in-memory LLM double for offline tests."""

    def __init__(self, classify_map: dict | None = None, chat_reply: str = "") -> None:
        self.classify_map = classify_map or {}
        self.chat_reply = chat_reply
        self.json_calls: list[tuple] = []
        self.chat_calls: list[str] = []

    def chat_json(self, messages, tier: str = "fast", **kwargs) -> dict:
        user = messages[-1]["content"]
        try:
            data = json.loads(user)
        except Exception:
            data = {}
        cwid = data.get("施引论文编号", "")
        key = (cwid, tier)
        self.json_calls.append(key)
        if key in self.classify_map:
            return self.classify_map[key]
        return {
            "tentative_category": "Background_Mention",
            "secondary_positive_evaluation": False,
            "is_ambiguous": False,
            "ambiguity_reason": "",
            "matched_method_anchors": [],
            "matched_resource_anchors": [],
            "mentions": [],
            "decision_rationale": "Fake default classification.",
        }

    def chat(self, messages, tier: str = "reason", **kwargs) -> str:
        self.chat_calls.append(tier)
        return self.chat_reply


class BudgetExhaustedLLM(FakeLLM):
    """Simulates a fully exhausted LLM call budget on the very first request."""

    def chat_json(self, messages, tier: str = "fast", **kwargs) -> dict:
        raise BudgetExceededError("LLM call budget exhausted.")

    def chat(self, messages, tier: str = "reason", **kwargs) -> str:
        raise BudgetExceededError("LLM call budget exhausted.")


def _make_classify_map(rewrite_w1c01: bool = False) -> dict:
    m: dict = {}

    w1c01_q1 = (
        "we directly use the SumCoT element pipeline"  # deliberately rewritten
        if rewrite_w1c01
        else (
            "To reduce hallucinated entities during generation, we directly adopt the SumCoT "
            "four-element extraction pipeline proposed by Wang et al. (2023), prompting the model "
            "to first extract key entities, dates, events, and results before composing the final summary."
        )
    )
    m[("W1-C01", "fast")] = {
        "tentative_category": "Method_Adoption",
        "secondary_positive_evaluation": True,
        "is_ambiguous": False,
        "ambiguity_reason": "",
        "matched_method_anchors": ["SumCoT"],
        "matched_resource_anchors": [],
        "mentions": [
            {"para_idx": 1, "section_title": "3.1 Structured Prompting Pipeline", "verbatim_quote": w1c01_q1},
            {
                "para_idx": 2,
                "section_title": "4.3 Analysis and Discussion",
                "verbatim_quote": (
                    "integrating SumCoT (Wang et al., 2023) proves remarkably concise and effective, "
                    "raising human faithfulness ratings by 6.1%"
                ),
            },
        ],
        "decision_rationale": "正文直接采用 SumCoT 四要素抽取流程并给出正面评价。",
    }

    m[("W1-C02", "fast")] = {
        "tentative_category": "Background_Mention",
        "secondary_positive_evaluation": False,
        "is_ambiguous": True,
        "ambiguity_reason": "初始句仅含 'adapt their structured prompting paradigm' 模糊指代。",
        "matched_method_anchors": [],
        "matched_resource_anchors": [],
        "mentions": [],
        "decision_rationale": "初始语境含糊。",
    }
    m[("W1-C02", "reason")] = {
        "tentative_category": "Method_Extension",
        "secondary_positive_evaluation": False,
        "is_ambiguous": False,
        "ambiguity_reason": "",
        "matched_method_anchors": ["SumCoT"],
        "matched_resource_anchors": [],
        "mentions": [
            {
                "para_idx": 2,
                "section_title": "3.2 Cross-Lingual Element Adaptation",
                "verbatim_quote": (
                    "we extend its intermediate chain-of-thought extractor into a two-level "
                    "speaker-turn element graph with cross-lingual alignment tags before target-language generation"
                ),
            }
        ],
        "decision_rationale": "将 SumCoT 扩展至跨语言对话摘要场景。",
    }

    # W1-C03 deliberately misclassified as Method_Adoption so T5 downgrade is exercised.
    m[("W1-C03", "fast")] = {
        "tentative_category": "Method_Adoption",
        "secondary_positive_evaluation": False,
        "is_ambiguous": False,
        "ambiguity_reason": "",
        "matched_method_anchors": ["SumCoT"],
        "matched_resource_anchors": ["SumCoT expert-annotated CNN/DM test split"],
        "mentions": [],
        "decision_rationale": "初判疑似采用方法。",
    }

    m[("W1-C04", "fast")] = {
        "tentative_category": "Negative_Or_Limitation",
        "secondary_positive_evaluation": False,
        "is_ambiguous": False,
        "ambiguity_reason": "",
        "matched_method_anchors": [],
        "matched_resource_anchors": [],
        "mentions": [],
        "decision_rationale": "作为基线对比并指出延迟与开销局限。",
    }

    m[("W1-C05", "fast")] = {
        "tentative_category": "Background_Mention",
        "secondary_positive_evaluation": False,
        "is_ambiguous": False,
        "ambiguity_reason": "",
        "matched_method_anchors": [],
        "matched_resource_anchors": [],
        "mentions": [],
        "decision_rationale": "仅在相关工作作泛泛背景提及。",
    }
    return m


def _load_context() -> tuple:
    config = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_mvp.yaml")
    selection = read_json_model(MOCK_DIR / "representative_works.json", WorkSelectionResult)
    pool = read_json_model(MOCK_DIR / "citing_candidates.json", CandidatePoolResult)
    corpus = read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult)
    prior = read_jsonl_models(MOCK_DIR / "part_a_traces.jsonl", DecisionTraceEvent)
    return config, selection, pool, CorpusStore(corpus), prior


def _run_m4(llm: FakeLLM, store: CorpusStore):
    config, selection, pool, _, prior = _load_context()
    with tempfile.TemporaryDirectory() as tmp:
        cache = SQLiteCache(db_path=Path(tmp) / "cache.sqlite3")
        return run_part_b_m4(config, selection, pool, store, prior, FELLOWS, cache, llm)


class TestPrestigeVerifier(unittest.TestCase):
    def test_lapata_hits_static_snapshot_with_t4(self) -> None:
        pool = read_json_model(MOCK_DIR / "citing_candidates.json", CandidatePoolResult)
        c01 = next(c for c in pool.candidates if c.citing_work_id == "W1-C01")
        with tempfile.TemporaryDirectory() as tmp:
            cache = SQLiteCache(db_path=Path(tmp) / "cache.sqlite3")
            notable, traces = verify_notable_authors(c01, FELLOWS, cache)

        names = {n.name for n in notable}
        self.assertIn("Mirella Lapata", names)
        lapata = next(n for n in notable if n.name == "Mirella Lapata")
        self.assertIn("ACL Fellow", lapata.honor_title)
        self.assertEqual(lapata.author_role, AuthorRole.last)
        self.assertTrue(lapata.team_phrasing_required)
        self.assertEqual(lapata.verification_source_type, "static_fellow_snapshot")
        self.assertTrue(any(t.trigger_code == TriggerCode.T4_Prestige_Verification for t in traces))

    def test_high_metric_non_fellow_gets_openalex_only(self) -> None:
        pool = read_json_model(MOCK_DIR / "citing_candidates.json", CandidatePoolResult)
        c02 = next(c for c in pool.candidates if c.citing_work_id == "W1-C02")
        with tempfile.TemporaryDirectory() as tmp:
            cache = SQLiteCache(db_path=Path(tmp) / "cache.sqlite3", replay_only=True)
            notable, _ = verify_notable_authors(c02, FELLOWS, cache)
        miller = next(n for n in notable if n.name == "David Miller")
        self.assertEqual(miller.verification_source_type, "openalex_metric_only")
        self.assertIn("未命中本地会士快照", miller.honor_title)


class TestVerificationStateMachine(unittest.TestCase):
    def test_only_using_an_unrelated_encoder_does_not_downgrade_method_use(self):
        text = "We run the benchmark. For another model, we only use its encoder."
        self.assertFalse(_explicit_resource_only(text))
        self.assertTrue(_explicit_resource_only(text, legacy_frozen=True))
        self.assertTrue(_explicit_resource_only("We only use their dataset for testing."))

    def test_followup_requires_cited_name_and_distinct_method_context(self):
        work = SimpleNamespace(core_method_anchors=["NOVA framework", "parser (XNET)", "grammar SQL decoder"])
        citation = SimpleNamespace(para_idx=1, anchor_text="[7]", initial_text="NOVA [7] translates SQL.")
        doc = SimpleNamespace(
            initial_slices=[citation],
            paragraphs=[
                SimpleNamespace(para_idx=2, text="We use SQL to store and retrieve the results."),
                SimpleNamespace(para_idx=3, text="We use XNET to verify each of our examples."),
                SimpleNamespace(para_idx=4, text="We apply two modules to generate our training data."),
                SimpleNamespace(
                    para_idx=5, text="NOVA provides the first round of translations for training."
                ),
                SimpleNamespace(para_idx=9, text="We train the student on the outputs of NOVA."),
            ],
        )
        self.assertEqual([p.para_idx for p in _method_followups(doc, work)], [4, 5, 9])
        citation.anchor_text = "[8]"
        self.assertEqual(_method_followups(doc, work), [])
        citation.anchor_text = "[7]"
        doc.paragraphs.pop()
        self.assertEqual(_method_followups(doc, work), [])

    def test_state_machine_matches_golden_truth_table(self) -> None:
        store = CorpusStore(read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult))
        llm = FakeLLM(classify_map=_make_classify_map())
        records, traces = _run_m4(llm, store)

        by_id = {r.citing_work_id: r for r in records}
        self.assertEqual(len(records), 6)

        self.assertEqual(by_id["W1-C01"].citation_category, CitationCategory.Method_Adoption)
        self.assertTrue(by_id["W1-C01"].secondary_positive_evaluation)
        self.assertTrue(by_id["W1-C01"].included_in_positive_impact)
        self.assertEqual(len(by_id["W1-C01"].mentions), 2)  # merged into one record

        self.assertEqual(by_id["W1-C02"].citation_category, CitationCategory.Method_Extension)

        self.assertEqual(by_id["W1-C03"].citation_category, CitationCategory.Resource_Reuse_Only)
        self.assertFalse(by_id["W1-C03"].included_in_positive_impact)

        self.assertEqual(by_id["W1-C04"].citation_category, CitationCategory.Negative_Or_Limitation)
        self.assertFalse(by_id["W1-C04"].included_in_positive_impact)

        self.assertEqual(by_id["W1-C05"].citation_category, CitationCategory.Background_Mention)
        self.assertFalse(by_id["W1-C05"].included_in_positive_impact)

        self.assertEqual(by_id["W1-C06"].citation_category, CitationCategory.Unknown_No_FullText)
        self.assertEqual(by_id["W1-C06"].verification_status, VerificationStatus.Unverified_No_FullText)

        codes = {t.trigger_code for t in traces}
        self.assertIn(TriggerCode.T2_Context_Expansion, codes)
        self.assertIn(TriggerCode.T4_Prestige_Verification, codes)
        self.assertIn(TriggerCode.T5_Resource_Downgrade, codes)
        self.assertIn(TriggerCode.T6_Stop_Unknown_Or_Budget, codes)

        # Every recorded mention must be a true verbatim substring (no hallucination).
        for r in records:
            for m in r.mentions:
                self.assertTrue(
                    store.verify_substring(r.citing_work_id, m.verbatim_quote),
                    f"{r.evidence_id} mention is not a real substring: {m.verbatim_quote!r}",
                )

    def test_direct_resource_reuse_emits_boundary_trace(self) -> None:
        _, _, _, store, _ = _load_context()
        classify_map = _make_classify_map()
        classify_map[("W1-C03", "fast")].update(
            tentative_category="Resource_Reuse_Only",
            secondary_positive_evaluation=True,
            decision_rationale="仅将配套测试集用于评测。",
        )

        records, traces = _run_m4(FakeLLM(classify_map=classify_map), store)

        c03 = next(r for r in records if r.citing_work_id == "W1-C03")
        self.assertEqual(c03.citation_category, CitationCategory.Resource_Reuse_Only)
        self.assertFalse(c03.included_in_positive_impact)
        self.assertFalse(c03.secondary_positive_evaluation)
        boundary_traces = [
            t
            for t in traces
            if t.citing_work_id == "W1-C03" and t.trigger_code == TriggerCode.T5_Resource_Downgrade
        ]
        self.assertEqual(len(boundary_traces), 1)
        trace = boundary_traces[0]
        self.assertIn(trace.trace_id, c03.linked_trace_ids)
        self.assertIn("锚点邻近上下文明确声明仅复用评测资源而未实现核心方法。", trace.observed_gap)
        self.assertIn("Resource_Reuse_Only", trace.action_result)
        self.assertNotIn("Method_Adoption", trace.observed_gap + trace.action_taken + trace.action_result)

    def test_unambiguous_resource_boundary_check_reads_neighbor_paragraph(self) -> None:
        _, _, _, store, _ = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        with (
            patch("citeprobe.verification.verification_agent._explicit_resource_only", return_value=False),
            patch(
                "citeprobe.verification.verification_agent._llm_boundary_check",
                return_value={"reuses_resource_only": True, "implements_core_method": False},
            ) as boundary_check,
        ):
            records, traces = _run_m4(llm, store)

        self.assertFalse(
            any(
                t.citing_work_id == "W1-C03" and t.trigger_code == TriggerCode.T2_Context_Expansion
                for t in traces
            )
        )
        c03_checks = [
            call.args for call in boundary_check.call_args_list if call.args[2].citing_work_id == "W1-C03"
        ]
        self.assertEqual(len(c03_checks), 1)
        _, _, _, boundary_text, category = c03_checks[0]
        self.assertEqual(category, CitationCategory.Method_Adoption)
        self.assertIn("4.1 Evaluation Benchmarks", boundary_text)
        self.assertIn("4.2 Experimental Setup", boundary_text)
        self.assertIn("does not implement", boundary_text)
        c03 = next(r for r in records if r.citing_work_id == "W1-C03")
        self.assertEqual(c03.citation_category, CitationCategory.Resource_Reuse_Only)

    def test_rewritten_quote_falls_back_to_real_sentence(self) -> None:
        store = CorpusStore(read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult))
        llm = FakeLLM(classify_map=_make_classify_map(rewrite_w1c01=True))
        records, _ = _run_m4(llm, store)
        c01 = next(r for r in records if r.citing_work_id == "W1-C01")
        self.assertTrue(len(c01.mentions) >= 1)
        for m in c01.mentions:
            self.assertTrue(store.verify_substring("W1-C01", m.verbatim_quote))

    def test_budget_exhaustion_stops_gracefully(self) -> None:
        store = CorpusStore(read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult))
        llm = BudgetExhaustedLLM()
        records, traces = _run_m4(llm, store)

        # No UnboundLocalError / duplicate-trace bug: all 6 candidates become Unknown + T6.
        self.assertEqual(len(records), 6)
        for r in records:
            self.assertEqual(r.citation_category, CitationCategory.Unknown_No_FullText)
            self.assertEqual(r.verification_status, VerificationStatus.Unverified_No_FullText)

        t6_ids = [t.trace_id for t in traces if t.trigger_code == TriggerCode.T6_Stop_Unknown_Or_Budget]
        self.assertEqual(len(t6_ids), 6)
        self.assertEqual(len(set(t6_ids)), 6)  # one unique T6 per candidate, no duplicates


class TestRestraintAuditor(unittest.TestCase):
    def _records_and_store(self):
        store = CorpusStore(read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult))
        llm = FakeLLM(classify_map=_make_classify_map())
        records, _ = _run_m4(llm, store)
        return store, records

    def test_auditor_detects_text_violations(self) -> None:
        store, records = self._records_and_store()
        auditor = RestraintAuditor(store)

        bad_report = (
            "#### 正向实质学术影响核查结论\n"
            "- 该研究直接采用该方法，Mirella Lapata 盛赞其开创性突破 [W1-E01]。\n"
            "- 仅复用评测集的证据 [W1-E03] 也采用了原方法。\n"
            "- 参考了不存在的文献 [W1-E99]。\n"
        )
        violations = auditor.audit(bad_report, records)
        rule_ids = {v.rule_id for v in violations}
        self.assertIn("AUD-TAG", rule_ids)  # fake [W1-E99] + missing positive [W1-E02]
        self.assertIn("AUD-HYPE", rule_ids)  # 盛赞 / 开创性突破
        self.assertIn("AUD-COAUTHOR", rule_ids)  # "Mirella Lapata 盛赞" without 团队
        self.assertIn("AUD-RESOURCE", rule_ids)  # [W1-E03] inside positive section

    def test_auditor_detects_fabricated_quote(self) -> None:
        store, records = self._records_and_store()
        auditor = RestraintAuditor(store)
        fabricated = records[0].model_copy(deep=True)
        fabricated.mentions = [
            MentionItem(
                section_title="3.1",
                location_label="Para 1",
                para_idx=1,
                verbatim_quote="this fabricated sentence never appears in the source document",
            )
        ]
        violations = auditor.audit("#### 正向实质学术影响核查结论\n- 采用 [W1-E01]。\n", [fabricated])
        self.assertTrue(any(v.rule_id == "AUD-QUOTE" for v in violations))

    def test_auditor_rejects_quote_assigned_to_wrong_paragraph(self) -> None:
        store, records = self._records_and_store()
        record = records[0].model_copy(deep=True)
        mention = record.mentions[0]
        self.assertTrue(store.verify_substring(record.citing_work_id, mention.verbatim_quote))
        mention.para_idx = 999
        self.assertEqual(RestraintAuditor(store).audit("[W1-E01]", [record])[0].rule_id, "AUD-QUOTE")

    def test_coauthor_audit_matches_inserted_hyphen_and_omitted_middle_initial(self) -> None:
        store, records = self._records_and_store()
        record = records[0].model_copy(deep=True)
        auditor = RestraintAuditor(store)
        for stored, reported in (
            ("Chengqing Zong", "Cheng-Qing Zong"),
            ("Christopher D. Manning", "Christopher Manning"),
        ):
            with self.subTest(stored=stored, reported=reported):
                record.notable_authors[0].name = stored
                self.assertIn(
                    "AUD-COAUTHOR",
                    {v.rule_id for v in auditor.audit(f"{reported}采用了该方法 [W1-E01]。", [record])},
                )
                self.assertEqual(auditor.audit(f"{reported}所在团队采用了该方法 [W1-E01]。", [record]), [])

    def test_auditor_passes_clean_deterministic_report(self) -> None:
        store, records = self._records_and_store()
        auditor = RestraintAuditor(store)
        from citeprobe.contracts import CandidatePoolResult, WorkSelectionResult
        from citeprobe.reporting.auditor_and_reporter import _compute_coverage_stats, _deterministic_section

        selection = read_json_model(MOCK_DIR / "representative_works.json", WorkSelectionResult)
        pool = read_json_model(MOCK_DIR / "citing_candidates.json", CandidatePoolResult)
        stats = _compute_coverage_stats(selection, pool, records)
        section = _deterministic_section(selection.representative_works[0], stats.per_work[0], records)
        violations = auditor.audit(section, records)
        errors = [v for v in violations if v.severity == "error"]
        self.assertEqual(errors, [])

    def test_mixed_up_real_ids_and_categories_are_rejected(self) -> None:
        store, records = self._records_and_store()
        auditor = RestraintAuditor(store)
        first, second = records[:2]
        background = next(r for r in records if r.citation_category == CitationCategory.Background_Mention)
        for claim in (
            f"《{first.citing_title}》直接采用了该方法 [{second.evidence_id}]。",
            f"证据 [{first.evidence_id}] 属于背景提及，不计入正向影响。",
            f"该研究扩展了该方法 [{first.evidence_id}]。",
            f"该文直接采用了该方法 [{background.evidence_id}]。",
            f"### W9 另一项研究\n该文采用了该方法 [{first.evidence_id}]。",
        ):
            with self.subTest(claim=claim):
                self.assertIn("AUD-CLAIM", {v.rule_id for v in auditor.audit(claim, records)})

    def test_byline_is_not_personal_endorsement_and_positive_needs_quote(self) -> None:
        store, records = self._records_and_store()
        auditor = RestraintAuditor(store)
        record = records[0].model_copy(deep=True)
        name = record.notable_authors[0].name
        byline = f"第一作者为 {name}，双库最高被引 23 次。"
        self.assertFalse(auditor._audit_coauthor(byline, [record]))
        self.assertFalse(auditor._audit_coauthor(byline.replace("双库", "可用来源"), [record]))
        self.assertTrue(auditor._audit_coauthor(f"{name} 采用了该方法。", [record]))
        record.mentions = []
        self.assertIn("AUD-QUOTE", {v.rule_id for v in auditor.audit("[W1-E01]", [record])})


class TestReportAndAuditPipeline(unittest.TestCase):
    def test_m5_produces_passed_audit_and_reports(self) -> None:
        config, selection, pool, store, _prior = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map(), chat_reply="")  # empty -> deterministic report
        records, traces = _run_m4(llm, store)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            stats, audit_report, paths = run_part_b_m5(
                config=config,
                selection=selection,
                pool=pool,
                corpus_store=store,
                evidence_records=records,
                all_traces=traces,
                out_dir=out_dir,
                llm=llm,
            )
            self.assertTrue(audit_report.passed, f"audit failed: {audit_report.violations}")
            self.assertEqual(audit_report.revision_rounds, 0)
            self.assertEqual(stats.per_work[0].positive_impact_count, 2)
            self.assertEqual(stats.per_work[0].selected_for_fulltext, 6)
            self.assertTrue(paths["survey_report_md"].exists())
            self.assertTrue(paths["survey_report_html"].exists())
            html_text = paths["survey_report_html"].read_text(encoding="utf-8")
            self.assertIn("CiteProbe", html_text)
            self.assertNotIn("cdn.", html_text)  # no external CDN dependency

    def test_exhausted_budget_persists_passed_audit_and_reports(self) -> None:
        config, _, _, _, _ = _load_context()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "output"
            paths = run_part_b(
                config=config,
                part_a_dir=MOCK_DIR,
                out_dir=out_dir,
                fellows_snapshot_path=FELLOWS,
                cache=SQLiteCache(root / "cache.sqlite3"),
                llm=BudgetExhaustedLLM(),
            )

            stats = read_json_model(out_dir / "coverage_stats.json", CoverageStats)
            self.assertEqual(stats.per_work[0].selected_for_fulltext, 6)
            self.assertEqual(stats.per_work[0].unknown_no_fulltext_count, 6)
            audit = read_json_model(out_dir / "audit_report.json", AuditReport)
            self.assertTrue(audit.passed, audit.violations)
            self.assertEqual(audit.revision_rounds, 0)
            for key, filename in (
                ("survey_report_md", "survey_report.md"),
                ("survey_report_html", "survey_report.html"),
            ):
                with self.subTest(filename=filename):
                    self.assertEqual(paths[key], out_dir / filename)
                    report = paths[key].read_text(encoding="utf-8")
                    self.assertIn("本次核查范围内未发现可计入正向实质影响的证据。", report)

    def test_revision_budget_exhaustion_replaces_invalid_section(self) -> None:
        config, selection, pool, store, _ = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        records, traces = _run_m4(llm, store)
        work = selection.representative_works[0]
        selection = selection.model_copy(
            update={
                "representative_works": [work]
                + [work.model_copy(update={"work_id": f"W{i}"}) for i in range(2, 5)],
            }
        )
        original = (
            f"### W1 {work.title}（{work.year}）\n#### 正向实质学术影响核查结论\n"
            "- 已有工作采用了原方法以生成摘要（Summarization） [W1-E01]。\n"
            "- 另一项研究将核心方法扩展至跨语言对话摘要场景 [W1-E02]。\n"
        )
        valid = "### W2 第二篇代表作\n#### 过滤项、未知项与覆盖边界声明\n本次尚无可核实材料，结论限定在实际检索范围内。"
        exhausted = BudgetExceededError("LLM call budget exhausted.")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(llm, "chat", side_effect=[original, valid, exhausted, exhausted, exhausted]) as chat,
        ):
            _, audit, paths = run_part_b_m5(
                config=config,
                selection=selection,
                pool=pool,
                corpus_store=store,
                evidence_records=records,
                all_traces=traces,
                out_dir=Path(tmp),
                llm=llm,
            )

            self.assertEqual(chat.call_count, 5)
            self.assertTrue(audit.passed, audit.violations)
            self.assertEqual(audit.revision_rounds, 0)
            report = paths["survey_report_md"].read_text(encoding="utf-8")
            self.assertNotIn("Summarization） [W1-E01]", report)
            self.assertIn("[W1-E01]", report)
            self.assertIn(valid, report)
            self.assertIn("### W3", report)
            self.assertIn("### W4", report)
            for call in chat.call_args_list:
                system = call.args[0][0]["content"]
                for instruction in (
                    "中文（English）",
                    "中文(English)",
                    "摘要（Summarization）",
                    "某学者（ACL Fellow）",
                    "某学者为 ACL Fellow",
                    "#### 正向实质学术影响核查结论",
                    "[W1-E01]",
                    "Resource_Reuse_Only",
                ):
                    self.assertIn(instruction, system)


if __name__ == "__main__":
    unittest.main()
