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
    DecisionTraceEvent,
    DocParagraph,
    ParsedCitationDoc,
    ParsedCorpusResult,
    TriggerCode,
    VersionReadInfo,
    WorkSelectionResult,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.part_b import run_part_b
from citeprobe.part_b.auditor_and_reporter import (
    RestraintAuditor,
    _compute_coverage_stats,
    _deterministic_section,
)
from citeprobe.part_b.dashboard import (
    build_report_reconciliation_pack,
    select_defense_cases,
)
from citeprobe.part_b.pipeline import write_evidence_csv
from citeprobe.part_b.verification_agent import _build_mentions, _target_surnames

try:
    from part_b.test_part_b_unit import (
        BudgetExhaustedLLM,
        FELLOWS,
        MOCK_DIR,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
    )
except ModuleNotFoundError:
    from test_part_b_unit import (
        BudgetExhaustedLLM,
        FELLOWS,
        MOCK_DIR,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
    )


class StageFourPartBTests(unittest.TestCase):
    def test_non_lead_author_surnames_and_numbered_citation_mention(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        work = selection.representative_works[0].model_copy(
            update={"first_author_surname": "Cao", "doi": ""}
        )
        text = "Following Cao et al. [14], we adopt the line graph encoder."
        paragraph = DocParagraph(para_idx=5, section_title="Method", text=text)
        citation_slice = CitationAnchorSlice(
            slice_id="s1", para_idx=5, section_title="Method", anchor_text="[14]",
            bib_entry_matched="Ruisheng Cao, Lu Chen, and Kai Yu. 2021. LGESQL",
            initial_text=text,
        )
        doc = ParsedCitationDoc(
            citing_work_id="W1-C99", target_work_id="W1", has_fulltext=True,
            version_read=VersionReadInfo(source_tier="L1_arxiv_html", parser_engine="arxiv_html", version_label="HTML"),
            paragraphs=[paragraph], initial_slices=[],
        )
        self.assertEqual(_target_surnames(work, [citation_slice], "Lu Chen 0002"), ["Cao", "Chen"])
        self.assertIn("Chen", _target_surnames(None, [citation_slice], "Lu Chen 0002"))
        self.assertEqual(_target_surnames(None, [citation_slice.model_copy(update={"bib_entry_matched": ""}).model_copy(update={"anchor_text": "[Zhang et al., 2020]"})], ""), ["Zhang"])
        mentions = _build_mentions(
            {"mentions": [{"para_idx": 5, "section_title": "Method", "verbatim_quote": text}]},
            [citation_slice], doc, CorpusStore(ParsedCorpusResult(documents=[doc])), work, "Lu Chen 0002", [],
        )
        self.assertEqual(len(mentions), 1)
        self.assertEqual(mentions[0].verbatim_quote, text)
        self.assertTrue(mentions[0].was_expanded)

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
        self.assertIn("合作团队在延续性工作", section)
        auditor = RestraintAuditor(corpus)
        self.assertFalse(auditor.audit(section, records, config=config, pool=pool))
        bad_report = section.replace("所在合作团队在延续性工作", f"{notable_name} 所在团队")
        violations = auditor.audit(bad_report, records, config=config, pool=pool)
        self.assertIn("AUD-INDEPENDENCE", [item.rule_id for item in violations])

    def test_csv_twenty_columns_and_legacy_call(self) -> None:
        config, _, pool, corpus, _ = _load_context()
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_path = write_evidence_csv(root / "old.csv", records)
            with old_path.open(encoding="utf-8-sig", newline="") as stream:
                old_rows = list(csv.reader(stream))
            self.assertEqual(len(old_rows[0]), 20)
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
            self.assertEqual(first["verbatim_quotes"], " || ".join(m.verbatim_quote for m in next(r for r in records if r.evidence_id == "W1-E01").mentions))
            self.assertIn(quote, first["verbatim_quotes"])

    def test_defense_cases_reconciliation_and_all_t6_fallback(self) -> None:
        config, selection, pool, corpus, prior = _load_context()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = run_part_b(
                config, MOCK_DIR, root / "normal", FELLOWS, SQLiteCache(root / "normal.sqlite3"),
                FakeLLM(classify_map=_make_classify_map()),
            )
            page = paths["survey_report_html"].read_text(encoding="utf-8")
            pack = json.loads(paths["defense_and_report_pack"].read_text(encoding="utf-8"))
            self.assertIn('id="defense-case"', page)
            for question in ("判断依据所在", "原文支撑理由", "下一步动作的决策依据", "缺少该材料时结论如何调整"):
                self.assertIn(question, page)
            self.assertTrue(all(pack["conservation_checks"].values()), pack["conservation_checks"])
            normal_records, normal_traces = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
            cases = select_defense_cases(normal_records, normal_traces, config, pool)
            self.assertGreaterEqual(len(cases), 2)

            t6_records, t6_traces = _run_m4(BudgetExhaustedLLM(), corpus)
            t6_cases = select_defense_cases(t6_records, t6_traces, config, pool)
            self.assertEqual(t6_cases[0]["slot"], "T6 止损回退")
            t6_paths = run_part_b(
                config, MOCK_DIR, root / "t6", FELLOWS, SQLiteCache(root / "t6.sqlite3"),
                BudgetExhaustedLLM(),
            )
            t6_page = t6_paths["survey_report_html"].read_text(encoding="utf-8")
            self.assertIn('id="defense-case"', t6_page)
            self.assertIn("T6 止损回退", t6_page)
            t6_pack = json.loads(t6_paths["defense_and_report_pack"].read_text(encoding="utf-8"))
            self.assertEqual(t6_pack["defense_cases"][0]["slot"], "T6 止损回退")
            stats = _compute_coverage_stats(selection, pool, t6_records)
            dummy_audit = AuditReport(passed=True)
            fallback_pack = build_report_reconciliation_pack(
                config, selection, pool, stats, t6_records, t6_traces, dummy_audit,
                t6_cases, corpus,
            )
            self.assertEqual(fallback_pack["defense_cases"][0]["slot"], "T6 止损回退")

    def test_print_rules_and_report_text_audits(self) -> None:
        css = (Path(__file__).parents[2] / "src" / "citeprobe" / "part_b" / "dashboard.css").read_text(encoding="utf-8")
        print_css = css.split("@media print", 1)[1]
        self.assertIn("print-color-adjust: exact", print_css)
        self.assertIn("::details-content", print_css)
        self.assertRegex(print_css, r"\.chart-grid, \.relation-panel, #defense-case[^}]*display: block")
        config, _, pool, corpus, _ = _load_context()
        records, traces = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        auditor = RestraintAuditor(corpus)
        violations = auditor.audit("\n".join(r.decision_rationale for r in records), records)
        self.assertEqual([item.rule_id for item in violations if item.rule_id in {"AUD-CNFORMAT", "AUD-HYPE"}], [])
        with tempfile.TemporaryDirectory() as tmp:
            paths = run_part_b(
                config, MOCK_DIR, Path(tmp) / "output", FELLOWS, SQLiteCache(Path(tmp) / "cache.sqlite3"),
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
