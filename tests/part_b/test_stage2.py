import unittest
import tempfile
from pathlib import Path

from citeprobe.contracts import CitationCategory, ParsedCorpusResult, WorkSelectionResult, read_json_model
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.part_b.prestige_verifier import _name_key, _verify_official_homepage
from citeprobe.infra.cache import SQLiteCache
from citeprobe.contracts import CitingAuthorRaw
from citeprobe.part_b.auditor_and_reporter import _coverage_total, _render_html, _render_markdown
from citeprobe.contracts import CoverageStats, WorkCoverageBreakdown, load_scholar_config
from citeprobe.part_b.verification_agent import _build_mentions, _detect_ambiguity, _slices_text

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "mvp_mock"


class StageTwoTests(unittest.TestCase):
    def test_real_paragraph_number_and_quote_relocation(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        store = CorpusStore(corpus)
        doc = store.get_doc("W1-C01")
        paragraph = doc.paragraphs[1]
        self.assertIn(f"[Para {doc.initial_slices[0].para_idx}]", _slices_text(doc.initial_slices))
        mentions = _build_mentions({"mentions": [{"para_idx": 999, "verbatim_quote": paragraph.text}]}, doc.initial_slices, doc, store, work)
        self.assertEqual(mentions[0].para_idx, paragraph.para_idx)
        self.assertEqual(mentions[0].section_title, paragraph.section_title)

    def test_related_work_background_does_not_expand(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        slice_ = CorpusStore(corpus).get_doc("W1-C01").initial_slices[0].model_copy(update={"section_title": "Related Work"})
        self.assertFalse(_detect_ambiguity([slice_], "Prior work cites Wang et al. for background.", CitationCategory.Background_Mention, work))

    def test_unrelated_citation_in_nearby_paragraph_is_rejected(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        store = CorpusStore(corpus)
        doc = store.get_doc("W1-C01").model_copy(deep=True)
        unrelated = "Other work by Pu et al. (2023) evaluates a different technique."
        doc.paragraphs[0].text = unrelated
        mentions = _build_mentions({"mentions": [{"para_idx": 0, "verbatim_quote": unrelated}]}, doc.initial_slices, doc, store, work)
        self.assertNotIn(unrelated, [m.verbatim_quote for m in mentions])

    def test_name_variants(self):
        self.assertEqual(_name_key("Xiao-Jun Wan"), _name_key("Xiaojun Wan"))
        self.assertEqual(_name_key("Hinrich Schütze"), _name_key("Hinrich Schutze"))
        self.assertEqual(_name_key("Christopher D. Manning"), _name_key("Christopher Manning"))

    def test_official_homepage_cached_and_replay_miss(self):
        author = CitingAuthorRaw(name="Jane Scholar", author_position=1,
            affiliation="https://example.edu/scholar", h_index=50)
        with tempfile.TemporaryDirectory() as directory:
            cache = SQLiteCache(Path(directory) / "cache.sqlite")
            cache.set("official_homepage", cache.make_key(author.affiliation),
                      {"text": "Jane Scholar is an ACL Fellow."})
            self.assertEqual(_verify_official_homepage(author, cache)[1], "ACL Fellow")
            replay = SQLiteCache(Path(directory) / "empty.sqlite", replay_only=True)
            self.assertIsNone(_verify_official_homepage(author, replay))

    def test_coverage_totals(self):
        item = WorkCoverageBreakdown(target_work_id="W1", raw_citation_records=8,
            deduplicated_total=6, selected_for_fulltext=2, skipped_by_budget=4,
            positive_impact_count=1, method_adoption_count=1, method_extension_count=0,
            positive_eval_only_count=0, resource_reuse_only_count=0, background_filtered_count=1,
            negative_filtered_count=0, unknown_no_fulltext_count=0)
        stats = CoverageStats(scholar_name_zh="王瑞", scholar_name_en="Rui Wang",
                              per_work=[item, item.model_copy(update={"target_work_id": "W2"})])
        total = _coverage_total(stats)
        self.assertEqual(total["target_work_id"], "合计")
        self.assertEqual(total["deduplicated_total"], 12)
        self.assertEqual(total["selected_for_fulltext"], 4)
        self.assertEqual(total["positive_impact_count"], 2)
        config = load_scholar_config(ROOT / "configs" / "wang_rui_mvp.yaml")
        self.assertIn("| 合计 | 16 | 12 | 4 |", _render_markdown(config, "", stats, []))
        self.assertIn("<td>合计</td><td>16</td><td>12</td><td>4</td>",
                      _render_html(config, "", stats, [], []))
