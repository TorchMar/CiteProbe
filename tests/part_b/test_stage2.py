import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

from citeprobe.contracts import CitationCategory, ParsedCorpusResult, WorkSelectionResult, read_json_model
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.part_b.prestige_verifier import _name_key, _verify_official_homepage, verify_notable_authors
from citeprobe.infra.cache import SQLiteCache
from citeprobe.contracts import CandidatePoolResult, CitingAuthorRaw, DocParagraph
from citeprobe.part_b.auditor_and_reporter import (
    RestraintAuditor, _coverage_total, _deterministic_section, _render_html, _render_markdown,
)
from citeprobe.contracts import CoverageStats, WorkCoverageBreakdown, load_scholar_config
from citeprobe.part_b.verification_agent import (
    _build_mentions, _detect_ambiguity, _expand_context, _linked_cot_limitation, _slices_text,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "mvp_mock"


class StageTwoTests(unittest.TestCase):
    def test_linked_cot_limitation_requires_target_reference_and_same_task(self):
        store = CorpusStore.from_json(FIXTURES / "parsed_citations.json")
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        method = DocParagraph(
            para_idx=39, section_title="Method",
            text="We utilize the CoT steps in code summarization as previous work does (Wang et al., 2023).",
        )
        result = DocParagraph(
            para_idx=52, section_title="4.1. RQ1",
            text="In code summarization, CoT produced limited gains on reasoning models.",
        )
        anchor = store.get_doc("W1-C01").initial_slices[0].model_copy(update={
            "para_idx": 39, "anchor_text": "Wang et al., 2023", "bib_entry_matched": work.title,
        })
        decision = _linked_cot_limitation(work, [anchor], [method, result])
        self.assertEqual(decision["tentative_category"], CitationCategory.Negative_Or_Limitation.value)
        self.assertEqual([item["para_idx"] for item in decision["mentions"]], [39, 52])
        other_task = result.model_copy(update={"text": result.text.replace("summarization", "generation")})
        self.assertIsNone(_linked_cot_limitation(work, [anchor], [method, other_task]))
        other_reference = anchor.model_copy(update={"bib_entry_matched": "An unrelated CoT paper"})
        self.assertIsNone(_linked_cot_limitation(work, [other_reference], [method, result]))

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
        text = "Prior work cites Wang et al. for background."
        slice_ = CorpusStore(corpus).get_doc("W1-C01").initial_slices[0].model_copy(
            update={"section_title": "Related Work", "initial_text": text}
        )
        self.assertFalse(_detect_ambiguity([slice_], text, CitationCategory.Background_Mention, work))

    def test_intro_background_verbs_do_not_trigger_expansion(self):
        store = CorpusStore.from_json(FIXTURES / "parsed_citations.json")
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        slice_ = store.get_doc("W1-C01").initial_slices[0]
        for text in (
            "Capabilities have been integrated into various aspects of daily life. Earlier models handled summarization [32].",
            "Earlier models employ a variety of methods. LLMs have been effectively employed in tasks such as summarization [32].",
        ):
            with self.subTest(text=text):
                intro = slice_.model_copy(update={"section_title": "Introduction", "anchor_text": "32", "initial_text": text})
                self.assertFalse(_detect_ambiguity([intro], text, CitationCategory.Background_Mention, work))
                self.assertFalse(_detect_ambiguity([intro, intro.model_copy(update={"section_title": ""})],
                                                   text * 2, CitationCategory.Method_Adoption, work))

    def test_expansion_and_verbatim_fallback_keep_experimental_evidence(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        doc = corpus.documents[0]
        doc.paragraphs = [
            DocParagraph(para_idx=39, section_title="Method", text="We use the efﬁcient technique [32]. Other work uses benchmarks [12]."),
            DocParagraph(para_idx=40, section_title="Method", text="Earlier work by Kocmi and Federmann (2023) reported a different result."),
            DocParagraph(para_idx=41, section_title="Method", text="Other benchmark scores include 32 percent [15]."),
            DocParagraph(para_idx=52, section_title="4.1. RQ1", text="The CoT baseline shows diminishing returns on newer models."),
        ]
        doc.initial_slices = [doc.initial_slices[0].model_copy(update={
            "para_idx": 39, "anchor_text": "32", "initial_text": doc.paragraphs[0].text,
        })]
        store = CorpusStore(corpus)
        expanded = _expand_context(store, doc.citing_work_id, doc.initial_slices, work)
        self.assertIn(52, [p.para_idx for p in expanded])
        quotes = [
            (999, "We use the efficient technique [32]."),
            (39, "Other work uses benchmarks [12]."),
            (40, doc.paragraphs[1].text),
            (41, doc.paragraphs[2].text),
            (52, "The CoT baseline ... on newer models."),
        ]
        mentions = _build_mentions(
            {"mentions": [{"para_idx": i, "verbatim_quote": q} for i, q in quotes]},
            doc.initial_slices, doc, store, work, expanded_paras=expanded,
        )
        self.assertEqual([(m.para_idx, m.verbatim_quote, m.was_expanded) for m in mentions], [
            (39, "We use the efﬁcient technique [32].", False),
            (52, doc.paragraphs[3].text, True),
        ])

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
        self.assertEqual(_name_key("C.D. Manning"), _name_key("C. Manning"))
        self.assertNotEqual(_name_key("A. de Rijke"), _name_key("M. de Rijke"))

    def test_real_snapshot_hits_and_locks_coauthors(self):
        pool = read_json_model(FIXTURES / "citing_candidates.json", CandidatePoolResult)
        authors = [
            CitingAuthorRaw(name=name, affiliation=affiliation, author_position=index)
            for index, (name, affiliation) in enumerate([
                ("Cheng-Qing Zong", "Institute of Automation, Chinese Academy of Sciences"),
                ("Yue Zhang", "Westlake University"),
                ("Hinrich Schutze", "LMU Munich"),
                ("A. de Rijke", "University of Amsterdam"),
            ], 1)
        ]
        with tempfile.TemporaryDirectory() as directory:
            notable, _ = verify_notable_authors(
                pool.candidates[0].model_copy(update={"authors": authors}),
                ROOT / "data/fellows_snapshot_seed.json",
                SQLiteCache(Path(directory) / "cache.sqlite", replay_only=True),
            )
        self.assertEqual([author.name for author in notable], [author.name for author in authors[:3]])
        self.assertTrue(all(author.team_phrasing_required for author in notable))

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

    def test_homepage_discovery_validates_redirect_and_attribution_in_replay(self):
        author = CitingAuthorRaw(name="Jane Scholar", author_position=1,
                                 affiliation="University", h_index=50, s2_author_id="123")
        endpoint = "https://api.semanticscholar.org/graph/v1/author/123?fields=homepage"
        url = "https://example.edu.cn/people/jane"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.sqlite"
            cache = SQLiteCache(path)
            with patch("citeprobe.part_b.prestige_verifier.httpx.get", side_effect=[
                httpx.Response(200, json={"homepage": url}, request=httpx.Request("GET", endpoint)),
                httpx.Response(301, headers={"Location": "/people/jane/"}, request=httpx.Request("GET", url)),
                httpx.Response(200, text="<p>Jane Scholar is an ACL Fellow.</p>", request=httpx.Request("GET", url + "/")),
            ]) as get:
                self.assertEqual(_verify_official_homepage(author, cache),
                                 (url + "/", "ACL Fellow", "Jane Scholar is an ACL Fellow"))
                self.assertEqual(get.call_count, 3)
            replay = SQLiteCache(path, replay_only=True)
            with patch("citeprobe.part_b.prestige_verifier.httpx.get") as get:
                self.assertIsNotNone(_verify_official_homepage(author, replay))
                get.assert_not_called()
            cache.set("official_homepage", cache.make_key(url),
                      {"text": "Jane Scholar interviewed ACL Fellow Alex Doe."})
            self.assertIsNone(_verify_official_homepage(author, replay))

    def test_coverage_totals(self):
        item = WorkCoverageBreakdown(target_work_id="W1", raw_citation_records=8,
            deduplicated_total=6, selected_for_fulltext=2, skipped_by_budget=4,
            positive_impact_count=1, method_adoption_count=1, method_extension_count=0,
            positive_eval_only_count=0, resource_reuse_only_count=0, background_filtered_count=1,
            negative_filtered_count=0, unknown_no_fulltext_count=0)
        items = [item.model_copy(update={"target_work_id": f"W{i}"}) for i in range(1, 5)]
        stats = CoverageStats(scholar_name_zh="王瑞", scholar_name_en="Rui Wang", per_work=items)
        total = _coverage_total(stats)
        self.assertEqual(total["target_work_id"], "合计")
        self.assertEqual(total["deduplicated_total"], 24)
        self.assertEqual(total["selected_for_fulltext"], 8)
        self.assertEqual(total["positive_impact_count"], 4)
        config = load_scholar_config(ROOT / "configs" / "wang_rui_mvp.yaml")
        work = read_json_model(FIXTURES / "representative_works.json", WorkSelectionResult).representative_works[0]
        body = "\n".join(
            _deterministic_section(work.model_copy(update={"work_id": b.target_work_id}), b, [])
            for b in items
        )
        auditor = RestraintAuditor(CorpusStore.from_json(FIXTURES / "parsed_citations.json"))
        self.assertEqual(auditor.audit(body, []), [])
        self.assertIn("| 合计 | 32 | 24 | 8 |", _render_markdown(config, body, stats, []))
        self.assertIn("<td>合计</td><td>32</td><td>24</td><td>8</td>",
                      _render_html(config, body, stats, [], []))
