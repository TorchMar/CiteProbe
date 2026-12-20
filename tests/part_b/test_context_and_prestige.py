import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from citeprobe.contracts import (
    AuthorRole,
    CandidatePoolResult,
    CitationCategory,
    CitingAuthorRaw,
    CoverageStats,
    DocParagraph,
    EvidenceRecord,
    NotableAuthor,
    ParsedCorpusResult,
    TriggerCode,
    VerificationStatus,
    WorkCoverageBreakdown,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.reporting.auditor_and_reporter import (
    RestraintAuditor,
    _coverage_total,
    _deterministic_section,
    _render_html,
    _render_markdown,
)
from citeprobe.verification.prestige_verifier import (
    _HOMEPAGE_MAX_BYTES,
    _cached_lookup,
    _fetch_homepage,
    _name_key,
    _name_pattern,
    _s2_homepage,
    _verify_official_homepage,
    verify_notable_authors,
)
from citeprobe.verification.verification_agent import (
    _CITATION_RE,
    _build_mentions,
    _detect_ambiguity,
    _expand_context,
    _matches_anchor,
    _process_candidate,
    _slices_text,
    _target_surnames,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "mvp_mock"


class ContextAndPrestigeTests(unittest.TestCase):
    def test_page_number_is_not_a_fallback_quote(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        doc = corpus.documents[0]
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        doc.paragraphs = [DocParagraph(para_idx=133, section_title="Experiments", text="9566")]
        slices = [
            doc.initial_slices[0].model_copy(
                update={"para_idx": 133, "initial_text": "9566", "anchor_text": ""}
            )
        ]
        self.assertEqual(_build_mentions({}, slices, doc, CorpusStore(corpus), work), [])
        doc.initial_slices = []
        doc.paragraphs[0].text = "We used a public test set for evaluation."
        self.assertEqual(_build_mentions({}, slices, doc, CorpusStore(corpus), work), [])

    def test_comparison_and_shared_metrics_do_not_prove_method_use(self):
        from citeprobe.contracts import MentionItem
        from citeprobe.verification.verification_agent import _method_boundary

        mentions = [
            MentionItem(
                section_title="Compared Methods",
                location_label="Para 4",
                para_idx=4,
                verbatim_quote="Alpha [4]: We use a scorer to run the baseline.",
            ),
            MentionItem(
                section_title="Evaluation Metrics",
                location_label="Para 5",
                para_idx=5,
                verbatim_quote="We adopt automatic metrics widely used in translation [4].",
            ),
        ]
        self.assertEqual(
            _method_boundary("Experiment", mentions, ["[4]"], [])[0], CitationCategory.Negative_Or_Limitation
        )
        mentions.append(
            MentionItem(
                section_title="Method",
                location_label="Para 6",
                para_idx=6,
                verbatim_quote="We extend Alpha [4] to a new task.",
            )
        )
        self.assertIsNone(_method_boundary("Experiment", mentions, ["[4]"], []))

    def test_wikidata_block_is_not_a_cached_negative_or_shared_across_surveys(self):
        from citeprobe.verification.prestige_verifier import _fetch_wikidata_json

        url = "https://www.wikidata.org/w/api.php"
        request = httpx.Request("GET", url)
        ns = "prestige_wd_search"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch(
                "citeprobe.verification.prestige_verifier.httpx.get",
                side_effect=[
                    httpx.Response(403, request=request),
                    httpx.Response(200, json={"search": []}, request=request),
                ],
            ) as get,
        ):
            db = Path(directory) / "cache.sqlite"
            cache = SQLiteCache(db)
            self.assertEqual(_cached_lookup(cache, ns, url, _fetch_wikidata_json), {})
            self.assertIsNone(cache.get(ns, cache.make_key(url)))
            self.assertEqual(_cached_lookup(cache, ns, url, _fetch_wikidata_json), {})
            self.assertEqual(get.call_count, 1)
            cache.set(ns, cache.make_key(url), {})  # old blocked entry
            self.assertEqual(_cached_lookup(SQLiteCache(db), ns, url, _fetch_wikidata_json), {"search": []})

    def test_acl_directory_needs_a_unique_name_and_matching_institution(self):
        from citeprobe.verification.prestige_verifier import _fetch_acl_directory, _match_acl_directory

        url = "https://www.aclweb.org/aclwiki/ACL_Fellows"
        page = (
            '<div class="mw-parser-output"><h2>2024 Fellows</h2><ul><li>Jane Scholar'
            "<ul><li>Example University</li><li>For contributions to NLP.</li></ul></li></ul></div>"
        )
        with patch(
            "citeprobe.verification.prestige_verifier.httpx.get",
            return_value=httpx.Response(200, text=page, request=httpx.Request("GET", url)),
        ):
            directory = _fetch_acl_directory(url)
        author = CitingAuthorRaw(name="Jane Scholar", author_position=1, affiliation="Example University")
        match = _match_acl_directory(author, directory)
        self.assertEqual(match["official_verification_url"], url + "#2024_Fellows")
        for org in ("", "Other University", "NotExample University"):
            self.assertIsNone(_match_acl_directory(author.model_copy(update={"affiliation": org}), directory))
        directory["jane scholar"] *= 2
        self.assertIsNone(_match_acl_directory(author, directory))

    def test_only_frozen_replay_preserves_cached_rationale_without_quotes(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        candidate = read_json_model(FIXTURES / "citing_candidates.json", CandidatePoolResult).candidates[0]
        verdict = {"tentative_category": "Background_Mention", "decision_rationale": "历史证据卡原文"}
        with (
            patch("citeprobe.verification.verification_agent._call_classifier", return_value=verdict),
            patch("citeprobe.verification.verification_agent._build_mentions", return_value=[]),
            patch("citeprobe.verification.verification_agent.verify_notable_authors", return_value=([], [])),
        ):
            for frozen in (True, False):
                record, _ = _process_candidate(
                    candidate, work, CorpusStore(corpus), Path(), None, None, {}, legacy_frozen=frozen
                )
                self.assertEqual(record.decision_rationale == verdict["decision_rationale"], frozen)
                self.assertFalse(record.included_in_positive_impact)

    def test_verified_quotes_separate_exposition_comparison_and_new_use(self):
        for title, section, quote, expected in [
            (
                "A Survey of Prompting",
                "Techniques",
                "Lee et al. (2023) report gains across 11 languages.",
                CitationCategory.Background_Mention,
            ),
            (
                "Matching",
                "Comparison with variants",
                "The existing method [13] employs pooling.",
                CitationCategory.Negative_Or_Limitation,
            ),
            (
                "Matching",
                "Results",
                "We use Alpha [13] as a baseline.",
                CitationCategory.Negative_Or_Limitation,
            ),
            (
                "A Survey with Experiments",
                "Method",
                "We extend Alpha [13] to new languages.",
                CitationCategory.Method_Extension,
            ),
        ]:
            with self.subTest(quote=quote):
                corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
                doc = corpus.documents[0]
                work = read_json_model(
                    FIXTURES / "representative_works.json", WorkSelectionResult
                ).representative_works[0]
                candidate = read_json_model(
                    FIXTURES / "citing_candidates.json", CandidatePoolResult
                ).candidates[0]
                candidate.canonical_title = title
                doc.paragraphs = [DocParagraph(para_idx=1, section_title=section, text=quote)]
                doc.initial_slices = [
                    doc.initial_slices[0].model_copy(
                        update={
                            "para_idx": 1,
                            "section_title": section,
                            "initial_text": quote,
                            "anchor_text": "[13]" if "[13]" in quote else "Lee et al. (2023)",
                        }
                    )
                ]
                verdict = {
                    "tentative_category": "Method_Extension",
                    "secondary_positive_evaluation": True,
                    "mentions": [{"para_idx": 1, "verbatim_quote": quote}],
                }
                with (
                    patch("citeprobe.verification.verification_agent._call_classifier", return_value=verdict),
                    patch(
                        "citeprobe.verification.verification_agent.verify_notable_authors",
                        return_value=([], []),
                    ),
                ):
                    record, traces = _process_candidate(
                        candidate, work, CorpusStore(corpus), Path(), None, None, {}
                    )
                self.assertEqual(record.citation_category, expected)
                if expected != CitationCategory.Method_Extension:
                    self.assertFalse(record.included_in_positive_impact)
                    self.assertFalse(record.secondary_positive_evaluation)
                    self.assertIn(expected.value, traces[-1].action_result)

    def test_method_and_comparison_slices_without_results_trigger_expansion(self):
        slice_ = CorpusStore.from_json(FIXTURES / "parsed_citations.json").get_initial_slices("W1-C04")[0]
        details = (
            " All prompts and preprocessing settings are held fixed across these runs. "
            "The experimental protocol uses identical input documents and generation settings "
            "for each model to ensure consistent comparisons."
        )
        for category in (CitationCategory.Method_Extension, CitationCategory.Method_Adoption):
            for sentence in (
                "We utilize the CoT steps for summarization [6].",
                "We compare three baselines, including the cited approach [6].",
            ):
                with self.subTest(category=category, sentence=sentence):
                    text = sentence + details
                    method = slice_.model_copy(
                        update={"section_title": "Method", "anchor_text": "[6]", "initial_text": text}
                    )
                    self.assertTrue(_detect_ambiguity([method], text, category))
                    for section in (
                        "Results",
                        "4.1 RQ2",
                        "4.1 Evaluation Benchmarks",
                        "Analysis",
                        "Discussion",
                        "Findings",
                    ):
                        result = method.model_copy(update={"section_title": section})
                        self.assertFalse(_detect_ambiguity([method, result], text, category), section)
                    other = method.model_copy(update={"anchor_text": "[2]"})
                    self.assertFalse(_detect_ambiguity([other], text, category))

    def test_expanded_classification_is_not_overwritten_by_no_diminishing_returns(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        doc = next(d for d in corpus.documents if d.citing_work_id == "W1-C04")
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        pool = read_json_model(FIXTURES / "citing_candidates.json", CandidatePoolResult)
        candidate = next(c for c in pool.candidates if c.citing_work_id == doc.citing_work_id)
        method = DocParagraph(
            para_idx=39,
            section_title="Method",
            text="We utilize the CoT steps in code summarization as previous work does (Wang et al., 2023).",
        )
        result = DocParagraph(
            para_idx=52,
            section_title="4.1. RQ1",
            text="In code summarization, CoT showed no diminishing returns on reasoning models.",
        )
        doc.paragraphs = [method, result]
        doc.initial_slices = [
            doc.initial_slices[0].model_copy(
                update={
                    "para_idx": method.para_idx,
                    "section_title": method.section_title,
                    "initial_text": method.text,
                    "anchor_text": "Wang et al., 2023",
                    "bib_entry_matched": work.title,
                }
            )
        ]
        with (
            patch(
                "citeprobe.verification.verification_agent._call_classifier",
                side_effect=[
                    {"tentative_category": "Method_Adoption"},
                    {"tentative_category": "Background_Mention"},
                ],
            ) as classifier,
            patch("citeprobe.verification.verification_agent.verify_notable_authors", return_value=([], [])),
        ):
            record, traces = _process_candidate(candidate, work, CorpusStore(corpus), Path(), None, None, {})
        self.assertEqual([t.trigger_code for t in traces], [TriggerCode.T2_Context_Expansion])
        self.assertEqual([call.kwargs["tier"] for call in classifier.call_args_list], ["fast", "reason"])
        self.assertIn(result.text, classifier.call_args.args[3])
        self.assertEqual(record.citation_category, CitationCategory.Background_Mention)

    def test_citation_anchors_match_brackets_dash_variants_and_author_year(self):
        for text in ("mechanism[6]", "mechanism[5–7]", "mechanism[5−7]", "mechanism[5—7]"):
            self.assertTrue(_matches_anchor(text, " ([6]) "), text)
        self.assertFalse(_matches_anchor("mechanism[16]", "[6]"))
        self.assertTrue(_matches_anchor("mechanism[10 − 14]", "[10-14]"))
        self.assertFalse(_matches_anchor("mechanism[110-140]", "[10-14]"))
        self.assertTrue(_matches_anchor("mechanism(10, 14)", "[10,14]"))
        for text in ("Zhang et al. (2020)", "(Zhang et al., 2020)"):
            self.assertTrue(_matches_anchor(text, "(Zhang et al., 2020)"))
        self.assertTrue(_matches_anchor("Manning (2020)", "(Manning, 2020)"))
        self.assertTrue(_matches_anchor("Schütze and Manning (2020)", "[Schütze and Manning, 2020]"))
        self.assertFalse(_matches_anchor("Wang et al. (2020)", "(Zhang et al., 2020)"))
        self.assertTrue(_matches_anchor("foo+tag", "(+tag)"))
        self.assertFalse(_matches_anchor("foo+tags", "(+tag)"))
        self.assertFalse(_matches_anchor("anything", "([ ])"))
        slice_ = CorpusStore.from_json(FIXTURES / "parsed_citations.json").get_initial_slices("W1-C01")[0]
        slice_ = slice_.model_copy(update={"anchor_text": "[(Zhang et al., 2020)]"})
        self.assertEqual(_target_surnames(None, [slice_], ""), ["Zhang"])

    def test_citation_detection_distinguishes_surnames_from_prose(self):
        for text in (
            "Kocmi and Federmann (2023)",
            "Schütze and Manning, 2020",
            "McDonald and Pereira (2006)",
            "ZHANG ET AL. (2020)",
        ):
            self.assertIsNotNone(_CITATION_RE.search(text), text)
        for text in (
            "WMT21 and WMT 2022",
            "WMT and IWSLT 2022",
            "WMTÉ and IWSLTÉ 2022",
            "benchmarks and models 2023",
        ):
            self.assertIsNone(_CITATION_RE.search(text), text)

    def test_expansion_prioritizes_distant_paragraph_with_slice_anchor(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        doc = corpus.documents[0]
        doc.paragraphs = [
            DocParagraph(para_idx=i, section_title="Results", text="Benchmark results for each trial.")
            for i in range(11)
        ] + [DocParagraph(para_idx=11, section_title="Results", text="Results for the cited mechanism[6].")]
        slice_ = doc.initial_slices[0].model_copy(update={"para_idx": 0, "anchor_text": "[6]"})
        expanded = _expand_context(CorpusStore(corpus), doc.citing_work_id, [slice_])
        self.assertEqual([p.para_idx for p in expanded], [*range(10), 11])

    def test_multi_slice_expansion_caps_context_and_keeps_result_evidence(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        work = work.model_copy(update={"core_method_anchors": ["chain-of-thought"]})
        doc = corpus.documents[0]
        slice_indices = (2, 7, 12, 17, 22, 27, 32, 39)
        sections = {
            2: "Introduction",
            7: "Introduction",
            12: "Related Work",
            17: "Related Work",
            22: "Experimental Setup",
            27: "Experimental Setup",
            32: "Experimental Setup",
            39: "Method",
            **dict.fromkeys(range(41, 52), "Results"),
            56: "4.1. RQ1",
            57: "4.1. RQ1",
        }
        texts = {
            39: "We utilize the CoT steps for summarization [6].",
            56: "CoT improves summarization on the benchmark.",
            57: "CoT also improves performance on the held-out split.",
        }
        doc.paragraphs = [
            DocParagraph(
                para_idx=i,
                section_title=sections.get(i, "Background"),
                text=texts.get(i, "Details of the citing study."),
            )
            for i in range(60)
        ]
        template = doc.initial_slices[0]
        doc.initial_slices = [
            template.model_copy(
                update={
                    "para_idx": i,
                    "section_title": sections[i],
                    "initial_text": doc.paragraphs[i].text,
                    "anchor_text": "[6]",
                }
            )
            for i in slice_indices
        ]

        expanded = _expand_context(CorpusStore(corpus), doc.citing_work_id, doc.initial_slices, work)
        indices = [p.para_idx for p in expanded]
        self.assertLessEqual(len(indices), 14)
        self.assertTrue({39, 56, 57}.issubset(indices))
        self.assertTrue({2, 7, 12, 17}.isdisjoint(indices))

    def test_real_paragraph_number_and_quote_relocation(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        store = CorpusStore(corpus)
        doc = store.get_doc("W1-C01")
        paragraph = doc.paragraphs[1]
        self.assertIn(f"[Para {doc.initial_slices[0].para_idx}]", _slices_text(doc.initial_slices))
        mentions = _build_mentions(
            {"mentions": [{"para_idx": 999, "verbatim_quote": paragraph.text}]},
            doc.initial_slices,
            doc,
            store,
            work,
        )
        self.assertEqual(mentions[0].para_idx, paragraph.para_idx)
        self.assertEqual(mentions[0].section_title, paragraph.section_title)

    def test_related_work_background_does_not_expand(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        text = "Prior work cites Wang et al. for background."
        slice_ = (
            CorpusStore(corpus)
            .get_doc("W1-C01")
            .initial_slices[0]
            .model_copy(update={"section_title": "Related Work", "initial_text": text})
        )
        self.assertFalse(_detect_ambiguity([slice_], text, CitationCategory.Background_Mention, work))

    def test_intro_background_verbs_do_not_trigger_expansion(self):
        store = CorpusStore.from_json(FIXTURES / "parsed_citations.json")
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        slice_ = store.get_doc("W1-C01").initial_slices[0]
        for text in (
            "Capabilities have been integrated into various aspects of daily life. Earlier models handled summarization [32].",
            "Earlier models employ a variety of methods. LLMs have been effectively employed in tasks such as summarization [32].",
        ):
            with self.subTest(text=text):
                intro = slice_.model_copy(
                    update={"section_title": "Introduction", "anchor_text": "32", "initial_text": text}
                )
                self.assertFalse(_detect_ambiguity([intro], text, CitationCategory.Background_Mention, work))
                self.assertFalse(
                    _detect_ambiguity(
                        [intro, intro.model_copy(update={"section_title": ""})],
                        text * 2,
                        CitationCategory.Method_Adoption,
                        work,
                    )
                )

    def test_expansion_and_verbatim_fallback_keep_experimental_evidence(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        doc = corpus.documents[0]
        doc.paragraphs = [
            DocParagraph(
                para_idx=39,
                section_title="Method",
                text="We use the efﬁcient technique [32]. Other work uses benchmarks [12].",
            ),
            DocParagraph(
                para_idx=40,
                section_title="Method",
                text="Earlier work by Kocmi and Federmann (2023) reported a different result.",
            ),
            DocParagraph(
                para_idx=41, section_title="Method", text="Other benchmark scores include 32 percent [15]."
            ),
            DocParagraph(
                para_idx=52,
                section_title="4.1. RQ1",
                text="The CoT baseline shows diminishing returns on newer models.",
            ),
        ]
        doc.initial_slices = [
            doc.initial_slices[0].model_copy(
                update={
                    "para_idx": 39,
                    "anchor_text": "32",
                    "initial_text": doc.paragraphs[0].text,
                }
            )
        ]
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
            doc.initial_slices,
            doc,
            store,
            work,
            expanded_paras=expanded,
        )
        self.assertEqual(
            [(m.para_idx, m.verbatim_quote, m.was_expanded) for m in mentions],
            [
                (39, "We use the efﬁcient technique [32].", False),
                (52, doc.paragraphs[3].text, True),
            ],
        )

    def test_unrelated_citation_in_nearby_paragraph_is_rejected(self):
        corpus = read_json_model(FIXTURES / "parsed_citations.json", ParsedCorpusResult)
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        store = CorpusStore(corpus)
        doc = store.get_doc("W1-C01").model_copy(deep=True)
        unrelated = "Other work by Pu et al. (2023) evaluates a different technique."
        doc.paragraphs[0].text = unrelated
        mentions = _build_mentions(
            {"mentions": [{"para_idx": 0, "verbatim_quote": unrelated}]}, doc.initial_slices, doc, store, work
        )
        self.assertNotIn(unrelated, [m.verbatim_quote for m in mentions])

    def test_name_variants(self):
        self.assertEqual(_name_key("Xiao-Jun Wan"), _name_key("Xiaojun Wan"))
        self.assertEqual(_name_key("Hinrich Schütze"), _name_key("Hinrich Schutze"))
        self.assertEqual(_name_key("Christopher D. Manning"), _name_key("Christopher Manning"))
        self.assertEqual(_name_key("C.D. Manning"), _name_key("C. Manning"))
        self.assertNotEqual(_name_key("A. de Rijke"), _name_key("M. de Rijke"))

    def test_dotted_initials_match_in_prose_and_coauthor_audit(self):
        store = CorpusStore.from_json(FIXTURES / "parsed_citations.json")
        doc = store.get_doc("W1-C01")
        author = NotableAuthor(
            name="M. Lapata",
            author_role=AuthorRole.first,
            honor_title="ACL Fellow",
            verification_source_type="official_homepage",
            verification_url="https://example.edu/author",
            verification_snippet="Elected ACL Fellow.",
        )
        record = EvidenceRecord(
            evidence_id="W1-E01",
            target_work_id=doc.target_work_id,
            citing_work_id=doc.citing_work_id,
            citing_title="Citing paper",
            citing_year=2024,
            merged_versions=[{"source": "s2"}],
            version_read=doc.version_read,
            verification_status=VerificationStatus.Verified_FullText,
            citation_category=CitationCategory.Background_Mention,
            included_in_positive_impact=False,
            decision_rationale="The citation appears in background.",
            notable_authors=[author],
        )
        auditor = RestraintAuditor(store)
        for name, matches, misses in (
            ("M. Lapata", ("M. Lapata", "M Lapata", "M. Lapata认为"), ("My Lapata",)),
            ("C. D. Manning", ("C. D. Manning", "C.D. Manning", "C. Manning"), ("Carl Manning",)),
            ("C.D. Manning", ("C. D. Manning", "C.D. Manning", "C. Manning"), ("Carl Manning",)),
            ("M. de Rijke", ("M. de Rijke", "M de Rijke"), ("A. de Rijke",)),
            ("Chengqing Zong", ("Cheng-Qing Zong",), ()),
            ("Christopher D. Manning", ("Christopher Manning",), ()),
        ):
            author.name = name
            for text in (*matches, *misses):
                with self.subTest(name=name, text=text):
                    self.assertEqual(
                        bool(re.search(_name_pattern(name), text, re.IGNORECASE)), text in matches
                    )
                    violations = auditor.audit(f"{text}认为该结论成立。", [record])
                    self.assertEqual(any(v.rule_id == "AUD-COAUTHOR" for v in violations), text in matches)

    def test_real_snapshot_hits_and_locks_coauthors(self):
        pool = read_json_model(FIXTURES / "citing_candidates.json", CandidatePoolResult)
        authors = [
            CitingAuthorRaw(name=name, affiliation=affiliation, author_position=index)
            for index, (name, affiliation) in enumerate(
                [
                    ("Cheng-Qing Zong", "Institute of Automation, Chinese Academy of Sciences"),
                    ("Yue Zhang", "Westlake University"),
                    ("Hinrich Schutze", "LMU Munich"),
                    ("A. de Rijke", "University of Amsterdam"),
                ],
                1,
            )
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
        author = CitingAuthorRaw(
            name="Jane Scholar", author_position=1, affiliation="https://example.edu/scholar", h_index=50
        )
        with tempfile.TemporaryDirectory() as directory:
            cache = SQLiteCache(Path(directory) / "cache.sqlite")
            cache.set(
                "official_homepage",
                cache.make_key(author.affiliation),
                {"text": "Jane Scholar is an ACL Fellow."},
            )
            self.assertEqual(_verify_official_homepage(author, cache)[1], "ACL Fellow")
            replay = SQLiteCache(Path(directory) / "empty.sqlite", replay_only=True)
            self.assertIsNone(_verify_official_homepage(author, replay))

    def test_homepage_discovery_validates_redirect_and_attribution_in_replay(self):
        author = CitingAuthorRaw(
            name="Jane Scholar", author_position=1, affiliation="University", h_index=50, s2_author_id="123"
        )
        endpoint = "https://api.semanticscholar.org/graph/v1/author/123?fields=homepage"
        url = "https://example.edu.cn/people/jane"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.sqlite"
            cache = SQLiteCache(path)
            with patch(
                "citeprobe.verification.prestige_verifier.httpx.get",
                side_effect=[
                    httpx.Response(200, json={"homepage": url}, request=httpx.Request("GET", endpoint)),
                    httpx.Response(
                        301, headers={"Location": "/people/jane/"}, request=httpx.Request("GET", url)
                    ),
                    httpx.Response(
                        200,
                        text="<p>Jane Scholar is an ACL Fellow.</p>",
                        headers={"content-type": "text/html; charset=utf-8"},
                        request=httpx.Request("GET", url + "/"),
                    ),
                ],
            ) as get:
                self.assertEqual(
                    _verify_official_homepage(author, cache),
                    (url + "/", "ACL Fellow", "Jane Scholar is an ACL Fellow"),
                )
                self.assertEqual(get.call_count, 3)
            replay = SQLiteCache(path, replay_only=True)
            with patch("citeprobe.verification.prestige_verifier.httpx.get") as get:
                self.assertIsNotNone(_verify_official_homepage(author, replay))
                get.assert_not_called()
            cache.set(
                "official_homepage",
                cache.make_key(url),
                {"text": "Jane Scholar interviewed ACL Fellow Alex Doe."},
            )
            self.assertIsNone(_verify_official_homepage(author, replay))

    def test_homepage_transient_failures_are_retried_and_definitive_misses_cached(self):
        for fetch, namespace, url in (
            (
                _s2_homepage,
                "s2_author_homepage",
                "https://api.semanticscholar.org/graph/v1/author/123?fields=homepage",
            ),
            (_fetch_homepage, "official_homepage", "https://example.edu/author"),
        ):
            with self.subTest(namespace=namespace), tempfile.TemporaryDirectory() as directory:
                cache = SQLiteCache(Path(directory) / "cache.sqlite")
                key = cache.make_key(url)
                request = httpx.Request("GET", url)
                with (
                    patch("citeprobe.verification.prestige_verifier._S2_LIMITER.wait") as wait,
                    patch(
                        "citeprobe.verification.prestige_verifier.httpx.get",
                        side_effect=[
                            httpx.Response(429, request=request),
                            httpx.Response(500, request=request),
                            httpx.ReadTimeout("Timed out", request=request),
                            httpx.Response(404, request=request),
                        ],
                    ) as get,
                ):
                    for _ in range(3):
                        self.assertEqual(_cached_lookup(cache, namespace, url, fetch), {})
                        self.assertIsNone(cache.get(namespace, key))
                    self.assertEqual(_cached_lookup(cache, namespace, url, fetch), {})
                    self.assertEqual(cache.get(namespace, key), {})
                    self.assertEqual(_cached_lookup(cache, namespace, url, fetch), {})
                    self.assertEqual(get.call_count, 4)
                    self.assertEqual(wait.call_count, 4 if fetch is _s2_homepage else 0)

    def test_empty_s2_homepage_is_cached(self):
        url = "https://api.semanticscholar.org/graph/v1/author/123?fields=homepage"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("citeprobe.verification.prestige_verifier._S2_LIMITER.wait") as wait,
            patch(
                "citeprobe.verification.prestige_verifier.httpx.get",
                return_value=httpx.Response(200, json={"homepage": ""}),
            ) as get,
        ):
            cache = SQLiteCache(Path(directory) / "cache.sqlite")
            for _ in range(2):
                self.assertEqual(_cached_lookup(cache, "s2_author_homepage", url, _s2_homepage), {})
            self.assertEqual(cache.get("s2_author_homepage", cache.make_key(url)), {})
            wait.assert_called_once_with()
            get.assert_called_once()

    def test_homepage_rejects_non_html_and_oversized_content(self):
        for headers, content in (
            ({}, b"<p>Missing type</p>"),
            ({"content-type": "application/pdf"}, b"<p>Wrong type</p>"),
            ({"content-type": "text/html", "content-length": str(_HOMEPAGE_MAX_BYTES + 1)}, b"Short body"),
            ({"content-type": "text/html", "content-length": "10"}, b"x" * (_HOMEPAGE_MAX_BYTES + 1)),
        ):
            with (
                self.subTest(headers=headers),
                patch(
                    "citeprobe.verification.prestige_verifier.httpx.get",
                    return_value=httpx.Response(200, content=content, headers=headers),
                ),
            ):
                self.assertEqual(_fetch_homepage("https://example.edu/author"), {})

    def test_coverage_totals(self):
        item = WorkCoverageBreakdown(
            target_work_id="W1",
            raw_citation_records=8,
            deduplicated_total=6,
            selected_for_fulltext=2,
            skipped_by_budget=4,
            positive_impact_count=1,
            method_adoption_count=1,
            method_extension_count=0,
            positive_eval_only_count=0,
            resource_reuse_only_count=0,
            background_filtered_count=1,
            negative_filtered_count=0,
            unknown_no_fulltext_count=0,
        )
        items = [item.model_copy(update={"target_work_id": f"W{i}"}) for i in range(1, 5)]
        stats = CoverageStats(scholar_name_zh="王瑞", scholar_name_en="Rui Wang", per_work=items)
        total = _coverage_total(stats)
        self.assertEqual(total["target_work_id"], "合计")
        self.assertEqual(total["deduplicated_total"], 24)
        self.assertEqual(total["selected_for_fulltext"], 8)
        self.assertEqual(total["positive_impact_count"], 4)
        config = load_scholar_config(ROOT / "configs" / "wang_rui_mvp.yaml")
        work = read_json_model(
            FIXTURES / "representative_works.json", WorkSelectionResult
        ).representative_works[0]
        body = "\n".join(
            _deterministic_section(work.model_copy(update={"work_id": b.target_work_id}), b, [])
            for b in items
        )
        auditor = RestraintAuditor(CorpusStore.from_json(FIXTURES / "parsed_citations.json"))
        self.assertEqual(auditor.audit(body, []), [])
        self.assertIn("| 合计 | 32 | 24 | 8 |", _render_markdown(config, body, stats, []))
        self.assertIn(
            "<td>合计</td><td>32</td><td>24</td><td>8</td>", _render_html(config, body, stats, [], [])
        )
