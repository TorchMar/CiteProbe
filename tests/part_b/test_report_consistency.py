from __future__ import annotations

import csv
import html
import json
import re
import tempfile
import unittest
from pathlib import Path

from citeprobe.contracts import (
    AuditReport,
    CandidatePoolResult,
    CitationAnchorSlice,
    CitationCategory,
    DecisionTraceEvent,
    DocParagraph,
    EvidenceRecord,
    ParsedCitationDoc,
    ParsedCorpusResult,
    VersionReadInfo,
    WorkFunnelInit,
    load_scholar_config,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient
from citeprobe.part_b import run_part_b
from citeprobe.reporting.auditor_and_reporter import (
    RestraintAuditor,
    _actor_phrase,
    _compute_coverage_stats,
    _deterministic_section,
    _llm_report_section,
)
from citeprobe.reporting.dashboard import (
    build_report_reconciliation_pack,
    select_defense_cases,
)
from citeprobe.verification.pipeline import write_evidence_csv
from citeprobe.verification.verification_agent import (
    _build_classify_messages,
    _build_mentions,
    _call_classifier,
    _llm_boundary_check,
    _target_surnames,
)

try:
    from part_b.test_part_b_unit import (
        FELLOWS,
        MOCK_DIR,
        BudgetExhaustedLLM,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
    )
except ModuleNotFoundError:
    from test_part_b_unit import (
        FELLOWS,
        MOCK_DIR,
        BudgetExhaustedLLM,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
    )


class ReportConsistencyTests(unittest.TestCase):
    def test_frozen_wang_replay_uses_legacy_m4_and_m5_cache_payloads(self) -> None:
        from types import SimpleNamespace

        config, selection, pool, corpus, _ = _load_context()
        work = selection.representative_works[0]
        candidate = pool.candidates[0]

        class ReplayLLM(FakeLLM):
            cache = SimpleNamespace(replay_only=True)

            def chat_json(self, messages, tier="fast", **kwargs):
                self.last_messages = messages
                return {"tentative_category": "Background_Mention"}

            def chat(self, messages, tier="reason", **kwargs):
                self.last_report_messages = messages
                return "A deterministic cached report response with enough characters to pass the minimum length requirement."

        replay_llm = ReplayLLM()
        _call_classifier(
            replay_llm,
            work,
            candidate,
            "[Para 1] citation context",
            "fast",
            legacy_frozen=config.legacy_frozen_replay,
        )
        legacy_system = replay_llm.last_messages[0]["content"]
        self.assertNotIn("资源锚点仅用于检索", legacy_system)
        initial = replay_llm.last_messages
        online = ReplayLLM()
        online.cache = SimpleNamespace(replay_only=False)
        _call_classifier(
            online,
            work,
            candidate,
            "[Para 1] citation context",
            "fast",
            legacy_frozen=config.legacy_frozen_replay,
        )
        self.assertEqual(online.last_messages, initial)
        # When legacy_frozen is False (autonomous mode), even the same DOI uses the general prompt.
        general_llm = ReplayLLM()
        _call_classifier(
            general_llm,
            work,
            candidate,
            "[Para 1] citation context",
            "fast",
            legacy_frozen=False,
        )
        self.assertIn("资源锚点仅用于检索", general_llm.last_messages[0]["content"])
        self.assertNotIn("SG-Net", general_llm.last_messages[0]["content"])
        verdict = _llm_boundary_check(
            replay_llm, work, candidate, "context", CitationCategory.Method_Adoption
        )
        self.assertIn("tentative_category", verdict)
        self.assertIn("implements_core_method", replay_llm.last_messages[1]["content"])
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        breakdown = _compute_coverage_stats(selection, pool, records).per_work[0]
        _llm_report_section(replay_llm, work, breakdown, records, config, pool)
        report_payload = json.loads(replay_llm.last_report_messages[1]["content"])
        self.assertIn("配套资源", report_payload)
        self.assertNotIn("待核查资源锚点（仅检索线索）", report_payload)
        self.assertNotIn("source_independence", replay_llm.last_report_messages[1]["content"])

        class CapturingLLM(FakeLLM):
            def chat(self, messages, tier="reason", **kwargs):
                self.last_messages = messages
                return "A generated report section response long enough for the deterministic wrapper to accept as report text."

        current_llm = CapturingLLM()
        _llm_report_section(current_llm, work, breakdown, records, config, pool)
        self.assertEqual(current_llm.last_messages, replay_llm.last_report_messages)
        other = work.model_copy(update={"doi": "10.1234/test"})
        _llm_report_section(current_llm, other, breakdown, records, config, pool)
        current_payload = json.loads(current_llm.last_messages[1]["content"])
        self.assertIn("资源锚点仅用于检索", current_llm.last_messages[0]["content"])
        self.assertIn("待核查资源锚点（仅检索线索）", current_payload)

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "legacy_replay.sqlite3"
            writable_cache = SQLiteCache(cache_path)
            replay_cache = SQLiteCache(cache_path, replay_only=True)
            llm_options = {
                "base_url": "https://models.sjtu.edu.cn/api/v1",
                "api_key": "test-key",
                "fast_model": "frozen-fast",
                "reason_model": "frozen-reason",
            }

            for tier in ("fast", "reason"):
                messages = _build_classify_messages(
                    work,
                    candidate,
                    "[Para 1] citation context",
                    expanded=tier == "reason",
                    legacy_frozen_prompt=True,
                )
                model = llm_options["fast_model" if tier == "fast" else "reason_model"]
                max_tokens = 8192 if tier == "reason" else 2048
                key = SQLiteCache.make_key(
                    {
                        "base_url": llm_options["base_url"],
                        "model": model,
                        "messages": messages,
                        "temperature": 0.1,
                        "max_tokens": max_tokens,
                    }
                )
                response = {"tentative_category": "Background_Mention", "mentions": []}
                writable_cache.set("llm_chat", key, {"content": json.dumps(response), "model": model})

            replay_client = LLMClient(cache=replay_cache, **llm_options)
            for tier in ("fast", "reason"):
                self.assertEqual(
                    _call_classifier(
                        replay_client,
                        work,
                        candidate,
                        "[Para 1] citation context",
                        tier,
                        legacy_frozen=True,
                    )["tentative_category"],
                    "Background_Mention",
                )

            class LegacyReportCapture(FakeLLM):
                cache = SimpleNamespace(replay_only=True)

                def chat(self, messages, tier="reason", **kwargs):
                    self.messages = messages
                    return "A generated report section response long enough for the deterministic wrapper to accept as report text."

            capture = LegacyReportCapture()
            _llm_report_section(capture, work, breakdown, records, config, pool)
            report_key = SQLiteCache.make_key(
                {
                    "base_url": llm_options["base_url"],
                    "model": llm_options["reason_model"],
                    "messages": capture.messages,
                    "temperature": 0.1,
                    "max_tokens": 8192,
                }
            )
            writable_cache.set(
                "llm_chat",
                report_key,
                {
                    "content": "A cached report section response long enough for the deterministic wrapper to accept as report text.",
                    "model": llm_options["reason_model"],
                },
            )
            replay_section = _llm_report_section(replay_client, work, breakdown, records, config, pool)
            self.assertIn("cached report section response", replay_section)

    def test_non_lead_author_surnames_and_numbered_citation_mention(self) -> None:
        _config, selection, _pool, _corpus, _ = _load_context()
        work = selection.representative_works[0].model_copy(update={"first_author_surname": "Cao", "doi": ""})
        text = "Following Cao et al. [14], we adopt the line graph encoder."
        paragraph = DocParagraph(para_idx=5, section_title="Method", text=text)
        citation_slice = CitationAnchorSlice(
            slice_id="s1",
            para_idx=5,
            section_title="Method",
            anchor_text="[14]",
            bib_entry_matched="Ruisheng Cao, Lu Chen, and Kai Yu. 2021. LGESQL",
            initial_text=text,
        )
        doc = ParsedCitationDoc(
            citing_work_id="W1-C99",
            target_work_id="W1",
            has_fulltext=True,
            version_read=VersionReadInfo(
                source_tier="L1_arxiv_html", parser_engine="arxiv_html", version_label="HTML"
            ),
            paragraphs=[paragraph],
            initial_slices=[],
        )
        self.assertEqual(_target_surnames(work, [citation_slice], "Lu Chen 0002"), ["Cao", "Chen"])
        self.assertIn("Chen", _target_surnames(None, [citation_slice], "Lu Chen 0002"))
        self.assertEqual(
            _target_surnames(
                None,
                [
                    citation_slice.model_copy(update={"bib_entry_matched": ""}).model_copy(
                        update={"anchor_text": "[Zhang et al., 2020]"}
                    )
                ],
                "",
            ),
            ["Zhang"],
        )
        mentions = _build_mentions(
            {"mentions": [{"para_idx": 5, "section_title": "Method", "verbatim_quote": text}]},
            [citation_slice],
            doc,
            CorpusStore(ParsedCorpusResult(documents=[doc])),
            work,
            "Lu Chen 0002",
            [],
        )
        self.assertEqual(len(mentions), 1)
        self.assertEqual(mentions[0].verbatim_quote, text)
        self.assertTrue(mentions[0].was_expanded)

        mixed_year_slice = citation_slice.model_copy(
            update={"anchor_text": "(2021)", "bib_entry_matched": "R. Cao, L. Chen, and K. Yu. 2021."}
        )
        numbered_slice = citation_slice.model_copy(
            update={"anchor_text": "[14]", "bib_entry_matched": "R. Cao, L. Chen, and K. Yu. 2021."}
        )
        self.assertEqual(
            _target_surnames(None, [mixed_year_slice, numbered_slice], "Lu Chen 0002"), ["Cao", "Chen"]
        )

    def test_coauthor_continuation_wording_and_audit(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        record = next(r for r in records if r.included_in_positive_impact and r.evidence_id == "W1-E01")
        notable_name = record.notable_authors[0].name
        config = config.model_copy(update={"core_coauthors": [*config.core_coauthors, notable_name]})
        work = selection.representative_works[0]
        stats = _compute_coverage_stats(selection, pool, records)
        breakdown = next(item for item in stats.per_work if item.target_work_id == work.work_id)
        section = _deterministic_section(work, breakdown, records, config, pool)
        self.assertIn("核心合作者参与的合作团队", section)
        self.assertNotIn("Rui Wang参与署名", section)
        auditor = RestraintAuditor(corpus)
        self.assertFalse(auditor.audit(section, records, config=config, pool=pool))
        bad_report = section.replace("核心合作者参与的合作团队", f"{notable_name} 所在团队").replace(
            "延续相关研究并", ""
        )
        violations = auditor.audit(bad_report, records, config=config, pool=pool)
        self.assertIn("AUD-INDEPENDENCE", [item.rule_id for item in violations])
        contradictory = section.replace(
            "在《",
            "与目标学者没有合著关系，属于独立第三方采用 [W1-E01]。另在《",
            1,
        )
        violations = auditor.audit(contradictory, records, config=config, pool=pool)
        self.assertIn("AUD-INDEPENDENCE", [item.rule_id for item in violations])

    def test_independence_audit_checks_each_tagged_sentence_and_target_identity(self) -> None:
        config, _, pool, corpus, _ = _load_context()
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        record = next(r for r in records if r.evidence_id == "W1-E01")
        author = pool.candidates[0].authors[0]
        candidate = next(c for c in pool.candidates if c.citing_work_id == record.citing_work_id)
        candidate = candidate.model_copy(
            update={
                "authors": [*candidate.authors, author.model_copy(update={"name": config.core_coauthors[0]})]
            }
        )
        pool = CandidatePoolResult(
            funnels=pool.funnels,
            candidates=[
                candidate if c.citing_work_id == candidate.citing_work_id else c for c in pool.candidates
            ],
        )
        auditor = RestraintAuditor(corpus)
        duplicated = (
            "### W1 测试\n#### 正向实质学术影响核查结论\n"
            "- Rui Wang 核心合作者参与的合作团队在论文中延续研究 [W1-E01]。"
            "另一个独立第三方团队采用该方法 [W1-E01]。"
        )
        violations = auditor.audit(duplicated, records, config=config, pool=pool)
        self.assertIn("AUD-INDEPENDENCE", [item.rule_id for item in violations])

    def test_frozen_defense_and_coauthor_attribution(self) -> None:
        root = Path(__file__).parents[2]
        config = load_scholar_config(root / "configs/wang_rui_full.yaml")
        samples = json.loads((root / "data/final_raw_audit_sample_40.json").read_bytes())["samples"]
        records = [EvidenceRecord.model_validate(x["evidence_record"]) for x in samples]
        traces = [DecisionTraceEvent.model_validate(t) for x in samples for t in x["linked_traces"]]
        funnels = []
        for work_id in sorted({r.target_work_id for r in records}):
            n = sum(r.target_work_id == work_id for r in records)
            funnels.append(
                WorkFunnelInit(
                    target_work_id=work_id,
                    raw_citation_records=n,
                    deduplicated_total=n,
                    selected_for_fulltext=n,
                    skipped_by_budget=0,
                )
            )
        pool = CandidatePoolResult(funnels=funnels, candidates=[x["citing_candidate"] for x in samples])
        cases = select_defense_cases(records, traces, config, pool)
        self.assertEqual([c["evidence_id"] for c in cases], ["W3-E11", "W3-E18", "W3-E13"])
        self.assertEqual(cases[1]["location_label"], "Para 58")
        self.assertEqual(cases[2]["trace"]["trigger_code"], "T5_Resource_Downgrade")
        self.assertTrue({24, 31} <= {q["para_idx"] for q in cases[2]["evidence_quotes"]})

        record = next(r for r in records if r.evidence_id == "W4-E18")
        candidate = next(c for c in pool.candidates if c.citing_work_id == record.citing_work_id)
        _, _, _, corpus, _ = _load_context()
        auditor = RestraintAuditor(corpus)
        phrase = _actor_phrase(record, config, pool)
        self.assertIn("王瑞参与署名", phrase)
        self.assertFalse(auditor._audit_coauthor(phrase + "采用方法 [W4-E18]。", [record]))
        candidate.authors[:] = [a for a in candidate.authors if a.name != config.scholar_name_en]
        self.assertIn("核心合作者参与", _actor_phrase(record, config, pool))
        bad = "#### 正向实质学术影响核查结论\n" + phrase + "采用方法 [W4-E18]。"
        self.assertTrue(auditor._audit_independence(bad, [record], config, pool))

    def test_csv_twenty_columns_and_legacy_call(self) -> None:
        config, _, pool, corpus, _ = _load_context()
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_path = write_evidence_csv(root / "old.csv", records)
            with old_path.open(encoding="utf-8-sig", newline="") as stream:
                old_rows = list(csv.reader(stream))
            self.assertEqual(len(old_rows[0]), 20)
            self.assertEqual(
                old_rows[0][:16],
                [
                    "evidence_id",
                    "target_work_id",
                    "citing_work_id",
                    "citing_title",
                    "citing_year",
                    "citing_venue",
                    "verification_status",
                    "citation_category",
                    "secondary_positive_evaluation",
                    "included_in_positive_impact",
                    "version_read_label",
                    "version_read_url",
                    "notable_authors",
                    "verbatim_quotes",
                    "decision_rationale",
                    "linked_trace_ids",
                ],
            )
            self.assertEqual(old_rows[0][16], "version_read_tier")
            self.assertEqual(old_rows[0][17], "source_independence")
            self.assertTrue(all(row[17] == "待核验" for row in old_rows[1:]))
            full_path = write_evidence_csv(root / "full.csv", records, config, pool)
            with full_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows[0]), 20)
            first = next(row for row in rows if row["evidence_id"] == "W1-E01")
            self.assertIn("所在团队", first["notable_authors"])
            self.assertIn(first["source_independence"], {"独立第三方", "含目标学者或合作团队"})
            self.assertEqual(first["version_read_tier"], "L1_arxiv_html")
            quote = next(r for r in records if r.evidence_id == "W1-E01").mentions[0].verbatim_quote
            self.assertEqual(
                first["verbatim_quotes"],
                " || ".join(
                    m.verbatim_quote for m in next(r for r in records if r.evidence_id == "W1-E01").mentions
                ),
            )
            self.assertIn(quote, first["verbatim_quotes"])

    def test_defense_cases_reconciliation_and_all_t6_fallback(self) -> None:
        config, selection, pool, corpus, _prior = _load_context()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = run_part_b(
                config,
                MOCK_DIR,
                root / "normal",
                FELLOWS,
                SQLiteCache(root / "normal.sqlite3"),
                FakeLLM(classify_map=_make_classify_map()),
            )
            page = paths["survey_report_html"].read_text(encoding="utf-8")
            report_md = paths["survey_report_md"].read_text(encoding="utf-8")
            pack = json.loads(paths["defense_and_report_pack"].read_text(encoding="utf-8"))
            self.assertIn('href="#defense-case"', page)
            self.assertIn("取得全文 | 核查完成 | 预算止损 | 无全文", report_md)
            for question in (
                "判断依据所在",
                "原文支撑理由",
                "下一步动作的决策依据",
                "缺少该材料时结论如何调整",
            ):
                self.assertIn(question, page)
            self.assertTrue(all(pack["conservation_checks"].values()), pack["conservation_checks"])
            normal_records, normal_traces = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
            cases = select_defense_cases(normal_records, normal_traces, config, pool)
            self.assertGreaterEqual(len(cases), 2)
            self.assertIn("W1-E01", [case["evidence_id"] for case in cases if case["slot"] == "正向标杆"])
            self.assertEqual(
                next(case["evidence_id"] for case in cases if case["slot"] == "资源边界对照"), "W1-E03"
            )
            self.assertTrue(cases[0]["evidence_quotes"])

            no_corpus_pack = build_report_reconciliation_pack(
                config,
                selection,
                pool,
                _compute_coverage_stats(selection, pool, normal_records),
                normal_records,
                normal_traces,
                AuditReport(passed=True),
                cases,
                None,
            )
            self.assertFalse(no_corpus_pack["conservation_checks"]["all_quotes_grounded_in_corpus"])
            self.assertEqual(
                no_corpus_pack["funnel_and_categories"]["citation_categories"]["Positive_Evaluation"], 0
            )
            self.assertIn(
                "T6_Stop_Unknown_Or_Budget", no_corpus_pack["funnel_and_categories"]["trigger_counts"]
            )

            bad_quote_record = next(record for record in normal_records if record.mentions)
            bad_mention = bad_quote_record.mentions[0].model_copy(
                update={"verbatim_quote": "fabricated citation quote"}
            )
            bad_records = [
                record.model_copy(update={"mentions": [bad_mention, *record.mentions[1:]]})
                if record.evidence_id == bad_quote_record.evidence_id
                else record
                for record in normal_records
            ]
            bad_quote_pack = build_report_reconciliation_pack(
                config,
                selection,
                pool,
                _compute_coverage_stats(selection, pool, bad_records),
                bad_records,
                normal_traces,
                AuditReport(passed=True),
                cases,
                corpus,
            )
            self.assertFalse(bad_quote_pack["conservation_checks"]["all_quotes_grounded_in_corpus"])
            mismatched_pool = pool.model_copy(update={"candidates": pool.candidates[:-1]})
            mismatch_pack = build_report_reconciliation_pack(
                config,
                selection,
                mismatched_pool,
                _compute_coverage_stats(selection, pool, normal_records),
                normal_records,
                normal_traces,
                AuditReport(passed=True),
                cases,
                corpus,
            )
            self.assertFalse(mismatch_pack["conservation_checks"]["all_funnels_conserved"])
            mismatched_stats = _compute_coverage_stats(selection, pool, normal_records)
            mismatched_stats.per_work[0] = mismatched_stats.per_work[0].model_copy(
                update={
                    "background_filtered_count": mismatched_stats.per_work[0].background_filtered_count + 1
                }
            )
            category_mismatch_pack = build_report_reconciliation_pack(
                config,
                selection,
                pool,
                mismatched_stats,
                normal_records,
                normal_traces,
                AuditReport(passed=True),
                cases,
                corpus,
            )
            self.assertFalse(category_mismatch_pack["conservation_checks"]["all_funnels_conserved"])

            class PartialBudgetLLM(FakeLLM):
                calls = 0

                def chat_json(self, messages, tier="fast", **kwargs):
                    self.calls += 1
                    if self.calls > 1:
                        raise BudgetExceededError("LLM call budget exhausted after one completed call.")
                    return super().chat_json(messages, tier=tier, **kwargs)

            partial_records, partial_traces = _run_m4(
                PartialBudgetLLM(classify_map=_make_classify_map()), corpus
            )
            partial_stats = _compute_coverage_stats(selection, pool, partial_records)
            partial_cases = select_defense_cases(partial_records, partial_traces, config, pool)
            partial_pack = build_report_reconciliation_pack(
                config,
                selection,
                pool,
                partial_stats,
                partial_records,
                partial_traces,
                AuditReport(passed=True),
                partial_cases,
                corpus,
            )
            status_counts = partial_pack["funnel_and_categories"]["fulltext_status_total"]
            self.assertGreater(status_counts["budget_stopped"], 0)
            self.assertGreater(status_counts["no_fulltext"], 0)
            self.assertGreater(status_counts["obtained"], status_counts["verification_completed"])

            t6_records, t6_traces = _run_m4(BudgetExhaustedLLM(), corpus)
            t6_cases = select_defense_cases(t6_records, t6_traces, config, pool)
            self.assertEqual(t6_cases[0]["slot"], "T6 止损回退")
            self.assertEqual(
                [trace["trigger_code"] for trace in t6_cases[0]["trace_chain"]], ["T6_Stop_Unknown_Or_Budget"]
            )
            self.assertEqual(t6_cases[0]["conclusion_delta"], t6_cases[0]["trace"]["conclusion_delta"])
            self.assertNotIn("预印本", t6_cases[0]["conclusion_delta"])
            t6_paths = run_part_b(
                config,
                MOCK_DIR,
                root / "t6",
                FELLOWS,
                SQLiteCache(root / "t6.sqlite3"),
                BudgetExhaustedLLM(),
            )
            t6_page = t6_paths["survey_report_html"].read_text(encoding="utf-8")
            self.assertIn('href="#defense-case"', t6_page)
            self.assertIn("T6 止损回退", t6_page)
            t6_pack = json.loads(t6_paths["defense_and_report_pack"].read_text(encoding="utf-8"))
            self.assertEqual(t6_pack["defense_cases"][0]["slot"], "T6 止损回退")
            state = json.loads(
                t6_page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
            )
            self.assertEqual(state["defense_cases"], t6_pack["defense_cases"])
            status = t6_pack["funnel_and_categories"]["fulltext_status_total"]
            self.assertGreater(status["no_fulltext"], 0)
            self.assertEqual(state["breakdowns"][0]["budget_stopped"], status["obtained"])
            report = t6_paths["survey_report_md"].read_text(encoding="utf-8")
            self.assertIn(f"其中无全文 {status['no_fulltext']} 篇", report)
            stats = _compute_coverage_stats(selection, pool, t6_records)
            dummy_audit = AuditReport(passed=True)
            fallback_pack = build_report_reconciliation_pack(
                config,
                selection,
                pool,
                stats,
                t6_records,
                t6_traces,
                dummy_audit,
                t6_cases,
                corpus,
            )
            self.assertEqual(fallback_pack["defense_cases"][0]["slot"], "T6 止损回退")
            self.assertEqual(fallback_pack["funnel_and_categories"]["total"]["positive_impact_count"], 0)

    def test_print_rules_and_report_text_audits(self) -> None:
        css = (Path(__file__).parents[2] / "src" / "citeprobe" / "reporting" / "dashboard.css").read_text(
            encoding="utf-8"
        )
        print_css = css.split("@media print", 1)[1]
        self.assertIn("print-color-adjust:exact", print_css)
        self.assertIn("#paper{display:block", print_css)
        self.assertIn("table-layout:fixed", print_css)
        self.assertIn("white-space:normal!important", print_css)
        script = (Path(__file__).parents[2] / "src" / "citeprobe" / "reporting" / "dashboard.js").read_text(
            encoding="utf-8"
        )
        self.assertIn('window.addEventListener("beforeprint"', script)
        self.assertIn('window.addEventListener("afterprint"', script)
        config, _, _pool, corpus, _ = _load_context()
        records, _traces = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        auditor = RestraintAuditor(corpus)
        violations = auditor.audit("\n".join(r.decision_rationale for r in records), records)
        self.assertEqual(
            [item.rule_id for item in violations if item.rule_id in {"AUD-CNFORMAT", "AUD-HYPE"}], []
        )
        with tempfile.TemporaryDirectory() as tmp:
            paths = run_part_b(
                config,
                MOCK_DIR,
                Path(tmp) / "output",
                FELLOWS,
                SQLiteCache(Path(tmp) / "cache.sqlite3"),
                FakeLLM(classify_map=_make_classify_map()),
            )
            report = paths["survey_report_md"].read_text(encoding="utf-8")
            page = paths["survey_report_html"].read_text(encoding="utf-8")
            visible = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.IGNORECASE | re.DOTALL)
            visible = html.unescape(re.sub(r"<[^>]+>", " ", visible))
            for text in (report, visible):
                self.assertEqual(auditor._audit_cn_paren(text), [])
                self.assertEqual(auditor._audit_hype(text), [])


if __name__ == "__main__":
    unittest.main()
