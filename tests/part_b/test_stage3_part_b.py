from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from citeprobe.contracts import (
    AuditReport,
    CandidatePoolResult,
    EcosystemImpactResult,
    read_json_model,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.part_b import run_part_b
from citeprobe.part_b.auditor_and_reporter import RestraintAuditor
from citeprobe.part_b.dashboard import detect_coauthor_overlap
from tests.part_b.test_part_b_unit import (
    FELLOWS,
    MOCK_DIR,
    FakeLLM,
    _load_context,
    _make_classify_map,
)


class StageThreeDashboardTests(unittest.TestCase):
    def test_pipeline_generates_self_contained_interactive_dashboard(self) -> None:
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
                llm=FakeLLM(classify_map=_make_classify_map()),
            )
            page = paths["survey_report_html"].read_text(encoding="utf-8")
            report = paths["survey_report_md"].read_text(encoding="utf-8")
            self.assertIn('<script id="citeprobe-state" type="application/json">', page)
            self.assertIn("<svg", page)
            self.assertIn('id="ev-drawer"', page)
            self.assertIn("ev-chip", page)
            self.assertIn("<mark>", page)
            self.assertIn("conclusion_delta", page)
            self.assertNotIn("cdn.", page)
            self.assertNotIn('<script src="http', page)
            self.assertNotIn('<link href="http', page)
            self.assertIn("延伸维度：开源项目与数据集生态概况", report)
            self.assertEqual(report.count("独立性口径说明"), 1)
            self.assertIn("独立性口径说明", report.split("## 证据表")[0])
            audit = read_json_model(out_dir / "audit_report.json", AuditReport)
            self.assertTrue(audit.passed, audit.violations)

    def test_script_terminator_is_escaped_in_serialized_state(self) -> None:
        config, selection, pool, corpus, prior = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        from tests.part_b.test_part_b_unit import _run_m4
        from citeprobe.part_b.auditor_and_reporter import _compute_coverage_stats, _render_html

        records, traces = _run_m4(llm, corpus)
        records[0] = records[0].model_copy(update={
            "citing_title": "</script><script>alert(1)</script>",
        })
        stats = _compute_coverage_stats(selection, pool, records)
        page = _render_html(
            config, "", stats, records, traces, selection, pool, corpus,
        )
        state = page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
        parsed = json.loads(state)
        self.assertIn("</script>", parsed["records"][0]["citing_title"])
        self.assertNotIn("</script><script>alert", state)

    def test_coauthor_overlap_and_ecosystem_audit(self) -> None:
        config, _, pool, corpus, _ = _load_context()
        authors = pool.candidates[0].authors
        candidate = pool.candidates[0].model_copy(update={
            "authors": [authors[0].model_copy(update={"name": config.scholar_name_en}),
                        authors[-1].model_copy(update={"name": "Zhuo-Sheng Zhang"})],
        })
        overlap_pool = CandidatePoolResult(
            funnels=pool.funnels,
            candidates=[candidate],
        )
        overlap = detect_coauthor_overlap(config, overlap_pool)
        self.assertEqual(overlap[candidate.citing_work_id][0], config.scholar_name_en)
        config_with_collaborator = config.model_copy(update={"core_coauthors": ["Zhuo Sheng Zhang"]})
        self.assertIn("Zhuo-Sheng Zhang", detect_coauthor_overlap(config_with_collaborator, overlap_pool)[candidate.citing_work_id])

        auditor = RestraintAuditor(corpus)
        ecosystem = read_json_model(MOCK_DIR / "ecosystem_impact.json", EcosystemImpactResult)
        contaminated = (
            "### W1 Test\n#### 正向实质学术影响核查结论\n"
            "GitHub Stars 的增长 [ECO-01]。"
        )
        violations = auditor.audit(contaminated, [], ecosystem)
        self.assertEqual([item.rule_id for item in violations if item.rule_id == "AUD-ECOSYSTEM"], ["AUD-ECOSYSTEM"])
        self.assertEqual(auditor.audit("没有对应的生态章节。", [], None), [])

    def test_missing_ecosystem_file_does_not_render_empty_section(self) -> None:
        config, _, _, _, _ = _load_context()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            part_a = root / "part_a"
            part_a.mkdir()
            for filename in ("representative_works.json", "citing_candidates.json", "parsed_citations.json", "part_a_traces.jsonl"):
                (part_a / filename).write_bytes((MOCK_DIR / filename).read_bytes())
            out = root / "output"
            run_part_b(config, part_a, out, FELLOWS, SQLiteCache(root / "cache.sqlite3"), FakeLLM())
            report = (out / "survey_report.md").read_text(encoding="utf-8")
            self.assertNotIn("延伸维度：开源项目与数据集生态概况", report)
            self.assertNotIn("| 项目 | 平台 |", report)

    def test_chinese_english_parenthesis_audit_on_ecosystem_text(self) -> None:
        config, _, _, corpus, _ = _load_context()
        auditor = RestraintAuditor(corpus)
        ecosystem = read_json_model(MOCK_DIR / "ecosystem_impact.json", EcosystemImpactResult)
        from citeprobe.part_b.dashboard import ecosystem_markdown
        extension = ecosystem_markdown(ecosystem)
        violations = auditor._audit_cn_paren(extension)
        self.assertEqual(violations, [], [item.location for item in violations])


if __name__ == "__main__":
    unittest.main()
