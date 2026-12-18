from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from citeprobe.contracts import (
    AblationBenchmarkResult,
    AblationSystemMetrics,
    AuditReport,
    CandidatePoolResult,
    CoverageStats,
    EcosystemImpactResult,
    ErrorCauseCode,
    HumanAuditDiffResult,
    HumanAuditItem,
    MentionItem,
    TriggerCode,
    WorkCoverageBreakdown,
    read_json_model,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.part_b import run_part_b
from citeprobe.reporting.auditor_and_reporter import (
    RestraintAuditor,
    _compute_coverage_stats,
    _detect_coauthor_overlap,
    _render_html,
)
from citeprobe.reporting.dashboard import detect_coauthor_overlap, ecosystem_markdown

try:
    from part_b.test_part_b_unit import (
        FELLOWS,
        MOCK_DIR,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
    )
except ModuleNotFoundError:
    from test_part_b_unit import (
        FELLOWS,
        MOCK_DIR,
        FakeLLM,
        _load_context,
        _make_classify_map,
        _run_m4,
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
            report_body_html = page.split('<div class="report-body">', 1)[1].split("</article>", 1)[0]
            self.assertIn('class="ev-chip tag" data-eid="W1-E01"', report_body_html)
            self.assertIn("<mark>", page)
            self.assertIn("conclusion_delta", page)
            self.assertNotIn("cdn.", page)
            self.assertNotIn("@import", page)
            self.assertNotIn('<script src="http', page)
            self.assertNotIn('<link href="http', page)
            self.assertIn("延伸维度：开源项目与数据集生态概况", report)
            self.assertEqual(report.count("独立性口径说明"), 1)
            self.assertIn("独立性口径说明", report.split("## 证据表")[0])
            audit = read_json_model(out_dir / "audit_report.json", AuditReport)
            self.assertTrue(audit.passed, audit.violations)

    def test_archive_uses_current_scholar_and_embeds_its_artwork(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        records, traces = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        stats = _compute_coverage_stats(selection, pool, records)
        config = config.model_copy(update={"scholar_name_zh": "示例学者", "scholar_name_en": "Sample Author"})
        page = _render_html(config, "", stats, records, traces, selection, pool, corpus)
        self.assertIn("<title>CiteProbe · 示例学者学术影响核查档案</title>", page)
        self.assertIn("SAMPLE AUTHOR", page)
        self.assertIn("url(data:image/png;base64,", page)
        self.assertNotIn("url(ginkgo.png)", page)
        state = json.loads(
            page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
        )
        self.assertEqual(len(state["records"]), len(records))
        self.assertEqual(state["works"][0]["title"], selection.representative_works[0].title)
        self.assertEqual(
            state["breakdowns"][0]["fulltext_count"],
            sum(corpus.get_doc(r.citing_work_id).has_fulltext for r in records),
        )
        for optional in ("review", "eco", "bench", "audit"):
            self.assertIsNone(state[optional])

    def test_work_switcher_tabs_render_with_and_without_selection(self) -> None:
        config, selection, _, _, _ = _load_context()
        w1 = selection.representative_works[0]
        multi_selection = selection.model_copy(
            update={
                "representative_works": [
                    w1.model_copy(update={"work_id": f"W{i}", "year": 2020 + i}) for i in range(1, 5)
                ]
            }
        )
        base_item = WorkCoverageBreakdown(
            target_work_id="W1",
            raw_citation_records=10,
            deduplicated_total=8,
            selected_for_fulltext=2,
            skipped_by_budget=6,
            positive_impact_count=1,
            method_adoption_count=1,
            method_extension_count=0,
            positive_eval_only_count=0,
            resource_reuse_only_count=0,
            background_filtered_count=1,
            negative_filtered_count=0,
            unknown_no_fulltext_count=0,
        )
        stats = CoverageStats(
            scholar_name_zh=config.scholar_name_zh,
            scholar_name_en=config.scholar_name_en,
            per_work=[base_item.model_copy(update={"target_work_id": f"W{i}"}) for i in range(1, 5)],
        )
        html_with_selection = _render_html(config, "", stats, [], [], multi_selection)
        html_legacy_fallback = _render_html(config, "", stats, [], [])
        for rendered in (html_with_selection, html_legacy_fallback):
            for wid in ("all", "W1", "W2", "W3", "W4"):
                self.assertIn(f'data-work="{wid}"', rendered)

    def test_none_para_idx_and_overlapping_context_deduplication(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        records, traces = _run_m4(llm, corpus)
        doc = corpus.get_doc(records[0].citing_work_id)
        records[0] = records[0].model_copy(
            update={
                "mentions": [
                    MentionItem(
                        section_title=doc.paragraphs[0].section_title,
                        location_label="Para 0",
                        para_idx=0,
                        verbatim_quote=doc.paragraphs[0].text[:30],
                    ),
                    MentionItem(
                        section_title=doc.paragraphs[1].section_title,
                        location_label="Para 1",
                        para_idx=1,
                        verbatim_quote=doc.paragraphs[1].text[:30],
                    ),
                    MentionItem(
                        section_title="Appendix",
                        location_label="Unindexed Note",
                        para_idx=None,
                        verbatim_quote="Fallback quote without paragraph index.",
                    ),
                ]
            }
        )
        stats = _compute_coverage_stats(selection, pool, records)
        page = _render_html(config, "", stats, records, traces, selection, pool, corpus)
        state = json.loads(
            page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
        )
        ctxs = state["records"][0]["contexts"]
        para_indices = [p["para_idx"] for p in ctxs[0]["paragraphs"]]
        self.assertEqual(
            len(para_indices), len(set(para_indices)), "Overlapping neighbor paragraphs must be deduplicated"
        )
        self.assertTrue(
            any(
                "Fallback quote without paragraph index." in fq["quote_html"]
                for ctx in ctxs
                for fq in ctx.get("fallback_quotes", [])
            )
        )

    def test_t2_badge_driven_by_real_trace_and_merged_versions_fallback(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        records, traces = _run_m4(llm, corpus)
        # Force was_expanded=True on a record that has NO T2_Context_Expansion trace
        no_t2_idx = next(
            i
            for i, r in enumerate(records)
            if not any(
                t.citing_work_id == r.citing_work_id and t.trigger_code == TriggerCode.T2_Context_Expansion
                for t in traces
            )
        )
        fake_mention = MentionItem(
            section_title="Method",
            location_label="Para 2",
            para_idx=None,
            verbatim_quote="Expanded paragraph quote without T2 trace.",
            was_expanded=True,
        )
        records[no_t2_idx] = records[no_t2_idx].model_copy(update={"mentions": [fake_mention]})
        stats = _compute_coverage_stats(selection, pool, records)
        # Pass pool=None to also test fallback to record.merged_versions
        page = _render_html(config, "", stats, records, traces, selection, None, corpus)
        state = json.loads(
            page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
        )
        t2_record_ids = {
            t.citing_work_id for t in traces if t.trigger_code == TriggerCode.T2_Context_Expansion
        }
        for rec_view in state["records"]:
            self.assertEqual(
                rec_view["has_t2_expansion"],
                rec_view["citing_work_id"] in t2_record_ids,
            )
            self.assertTrue(len(rec_view["merged_versions"]) >= 1)
            self.assertTrue(rec_view["merged_versions"][0]["source_label"])

    def test_script_terminator_and_unsafe_urls_are_escaped(self) -> None:
        config, selection, pool, corpus, _ = _load_context()
        llm = FakeLLM(classify_map=_make_classify_map())
        records, traces = _run_m4(llm, corpus)
        bad_version = records[0].version_read.model_copy(update={"read_url": "javascript:alert(1)"})
        records[0] = records[0].model_copy(
            update={
                "citing_title": "</script><script>alert(1)</script>",
                "version_read": bad_version,
            }
        )
        stats = _compute_coverage_stats(selection, pool, records)
        page = _render_html(config, "", stats, records, traces, selection, pool, corpus)
        state = page.split('id="citeprobe-state" type="application/json">', 1)[1].split("</script>", 1)[0]
        parsed = json.loads(state)
        self.assertIn("</script>", parsed["records"][0]["citing_title"])
        self.assertNotIn("</script><script>alert", state)
        self.assertEqual(parsed["records"][0]["version_read"]["read_url"], "")

    def test_coauthor_overlap_strict_rules_and_ecosystem_audit(self) -> None:
        config, _, pool, corpus, _ = _load_context()
        self.assertIs(_detect_coauthor_overlap, detect_coauthor_overlap)
        base_author = pool.candidates[0].authors[0]
        test_cfg = config.model_copy(
            update={
                "scholar_name_en": "Rui Wang",
                "core_coauthors": ["Zhuo Sheng Zhang", "Hai Zhao", "Christopher D. Manning"],
            }
        )
        # Positive matches: DBLP numeric suffix, hyphenated double-syllable given name, omitted single-letter middle initial
        matched_authors = [
            base_author.model_copy(update={"name": "Rui Wang 0015", "author_position": 1}),
            base_author.model_copy(update={"name": "Zhuo-Sheng Zhang", "author_position": 2}),
            base_author.model_copy(update={"name": "Christopher Manning", "author_position": 3}),
            # Non-matches that must NEVER be falsely collapsed into Rui Wang or Hai Zhao
            base_author.model_copy(update={"name": "Hai  Yan Zhao", "author_position": 4}),
            base_author.model_copy(update={"name": "Rui-Lin Wang", "author_position": 5}),
            base_author.model_copy(update={"name": "Rui Ming Wang", "author_position": 6}),
        ]
        candidate = pool.candidates[0].model_copy(update={"authors": matched_authors})
        overlap = _detect_coauthor_overlap(
            test_cfg, CandidatePoolResult(funnels=pool.funnels, candidates=[candidate])
        )
        self.assertEqual(
            overlap[candidate.citing_work_id],
            ["Rui Wang 0015", "Zhuo-Sheng Zhang", "Christopher Manning"],
        )

        auditor = RestraintAuditor(corpus)
        ecosystem = read_json_model(MOCK_DIR / "ecosystem_impact.json", EcosystemImpactResult)
        for bad_snippet in (
            "GitHub Stars 的增长 [ECO-01]。",
            "代码仓库 Alsace08/SumCoT 社区火热。",
            "GitHub星标超过千数。",
        ):
            contaminated = f"### W1 Test\n#### 正向实质学术影响核查结论\n{bad_snippet}"
            violations = auditor.audit(contaminated, [], ecosystem)
            self.assertEqual(
                [item.rule_id for item in violations if item.rule_id == "AUD-ECOSYSTEM"],
                ["AUD-ECOSYSTEM"],
                bad_snippet,
            )

        # Ensure #### section slicing stops at ### / ## headings without false cross-section bleed
        clean_with_tail = (
            "### W1 Test\n#### 正向实质学术影响核查结论\n仅根据正文证据核定。\n"
            "## 延伸维度：开源项目与数据集生态概况\nGitHub Stars 与近三十日下载量独立统计。"
        )
        self.assertEqual(auditor._audit_ecosystem(clean_with_tail, ecosystem), [])

        # Ensure cross-sentence team term cannot mask personal attribution on a co-author
        records, _ = _run_m4(FakeLLM(classify_map=_make_classify_map()), corpus)
        cross_sent = "另一团队报告了基线结果。Mirella Lapata 本人亲自采用了该方法 [W1-E01] [W1-E02]。"
        coauthor_rules = {v.rule_id for v in auditor.audit(cross_sent, records)}
        self.assertIn("AUD-COAUTHOR", coauthor_rules)

    def test_missing_ecosystem_file_does_not_render_empty_section(self) -> None:
        config, _, _, _, _ = _load_context()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            part_a = root / "part_a"
            part_a.mkdir()
            for filename in (
                "representative_works.json",
                "citing_candidates.json",
                "parsed_citations.json",
                "part_a_traces.jsonl",
            ):
                (part_a / filename).write_bytes((MOCK_DIR / filename).read_bytes())
            out = root / "output"
            run_part_b(config, part_a, out, FELLOWS, SQLiteCache(root / "cache.sqlite3"), FakeLLM())
            report = (out / "survey_report.md").read_text(encoding="utf-8")
            self.assertNotIn("延伸维度：开源项目与数据集生态概况", report)
            self.assertNotIn("| 项目 | 平台 |", report)

    def test_ecosystem_and_ablation_markdown_have_closed_tables_and_zero_cn_paren(self) -> None:
        _, _, _, corpus, _ = _load_context()
        auditor = RestraintAuditor(corpus)
        ecosystem = read_json_model(MOCK_DIR / "ecosystem_impact.json", EcosystemImpactResult)
        dirty_art = ecosystem.artifacts[0].model_copy(
            update={
                "description": "支持大模型（LLM）与人工智能（AI）推理\n\n多行说明",
                "note": "遵守边界（R3）与配置（team_phrasing_required）",
            }
        )
        dirty_eco = ecosystem.model_copy(update={"artifacts": [dirty_art, *ecosystem.artifacts[1:]]})
        audit_items = [
            HumanAuditItem(
                evidence_id=f"W1-E{i:02d}",
                target_work_id="W1",
                citing_work_id=f"W1-C{i:02d}",
                citing_title=f"Paper {i}",
                system_category="Background_Mention",
                human_gold_category="Background_Mention",
                category_match=True,
                error_cause=ErrorCauseCode.None_Match,
                audit_notes="人工核查一致。",
            )
            for i in range(1, 36)
        ]
        human_audit = HumanAuditDiffResult(
            sampled_count=35,
            exact_category_matches=35,
            exact_accuracy=1.0,
            self_or_coauthor_count=0,
            error_breakdown={"None_Match": 35, "Survey_Exposition_Overreach": 0},
            items=audit_items,
        )
        sys_metric = AblationSystemMetrics(
            system_id="citeprobe_full",
            system_label_zh="完整系统",
            evaluated_count=35,
            accuracy_7class=0.8,
            macro_f1_7class=0.6,
            positive_precision=0.7,
            positive_recall=0.8,
            positive_f1=0.75,
            resource_separation_f1=0.67,
            verbatim_quote_grounding_rate=1.0,
            hallucinated_or_unverified_rate=0.0,
            prestige_verification_accuracy=0.95,
            restraint_compliance_rate=1.0,
        )
        ablation = AblationBenchmarkResult(
            benchmark_sample_size=35,
            systems=[
                sys_metric.model_copy(
                    update={"system_id": "direct_llm_qa", "system_label_zh": "大模型直接问答"}
                ),
                sys_metric.model_copy(
                    update={"system_id": "s2_snippet_only", "system_label_zh": "仅文献索引短句"}
                ),
                sys_metric,
            ],
            key_findings=["完整系统显著优于无全文基线。"],
        )
        extension = ecosystem_markdown(dirty_eco, human_audit, ablation)
        self.assertEqual(auditor._audit_cn_paren(extension), [])
        self.assertNotIn("None_Match", extension)
        self.assertNotIn("Survey_Exposition_Overreach", extension)
        # Verify GFM table rows are contiguous without blank lines inside tables
        self.assertIsNotNone(re.search(r"\| 项目 \| 平台 \|[^\n]*\n\|[-|]+\|\n\| ECO-01 ", extension))
        self.assertIsNotNone(
            re.search(r"\| 系统方案 \| 评估样本数 \|[^\n]*\n\|[-|]+\|\n\| 大模型直接问答 ", extension)
        )
        # Verify tightened _audit_cn_paren catches 2-char acronyms and underscores
        for bad_cn_paren in (
            "人工智能（AI）",
            "共同作者边界（R3）",
            "字段（team_phrasing_required）",
            "术语（ English ）",
        ):
            self.assertEqual(len(auditor._audit_cn_paren(bad_cn_paren)), 1, bad_cn_paren)


if __name__ == "__main__":
    unittest.main()
