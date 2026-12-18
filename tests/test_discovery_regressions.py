"""Regression cases for evidence attribution and autonomous sampling."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from citeprobe.contracts import CitationCategory as C
from citeprobe.contracts import CitingAuthorRaw, RepresentativeWork
from citeprobe.discovery import scholar_profiler as sp
from citeprobe.reporting.dashboard import detect_coauthor_overlap, unmatched_label
from citeprobe.retrieval import citation_collector as cc
from citeprobe.retrieval._text import _author_year_pattern, _pdf_structure
from citeprobe.verification import prestige_verifier as pv
from citeprobe.verification import verification_agent as va


class DiscoveryRegression(TestCase):
    def setUp(self):
        self.work = RepresentativeWork(
            work_id="W1",
            title="Graph Parsing",
            year=2024,
            venue="ACL",
            doi="10.1000/test",
            first_author_surname="He",
            selection_rationale="test",
            core_method_anchors=["ParserX"],
        )

    def test_restriction_needs_word_boundaries_and_target_resource(self):
        signal = va._explicit_resource_only
        self.assertFalse(signal("We design a dataset for commonly used statistical functions."))
        self.assertFalse(signal("We only use OtherSet for evaluation.", resources=["OurSet"]))
        self.assertFalse(signal("We only use their dataset.", resources=[]))
        self.assertTrue(signal("We only use the OurSet dataset.", resources=["OurSet"]))

    def test_fuzzy_title_needs_first_author(self):
        from citeprobe.retrieval._text import _matches_reference

        self.work.title = "Spatial-Spectral Transformer for Hyperspectral Image Classification"
        title = "Local enhanced spectral-spatial transformer for hyperspectral image classification, 2024"
        self.assertFalse(_matches_reference("[84] J. Zou, W. He, " + title, self.work))

    def test_year_without_bibliography_is_not_fuzzy(self):
        match = _author_year_pattern(self.work, "", "He")
        self.assertTrue(match.search("He et al. (2024)"))
        self.assertFalse(match.search("He et al. (2025)"))

    def test_rank_does_not_enter_prompt(self):
        def prompt(rank):
            return va._build_classify_messages(
                self.work, NS(citing_work_id=rank, canonical_title="Evaluation"), "[Para 3] Text."
            )

        self.assertEqual(prompt("W1-C03"), prompt("W2-C10"))

    def test_baseline_or_visualization_is_not_extension(self):
        for quote in (
            "We draw distributions of ParserX and our approach.",
            "Alternatively, we could weight loss as in ParserX.",
        ):
            mention = NS(para_idx=1, section_title="Results", verbatim_quote=quote)
            self.assertEqual(
                va._method_boundary("Paper", [mention], ["ParserX"], [])[0], C.Negative_Or_Limitation
            )
        mention = NS(
            para_idx=2, section_title="Baselines", verbatim_quote="We extend ParserX by adding context edges."
        )
        self.assertIsNone(va._method_boundary("Paper", [mention], ["ParserX"], []))

    def operation(self, text, marker="14", *rest):
        doc = NS(
            initial_slices=[NS(para_idx=1, anchor_text=marker)],
            paragraphs=[NS(para_idx=i, text=t) for i, t in enumerate((text, *rest), 1)],
        )
        result = va._operation_evidence(doc, self.work)
        return result[0] if result else None

    def test_base_model_and_added_component(self):
        self.assertEqual(self.operation("We adopt ParserX [14] as our base model."), C.Method_Extension)
        self.assertEqual(
            self.operation(
                "After adding attention, scores rise. As for ParserX[14], our method improves accuracy."
            ),
            C.Method_Extension,
        )
        self.assertIsNone(self.operation("We compare ParserX [14] to our base model."))
        self.assertIsNone(self.operation("We adopt ParserXL [14] as our base model."))

    def test_repeated_citation_scans_once_but_checks_both_local_contexts(self):
        doc = NS(
            initial_slices=[NS(para_idx=i, anchor_text="14") for i in (1, 2, 3)],
            paragraphs=[
                NS(para_idx=1, text="We compare ParserX [14]."),
                NS(para_idx=2, text="Results for ParserX [14]."),
                NS(para_idx=3, text="We adopt ParserX [14] as our base model."),
            ],
        )
        with patch.object(va, "_model_extension", wraps=va._model_extension) as scan:
            self.assertEqual(va._operation_evidence(doc, self.work)[0], C.Method_Extension)
            scan.assert_called_once()

    def test_explicit_step_and_interrupted_joint_citation(self):
        self.assertEqual(self.operation("Following [14], we randomly shuffle inputs."), C.Method_Adoption)
        self.assertEqual(
            self.operation(
                "As described in He et al. (2024) and",
                "He et al. (2024)",
                "Table 1",
                "Li et al. (2023), pairs interact. Ours follows them to build graphs.",
            ),
            C.Method_Adoption,
        )
        self.assertIsNone(self.operation("Following [15], we randomly shuffle inputs."))

    def test_integrated_table_requires_statement_and_pair(self):
        table = "ParserX+Y 77.4 82.1 ParserX+Y+Z 78.1 83.5"
        statement = "We have integrated our method with several systems."
        self.assertEqual(self.operation("ParserX [14]", "14", table, statement), C.Method_Extension)
        self.assertIsNone(self.operation("ParserX [14]", "14", table, "We only compare."))
        self.assertIsNone(self.operation("ParserX [14]", "14", "ParserX 83.1 Other+Z 88.6", statement))

    def test_wrapper_with_observed_limitations(self):
        self.assertEqual(
            self.operation(
                "We apply a modular upgrade to ParserX [14].", "14", "ParserX remains the weakest backbone."
            ),
            C.Negative_Or_Limitation,
        )
        self.assertEqual(
            self.operation(
                "ParserX [14]", "14", "We use ParserX as the base translation model to implement it."
            ),
            C.Method_Extension,
        )

    def test_short_resource_alias_needs_local_marker(self):
        self.work.resource_anchors = ["MathSet-103K"]
        self.assertEqual(
            self.operation(
                "We built a corpus by aggregating several datasets and benchmarks, including X [3], MathSet [14]."
            ),
            C.Resource_Reuse_Only,
        )
        self.assertIsNone(self.operation("Previous datasets and benchmarks, including MathSet [14]."))
        self.assertEqual(self.operation("We evaluated on MathSet [14]."), C.Resource_Reuse_Only)
        self.assertIsNone(self.operation("We evaluated on MathSet [13] and Other [14]."))
        self.assertEqual(
            self.operation("We followed the prompt design approach of MathSet-103K [14]."), C.Method_Adoption
        )

    def test_pdf_headers_and_control_characters(self):
        paras, _ = _pdf_structure(
            [
                "1 Introduction",
                "234 Page 2 of 14",
                "International Society for",
                'Improvisational Players."',
                "Input: Training data Dtrain",
                "3.3.1 \x07Self-attention model",
                "We adopt the model.",
            ]
        )
        self.assertEqual(paras[-1].section_title, "3.3.1 Self-attention model")
        self.assertEqual({p.section_title for p in paras[:-1]}, {"1 Introduction"})

    def test_history_counts_distinct_titles(self):
        papers = [sp.Publication(t, 2023, "ACL", ("Bo Lee", "Ji Wu")) for t in ("A", "B", "B", "C")]
        self.assertEqual(sp._historical_coauthors(papers[:3], "Bo Lee"), [])
        self.assertEqual(sp._historical_coauthors(papers, "Bo Lee"), ["Ji Wu"])
        cfg = NS(scholar_name_en="Bo Lee", core_coauthors=[])
        pool = NS(
            discovered_coauthors=["Ji Wu"],
            retrieval_notes={"W1": ["test"]},
            candidates=[NS(citing_work_id="k", authors=[NS(name="Wu, Ji")])],
        )
        self.assertIn("k", detect_coauthor_overlap(cfg, pool))
        self.assertNotIn("独立第三方", unmatched_label(pool))

    def test_abbreviation_is_not_proof_of_institution(self):
        author = CitingAuthorRaw(name="A. Lee", author_position=1)
        self.assertEqual(pv._resolve_abbreviated_variants(author, Mock())[1], "")

    def test_institution_does_not_match_by_city(self):
        org = "University of Washington and Allen Institute for AI"
        for other in ("Washington Post", "George Washington University"):
            self.assertFalse(pv._affiliation_matches_org(other, org))
        self.assertTrue(pv._affiliation_matches_org("University of Washington", org))

    def test_same_surname_on_profile(self):
        author = CitingAuthorRaw(name="Bo Lee", author_position=1, h_index=55, s2_author_id="123")
        with patch.object(
            pv,
            "_cached_lookup",
            side_effect=[
                {"homepage": "https://www.cs.cmu.edu/~lee"},
                {
                    "text": "Alice Lee | Faculty biography. Dr. Lee is a Fellow of IEEE. Past students: Bo Lee."
                },
            ],
        ):
            self.assertIsNone(pv._verify_official_homepage(author, Mock()))

    def test_caps_and_small_pools(self):
        def quotas(sizes, budget):
            return cc._allocate_discovery_quotas(
                [(self.work, [cc._Citation("Paper", 2025, "ACL")] * n) for n in sizes], budget, set()
            )

        self.assertEqual(quotas([50, 0, 0], 12), [18, 0, 0])
        self.assertEqual(quotas([6, 2, 0], 2), [3, 2, 0])
        self.assertEqual(sum(quotas([6, 3, 0], 2)), 6)

    def test_density_not_absolute_count(self):
        def pool(n, hits):
            return [
                cc._Citation(
                    "Test",
                    2025,
                    "ACL",
                    doi="10.18653/v1/x",
                    contexts=["We extend ParserX."] if i < hits else [],
                )
                for i in range(n)
            ]

        q = cc._allocate_discovery_quotas([(self.work, pool(100, 10)), (self.work, pool(20, 8))], 12, set())
        self.assertGreater(q[1], q[0])

    def test_citation_hints_missing_vs_zero(self):
        pub = sp.Publication("Study of Networks", 2024, "ACL", doi="10.1000/a")
        hints = {}
        self.assertEqual(sp._hint(pub, hints), -1)
        http = Mock()
        http.post_json.return_value = [{"externalIds": {"DOI": pub.doi}, "citationCount": 0}]
        sp._recover_missing_hints(http, [pub], hints)
        self.assertEqual(sp._hint(pub, hints), 0)

    def test_prose_keeps_honors_distinct(self):
        from citeprobe.reporting.auditor_and_reporter import _clean_honor_for_prose

        self.assertEqual(
            _clean_honor_for_prose("ACL Fellow / IEEE Fellow / ISCA Fellow"),
            "ACL Fellow、IEEE Fellow、ISCA Fellow",
        )
        self.assertEqual(
            _clean_honor_for_prose("Member of German Academy of Sciences Leopoldina"), "德国国家科学院院士"
        )

    def test_venue_spelling(self):
        self.assertEqual(sp._venue_weight("Computational Linguistics"), 30)
        self.assertEqual(sp._venue_weight("Comput. Linguistics"), 30)
