"""Offline unit tests for autonomous representative work discovery, zero-hardcoding
contribution extraction, Wikidata prestige verification, and unified CLI survey entrypoint."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from citeprobe.cli import build_parser, build_scholar_config_from_survey_args
from citeprobe.cli import main as cli_main
from citeprobe.contracts import (
    AuthorRole,
    CandidatePoolResult,
    CitingAuthorRaw,
    CitingCandidate,
    ScholarConfig,
    VersionRef,
    WorkSelectionResult,
    load_scholar_config,
)
from citeprobe.discovery.scholar_profiler import run_part_a_m1
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.retrieval.citation_collector import _RESOURCES, _resource_pattern_for_work
from citeprobe.retrieval.fulltext_slicer import run_part_a_m3
from citeprobe.verification.pipeline import run_part_b
from citeprobe.verification.prestige_verifier import verify_notable_authors

REPO_ROOT = Path(__file__).resolve().parents[1]
FELLOWS_PATH = REPO_ROOT / "data" / "fellows_snapshot_seed.json"
MOCK_DIR = REPO_ROOT / "tests" / "fixtures" / "mvp_mock"


class AutonomousGeneralizationTests(unittest.TestCase):
    def test_selection_uses_verified_byline_positions_only(self) -> None:
        from citeprobe.discovery.scholar_profiler import Publication, _scholar_authorship

        for authors, expected in [
            (("A Li", "Bo Lin"), "末位作者"),
            (("A Li", "Bo Lin", "C Xu"), "第二作者"),
            (("A Li", "C Xu", "Bo Lin", "D Ma"), "署名第 3 位"),
            (("Other Lin", "A Li"), "待核验"),
        ]:
            pub = Publication("Example", 2025, "ACL", authors)
            _, label, _ = _scholar_authorship(pub, {}, {}, "Bo Lin")
            self.assertIn(expected, label)
            self.assertNotRegex(label, "核心|通讯|指导")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_dir = Path(tmp.name)
        self.cache = SQLiteCache(self.tmp_dir / "test_cache.sqlite3")

    def test_zero_dblp_pid_auto_discovery_edition_merge_and_contribution_extraction(self) -> None:
        cfg = load_scholar_config(REPO_ROOT / "configs" / "chen_lu_auto.yaml").model_copy(
            update={"max_representative_works": 2}
        )
        self.assertEqual(cfg.disambiguation_ids.dblp_pid, "")
        self.assertEqual(cfg.pinned_works, [])
        self.assertFalse(cfg.legacy_frozen_replay)

        dblp_xml = """<?xml version="1.0"?>
        <dblpperson>
          <r><inproceedings>
            <author>Ruisheng Cao</author><author>Lu Chen 0002</author><author>Kai Yu 0004</author>
            <title>LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations.</title>
            <year>2021</year><booktitle>ACL/IJCNLP</booktitle>
            <ee>https://doi.org/10.18653/v1/2021.acl-long.198</ee>
          </inproceedings></r>
          <r><article>
            <author>Ruisheng Cao</author><author>Lu Chen 0002</author><author>Kai Yu 0004</author>
            <title>LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations.</title>
            <year>2021</year><journal>CoRR</journal>
            <ee>https://arxiv.org/abs/2106.01093</ee>
          </article></r>
          <r><inproceedings>
            <author>Zihan Zhao</author><author>Da Ma</author><author>Lu Chen 0002</author><author>Kai Yu 0004</author>
            <title>ChemDFM: A Large Language Foundation Model for Chemistry.</title>
            <year>2024</year><booktitle>AAAI</booktitle>
            <ee>https://arxiv.org/abs/2401.14818</ee>
          </inproceedings></r>
          <r><inproceedings>
            <author>Person1</author><author>Person2</author><author>Person3</author><author>Person4</author>
            <author>Lu Chen 0002</author><author>Person6</author><author>Person7</author><author>Person8</author>
            <title>Minor Consortium Workshop Note.</title>
            <year>2022</year><booktitle>CoRR</booktitle>
          </inproceedings></r>
        </dblpperson>"""

        def respond(request: httpx.Request) -> httpx.Response:
            url = request.url
            if url.host == "sparql.dblp.org":
                return httpx.Response(
                    200,
                    json={
                        "results": {
                            "bindings": [
                                {
                                    "person": {"value": "https://dblp.org/pid/69/157-2"},
                                    "name": {"value": "Lu Chen 0002"},
                                }
                            ]
                        }
                    },
                )
            if url.host == "dblp.org" and url.path.endswith("/69/157-2.xml"):
                return httpx.Response(200, text=dblp_xml)
            if url.host == "api.openalex.org" and url.path.endswith("/authors"):
                return httpx.Response(
                    200,
                    json={
                        "meta": {"count": 3126},
                        "results": [
                            {
                                "id": "https://openalex.org/A5100605093",
                                "display_name": "Lu Chen",
                                "orcid": "https://orcid.org/0000-0001-8687-4806",
                                "last_known_institutions": [
                                    {"display_name": "Shanghai Jiao Tong University"}
                                ],
                            },
                            {
                                "id": "https://openalex.org/A9999999999",
                                "display_name": "Lu Chen",
                                "last_known_institutions": [{"display_name": "Unrelated Medical Hospital"}],
                            },
                        ],
                    },
                )
            if url.host == "api.openalex.org" and "/works" in url.path:
                lgesql = {
                    "id": "https://openalex.org/W3171111111",
                    "title": "LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations",
                    "doi": "https://doi.org/10.18653/v1/2021.acl-long.198",
                    "publication_year": 2021,
                    "cited_by_count": 195,
                    "authorships": [
                        {
                            "author_position": "first",
                            "author": {"id": "https://openalex.org/A1", "display_name": "Ruisheng Cao"},
                        },
                        {
                            "author_position": "middle",
                            "author": {"id": "https://openalex.org/A5100605093", "display_name": "Lu Chen"},
                        },
                        {
                            "author_position": "last",
                            "author": {"id": "https://openalex.org/A2", "display_name": "Kai Yu"},
                        },
                    ],
                }
                chemdfm = {
                    "id": "https://openalex.org/W4391111111",
                    "title": "ChemDFM: A Large Language Foundation Model for Chemistry",
                    "publication_year": 2024,
                    "cited_by_count": 88,
                    "authorships": [
                        {
                            "author_position": "first",
                            "author": {"id": "https://openalex.org/A3", "display_name": "Zihan Zhao"},
                        },
                        {
                            "author_position": "last",
                            "author": {"id": "https://openalex.org/A5100605093", "display_name": "Lu Chen"},
                        },
                    ],
                }
                if "10.18653" in url.path:
                    return httpx.Response(200, json=lgesql)
                return httpx.Response(200, json={"results": [lgesql, chemdfm]})
            if url.host == "api.semanticscholar.org":
                if "2021.acl-long.198" in url.path:
                    return httpx.Response(
                        200,
                        json={
                            "paperId": "s2_lgesql",
                            "title": "LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations",
                            "year": 2021,
                            "venue": "ACL",
                            "citationCount": 210,
                            "abstract": "",  # Force abstract recovery from arXiv!
                            "externalIds": {"DOI": "10.18653/v1/2021.acl-long.198", "ArXiv": "2106.01093"},
                            "authors": [
                                {"authorId": "s2_cao", "name": "Ruisheng Cao"},
                                {"authorId": "s2_chen", "name": "Lu Chen"},
                            ],
                        },
                    )
                if "2401.14818" in url.path:
                    return httpx.Response(
                        200,
                        json={
                            "paperId": "s2_chemdfm",
                            "title": "ChemDFM: A Large Language Foundation Model for Chemistry",
                            "year": 2024,
                            "venue": "AAAI",
                            "citationCount": 95,
                            "abstract": "We introduce ChemDFM and open-source ChemDFM-13B model weights and evaluation benchmark.",
                            "externalIds": {"ArXiv": "2401.14818"},
                            "authors": [
                                {"authorId": "s2_zhao", "name": "Zihan Zhao"},
                                {"authorId": "s2_chen", "name": "Lu Chen"},
                            ],
                        },
                    )
                return httpx.Response(200, json={"data": []})
            if url.host == "export.arxiv.org":
                atom = (
                    '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                    "<summary>We propose LGESQL with line graph enhanced text-to-SQL relational encoding "
                    "and graph pruning. We release our open-source LGESQL codebase for reproduction.</summary>"
                    "</entry></feed>"
                )
                return httpx.Response(200, text=atom)
            return httpx.Response(404)

        llm = Mock()
        llm.cache = self.cache
        llm.chat_json.side_effect = [
            {
                "core_method_anchors": ["LGESQL", "line graph relational encoding", "graph pruning"],
                "resource_anchors": ["LGESQL codebase", "Spider"],
                "contribution_summary_zh": "提出线图增强的文本转结构化查询编码器与图剪枝辅助任务。",
            },
            {
                "core_method_anchors": ["ChemDFM", "chemistry dialogue instruction tuning"],
                "resource_anchors": ["ChemDFM-13B model weights"],
                "contribution_summary_zh": "构建面向化学学科文献与分子对话的大语言基础模型。",
            },
        ]

        real_client = httpx.Client
        transport = httpx.MockTransport(respond)
        with (
            patch(
                "citeprobe.infra._http.httpx.Client",
                side_effect=lambda **kw: real_client(transport=transport),
            ),
            patch(
                "citeprobe.infra._http._document_client",
                side_effect=lambda *a, **kw: real_client(transport=transport),
            ),
            patch("citeprobe.infra._http._public_destination", side_effect=lambda u: u),
            patch("citeprobe.infra._http.RateLimiter.wait"),
        ):
            selection, traces = run_part_a_m1(cfg, self.cache, llm)

        self.assertEqual(selection.resolved_author_ids["dblp"], ["69/157-2"])
        self.assertIn("A5100605093", selection.resolved_author_ids["openalex"])
        self.assertEqual(len(selection.representative_works), 2)
        w1, w2 = selection.representative_works
        # Edition merge preserved BOTH formal DOI and CoRR arXiv ID on W1!
        self.assertEqual(w1.doi, "10.18653/v1/2021.acl-long.198")
        self.assertEqual(w1.arxiv_id, "2106.01093")
        self.assertEqual(w1.first_author_surname, "cao")
        self.assertIn("LGESQL", w1.core_method_anchors)
        self.assertIn("LGESQL codebase", w1.resource_anchors)
        self.assertNotIn("Spider", w1.resource_anchors)
        self.assertIn("线图增强", w1.contribution_summary)
        self.assertIn("自主遴选代表作", w1.selection_rationale)
        self.assertIn("ChemDFM-13B model weights", w2.resource_anchors)
        self.assertIn("69/157-2", traces[0].action_taken)

    def test_autonomous_wang_rui_uses_general_pipeline_without_hardcoding(self) -> None:
        auto_cfg = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_auto.yaml")
        self.assertFalse(auto_cfg.legacy_frozen_replay)
        self.assertEqual(auto_cfg.pinned_works, [])

        mock_selection = WorkSelectionResult.model_validate_json(
            (MOCK_DIR / "representative_works.json").read_text(encoding="utf-8")
        )
        work = mock_selection.representative_works[0].model_copy(
            update={"resource_anchors": ["ElementSum-Eval"], "contribution_summary": "提出要素感知摘要方法。"}
        )
        # General resource pattern includes work.resource_anchors rather than frozen _RESOURCES
        pat = _resource_pattern_for_work(
            work, auto_cfg.scholar_name_en, legacy_frozen=auto_cfg.legacy_frozen_replay
        )
        self.assertIsNot(pat, _RESOURCES)
        self.assertRegex("Evaluated on ElementSum-Eval.", pat)

        # M3 keeps resource_anchors intact when legacy_frozen_replay is False
        sel = mock_selection.model_copy(update={"representative_works": [work]})
        cand = CitingCandidate(
            citing_work_id="W1-C01",
            target_work_id="W1",
            target_work_year=2023,
            canonical_title="Downstream Paper",
            year=2024,
            arxiv_id="2405.00001",
            merged_versions=[
                VersionRef(source="arxiv", url="https://arxiv.org/abs/2405.00001", arxiv_id="2405.00001")
            ],
            authors=[CitingAuthorRaw(name="Alice Smith", author_position=1)],
        )
        pool = CandidatePoolResult(
            funnels=[
                {
                    "target_work_id": "W1",
                    "raw_citation_records": 1,
                    "deduplicated_total": 1,
                    "selected_for_fulltext": 1,
                    "skipped_by_budget": 0,
                }
            ],
            candidates=[cand],
        )
        html_bytes = (
            b"<article><section><h2>Experiments</h2>"
            b"<p>We evaluate our summarizer on the ElementSum-Eval split.</p></section></article>"
        )
        from citeprobe.infra._http import Download

        with (
            patch("citeprobe.retrieval.fulltext_slicer.http_for") as factory,
            patch("citeprobe.retrieval.fulltext_slicer._grobid_endpoint", return_value=""),
        ):
            factory.return_value.get.side_effect = lambda _, url: Download(url, 200, "text/html", html_bytes)
            corpus, _ = run_part_a_m3(auto_cfg, sel, pool, self.cache)
        self.assertEqual(corpus.documents[0].initial_slices[0].anchor_text, "ElementSum-Eval")

    def test_wikidata_active_prestige_verification_and_antihomonym(self) -> None:
        candidate = CitingCandidate(
            citing_work_id="W1-C01",
            target_work_id="W1",
            target_work_year=2021,
            canonical_title="Neural Graph Reasoning",
            year=2024,
            merged_versions=[VersionRef(source="s2", url="https://www.semanticscholar.org/paper/1")],
            authors=[
                CitingAuthorRaw(
                    name="unlisted student",
                    author_position=1,
                    role_hint=AuthorRole.first,
                    h_index=4,
                    cited_by_count=50,
                ),
                CitingAuthorRaw(
                    name="Unlisted Distinguished Prof",
                    author_position=2,
                    role_hint=AuthorRole.last,
                    openalex_author_id="A5000000001",
                    affiliation="Stanford University",
                    h_index=52,
                    cited_by_count=12000,
                ),
            ],
        )

        def fake_get(url: str, params=None, headers=None, timeout=8, follow_redirects=False):
            req = httpx.Request("GET", url)
            if "api.openalex.org/authors/A5000000001" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={"ids": {"wikidata": "https://www.wikidata.org/wiki/Q900001"}},
                )
            if "ids=Q900001" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "entities": {
                            "Q900001": {
                                "labels": {"en": {"value": "Unlisted Distinguished Prof"}},
                                "claims": {
                                    "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
                                    "P166": [{"mainsnak": {"datavalue": {"value": {"id": "Q18748039"}}}}],
                                    "P463": [
                                        # Regular ACM membership (must NOT be treated as academy fellow)
                                        {"mainsnak": {"datavalue": {"value": {"id": "Q127992"}}}},
                                        # National Academy of Engineering (MUST be recognized)
                                        {"mainsnak": {"datavalue": {"value": {"id": "Q14906020"}}}},
                                    ],
                                },
                            }
                        }
                    },
                )
            if "props=labels" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "entities": {
                            "Q18748039": {"labels": {"en": {"value": "ACM Fellow"}}},
                            "Q127992": {"labels": {"en": {"value": "Association for Computing Machinery"}}},
                            "Q14906020": {"labels": {"en": {"value": "National Academy of Engineering"}}},
                        }
                    },
                )
            return httpx.Response(404, request=req)

        with (
            patch("citeprobe.verification.prestige_verifier.httpx.get", side_effect=fake_get),
            patch("citeprobe.verification.prestige_verifier._OA_LIMITER.wait"),
            patch("citeprobe.verification.prestige_verifier._WD_LIMITER.wait"),
        ):
            notable, traces = verify_notable_authors(candidate, FELLOWS_PATH, self.cache, legacy_frozen=False)

        self.assertEqual(len(notable), 1)
        self.assertEqual(notable[0].verification_source_type, "wikidata_verified")
        self.assertEqual(notable[0].verification_url, "https://www.wikidata.org/wiki/Q900001")
        self.assertIn("ACM Fellow", notable[0].honor_title)
        self.assertIn("Member of National Academy of Engineering", notable[0].honor_title)
        self.assertNotIn("Association for Computing Machinery", notable[0].honor_title)
        self.assertTrue(notable[0].team_phrasing_required)
        self.assertEqual(len(traces), 1)

    def test_dashboard_generalizes_without_hardcoded_illustrations_and_cli_survey_builds_config(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "survey",
                "--name-en",
                "Lu Chen",
                "--name-zh",
                "陈露",
                "--affiliation",
                "Shanghai Jiao Tong University",
                "--orcid",
                "0000-0001-8687-4806",
                "--years",
                "2019-2026",
                "--works",
                "2",
                "--citing-per-work",
                "5",
                "--out-root",
                str(self.tmp_dir / "runs"),
                "--run-id",
                "cli_survey_unit",
            ]
        )
        cfg = build_scholar_config_from_survey_args(args)
        self.assertIsInstance(cfg, ScholarConfig)
        self.assertEqual(cfg.scholar_name_zh, "陈露")
        self.assertEqual(cfg.year_range, (2019, 2026))
        self.assertEqual(cfg.max_representative_works, 2)
        self.assertEqual(cfg.max_citing_per_work, 5)
        self.assertEqual(cfg.pinned_works, [])
        self.assertFalse(cfg.legacy_frozen_replay)

        with patch("citeprobe.cli._execute_pipeline", return_value=0) as mocked_exec:
            rc = cli_main(
                [
                    "survey",
                    "--name-en",
                    "Lu Chen",
                    "--affiliation",
                    "Shanghai Jiao Tong University",
                    "--orcid",
                    "0000-0001-8687-4806",
                    "--out-root",
                    str(self.tmp_dir / "runs"),
                    "--run-id",
                    "cli_survey_unit",
                ]
            )
        self.assertEqual(rc, 0)
        mocked_exec.assert_called_once()
        saved_yaml = self.tmp_dir / "runs" / "cli_survey_unit_raw" / "survey_input_config.yaml"
        self.assertTrue(saved_yaml.is_file())
        reloaded = load_scholar_config(saved_yaml)
        self.assertEqual(reloaded.scholar_name_en, "Lu Chen")

        # Verify rendered dashboard contains dynamic deriveMethodMeta and zero hardcoded illustrations table
        custom_part_a = self.tmp_dir / "custom_part_a"
        custom_part_a.mkdir()
        for fname in ("citing_candidates.json", "parsed_citations.json", "part_a_traces.jsonl"):
            (custom_part_a / fname).write_bytes((MOCK_DIR / fname).read_bytes())
        sel = WorkSelectionResult.model_validate_json(
            (MOCK_DIR / "representative_works.json").read_text("utf-8")
        )
        sel.scholar_name_zh = "陈露"
        sel.scholar_name_en = "Lu Chen"
        sel.representative_works[0] = sel.representative_works[0].model_copy(
            update={
                "title": "LGESQL: Line Graph Enhanced Text-to-SQL Model",
                "doi": "10.18653/v1/2021.acl-long.198",
                "arxiv_id": "2106.01093",
                "first_author_surname": "cao",
                "contribution_summary": "提出线图增强的文本转结构化查询关系编码模型。",
                "core_method_anchors": ["LGESQL", "line graph encoding"],
                "resource_anchors": ["LGESQL codebase"],
            }
        )
        (custom_part_a / "representative_works.json").write_text(
            sel.model_dump_json(indent=2), encoding="utf-8"
        )

        fake_llm = Mock()
        fake_llm.chat_json.return_value = {"tentative_category": "Background_Mention", "mentions": []}
        fake_llm.chat.return_value = ""
        out_dir = self.tmp_dir / "dashboard_out"
        with patch(
            "citeprobe.verification.prestige_verifier.httpx.get", side_effect=httpx.ConnectError("offline")
        ):
            paths = run_part_b(cfg, custom_part_a, out_dir, FELLOWS_PATH, self.cache, fake_llm)
        html = paths["survey_report_html"].read_text(encoding="utf-8")
        self.assertNotIn("const illustrations=", html)
        self.assertIn("function deriveMethodMeta", html)
        self.assertIn("提出线图增强的文本转结构化查询关系编码模型。", html)

    def test_pdf_structure_merges_split_section_numbers_and_unnumbered_headings(self) -> None:
        from citeprobe.retrieval._text import _pdf_structure

        blocks = [
            "Paper Title\nAlice Lee, Bob Smith",
            "Abstract\nWe study cross-lingual reading comprehension.",
            "1\nIntroduction\nRecent neural models learn contextual representations.",
            "Inter-sentence Dependency Graph\nFollowing SG-Net, we stack a final self-attention layer.",
            "4\nApproaches to Improving MT with\nLLMs\nWe generate reasoning traces with MAPS.",
            "References\n[1] Zhang et al. 2020. SG-Net.",
        ]
        paras, refs = _pdf_structure(blocks, legacy_frozen=False)
        sections = [p.section_title for p in paras]
        self.assertIn("Abstract", sections)
        self.assertIn("1 Introduction", sections)
        self.assertIn("Inter-sentence Dependency Graph", sections)
        self.assertIn("4 Approaches to Improving MT with LLMs", sections)
        self.assertEqual(len(refs), 1)

        # Legacy frozen mode preserves historical single-line heading behavior
        legacy_paras, _ = _pdf_structure(blocks, legacy_frozen=True)
        self.assertTrue(all(p.section_title in ("", "Abstract") for p in legacy_paras))

    def test_shortlist_batch_s2_cite_hints_and_lab_coauthor_scoring(self) -> None:
        from citeprobe.discovery.scholar_profiler import (
            Publication,
            _automatic_shortlist,
            _scholar_authorship,
            _venue_weight,
        )

        self.assertEqual(_venue_weight("Trans. Assoc. Comput. Linguistics"), 30)
        self.assertEqual(_venue_weight("IEEE Trans. Pattern Anal. Mach. Intell."), 30)

        eight_authors = (
            "Xingyu Chen",
            "Zihan Zhao",
            "Lu Chen",
            "Jiabao Ji",
            "Danyang Zhang",
            "Zining Luo",
            "Su Zhu",
            "Kai Yu",
        )
        role_8, _, pts_8 = _scholar_authorship(
            Publication("WebSRC", 2021, "EMNLP", eight_authors), {}, {}, "Lu Chen"
        )
        self.assertEqual(role_8, "coauthor")
        self.assertGreater(pts_8, 0.0)

        fourteen_authors = tuple([f"Author {i}" for i in range(13)] + ["Other Last"])
        fourteen_authors = (*fourteen_authors[:4], "Lu Chen", *fourteen_authors[4:])
        role_14, _, pts_14 = _scholar_authorship(
            Publication("Big Consortium", 2024, "ACL", fourteen_authors), {}, {}, "Lu Chen"
        )
        self.assertEqual(role_14, "consortium")
        self.assertLess(pts_14, 0.0)

        cfg = load_scholar_config(REPO_ROOT / "configs" / "chen_lu_auto.yaml").model_copy(
            update={"max_representative_works": 1}
        )
        pubs = [
            Publication(
                f"Recent Low Cite Paper {i}",
                2021,
                "ACL",
                ("Student A", "Lu Chen"),
                doi=f"10.18653/v1/2024.acl-long.{i}",
            )
            for i in range(12)
        ] + [
            Publication(
                "LGESQL: Line Graph Enhanced Text-to-SQL Model",
                2021,
                "ACL",
                ("Ruisheng Cao", "Lu Chen", "Kai Yu"),
                doi="10.18653/v1/2021.acl-long.198",
            )
        ]
        fake_http = Mock()
        fake_http.json.return_value = {
            "results": [
                {
                    "title": "LGESQL: Line Graph Enhanced Text-to-SQL Model",
                    "cited_by_count": 210,
                    "doi": "https://doi.org/10.18653/v1/2021.acl-long.198",
                }
            ]
        }
        self.assertFalse(any("LGESQL" in p.title for p in _automatic_shortlist(pubs, cfg)))
        shortlist = _automatic_shortlist(pubs, cfg, oa_prefetched=[], http=fake_http)
        self.assertIn("doi:", fake_http.json.call_args_list[0].args[2]["filter"])
        self.assertTrue(any("LGESQL" in p.title for p in shortlist))

    def test_discovery_oa_abstract_coauthor_prestige_filter_and_dynamic_quotas(self) -> None:
        from citeprobe.contracts import RepresentativeWork
        from citeprobe.retrieval.citation_collector import (
            _allocate_discovery_quotas,
            _Citation,
            _discover,
            _discovery_signals,
            _oa_record,
            _person_key,
        )

        oa_row = _oa_record(
            {
                "title": "Cross-Domain SQL Parsing",
                "publication_year": 2024,
                "doi": "https://doi.org/10.18653/v1/2024.emnlp-main.10",
                "cited_by_count": 5,
                "primary_location": {"source": {"display_name": "EMNLP"}, "version": "publishedVersion"},
                "authorships": [
                    {
                        "author": {"display_name": "Alice Kim", "id": "https://openalex.org/A1"},
                        "institutions": [],
                    }
                ],
                "abstract_inverted_index": {
                    "Following": [0],
                    "LGESQL,": [1],
                    "we": [2],
                    "adopt": [3],
                    "line": [4],
                    "graph": [5],
                    "pruning.": [6],
                },
            }
        )
        self.assertIsNotNone(oa_row)
        work = RepresentativeWork(
            work_id="W1",
            title="LGESQL: Line Graph Enhanced Text-to-SQL Model",
            year=2021,
            venue="ACL",
            selection_rationale="test",
            core_method_anchors=["LGESQL", "line graph"],
            coauthors=["Kai Yu", "Ruisheng Cao"],
        )
        direct, named = _discovery_signals(oa_row, work)
        self.assertTrue(direct)
        self.assertTrue(named)

        internal_row = _Citation(
            "Internal Followup",
            2023,
            "ACL",
            doi="10.18653/v1/2023.acl-long.1",
            authors=[
                CitingAuthorRaw(name="Kai Yu", author_position=1, role_hint=AuthorRole.first, h_index=66)
            ],
        )
        external_row = _Citation(
            "External Prestigious Citation",
            2023,
            "ACL",
            doi="10.18653/v1/2023.acl-long.2",
            authors=[
                CitingAuthorRaw(
                    name="External Fellow", author_position=1, role_hint=AuthorRole.first, h_index=55
                )
            ],
        )
        internal_keys = {_person_key("Lu Chen"), _person_key("Kai Yu")}
        sampled = _discover(
            [internal_row, external_row],
            4,
            work,
            internal_keys=internal_keys,
            target_keys={_person_key("Lu Chen")},
        )
        prestige_picks = [r.title for r, reason in sampled if "高声望线索" in reason]
        self.assertEqual(prestige_picks, ["External Prestigious Citation"])

        w2 = work.model_copy(update={"work_id": "W2", "core_method_anchors": ["OtherModel"]})
        pool_rich = [
            _Citation(
                f"Lead {i}",
                2024,
                "ACL",
                doi=f"10.18653/v1/2024.acl-long.{100 + i}",
                authors=[
                    CitingAuthorRaw(name=f"Ext Author {i}", author_position=1, role_hint=AuthorRole.sole)
                ],
                contexts=["We extend LGESQL to multi-turn dialogue."],
            )
            for i in range(24)
        ]
        pool_sparse = [
            _Citation(
                f"Bg {i}",
                2024,
                "ACL",
                doi=f"10.18653/v1/2024.acl-long.{200 + i}",
                authors=[
                    CitingAuthorRaw(name=f"Bg Author {i}", author_position=1, role_hint=AuthorRole.sole)
                ],
            )
            for i in range(24)
        ]
        quotas = _allocate_discovery_quotas([(work, pool_rich), (w2, pool_sparse)], 12, internal_keys)
        self.assertEqual(sum(quotas), 24)
        self.assertGreater(quotas[0], quotas[1])
        self.assertGreaterEqual(quotas[1], 6)

    def test_acl_directory_matches_compound_and_preposition_institutions(self) -> None:
        from citeprobe.verification.prestige_verifier import _match_acl_directory

        directory = {
            "heng ji": [["Heng Ji", "University of Illinois at Urbana-Champaign", "2025"]],
            "hanna hajishirzi": [
                ["Hanna Hajishirzi", "University of Washington and Allen Institute for AI", "2025"]
            ],
        }
        a1 = CitingAuthorRaw(
            name="Heng Ji", author_position=1, affiliation="University of Illinois Urbana-Champaign"
        )
        a2 = CitingAuthorRaw(
            name="Hanna Hajishirzi", author_position=1, affiliation="University of Washington"
        )
        a3 = CitingAuthorRaw(name="Heng Ji", author_position=1, affiliation="Wuhan University")
        self.assertIsNotNone(_match_acl_directory(a1, directory))
        self.assertIsNotNone(_match_acl_directory(a2, directory))
        self.assertIsNone(_match_acl_directory(a3, directory))

    def test_abbreviated_author_expands_via_s2_dblp_and_verifies_wikidata_academy(self) -> None:
        candidate = CitingCandidate(
            citing_work_id="W2-C02",
            target_work_id="W2",
            target_work_year=2017,
            canonical_title="Supervised Adaptation of Sequence-to-Sequence Speech Recognition Systems",
            year=2020,
            venue="LIFELONGNLP",
            merged_versions=[
                VersionRef(source="acl_anthology", url="https://aclanthology.org/2020.lifelongnlp-1.2/")
            ],
            authors=[
                CitingAuthorRaw(
                    name="Christian Huber",
                    author_position=1,
                    role_hint=AuthorRole.first,
                    affiliation="Karlsruhe Institute of Technology",
                ),
                CitingAuthorRaw(
                    name="Juan Hussain",
                    author_position=2,
                    role_hint=AuthorRole.coauthor,
                    affiliation="Karlsruhe Institute of Technology",
                ),
                CitingAuthorRaw(
                    name="A. Waibel",
                    author_position=3,
                    role_hint=AuthorRole.last,
                    affiliation="",
                    s2_author_id="1724972",
                    h_index=70,
                ),
            ],
        )

        seen_user_agents: list[str] = []

        def fake_get(url: str, **kwargs):
            headers = kwargs.get("headers") or {}
            if "wikidata.org" in url:
                seen_user_agents.append(headers.get("User-Agent", ""))
            req = httpx.Request("GET", url)
            if "semanticscholar.org/graph/v1/author/1724972" in url and "externalIds" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "authorId": "1724972",
                        "name": "A. Waibel",
                        "affiliations": ["Karlsruhe Institute of Technology"],
                        "externalIds": {"DBLP": ["Alex Waibel", "Alexander H. Waibel", "Alexander Waibel"]},
                    },
                )
            if "wbsearchentities" in url and "Alexander%20Waibel" in url:
                return httpx.Response(200, request=req, json={"search": [{"id": "Q14918223"}]})
            if "wbgetentities" in url and "props=labels|descriptions|claims" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "entities": {
                            "Q14918223": {
                                "labels": {"en": {"value": "Alexander Waibel"}},
                                "descriptions": {"en": {"value": "computer scientist"}},
                                "claims": {
                                    "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
                                    "P108": [{"mainsnak": {"datavalue": {"value": {"id": "Q309988"}}}}],
                                    "P463": [{"mainsnak": {"datavalue": {"value": {"id": "Q543804"}}}}],
                                },
                            }
                        }
                    },
                )
            if "wbgetentities" in url and "Q309988" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "entities": {
                            "Q309988": {"labels": {"en": {"value": "Karlsruhe Institute of Technology"}}}
                        }
                    },
                )
            if "wbgetentities" in url and "Q543804" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "entities": {
                            "Q543804": {"labels": {"en": {"value": "German Academy of Sciences Leopoldina"}}}
                        }
                    },
                )
            return httpx.Response(404, request=req)

        with (
            patch("citeprobe.verification.prestige_verifier.httpx.get", side_effect=fake_get),
            patch("citeprobe.verification.prestige_verifier._S2_LIMITER.wait"),
            patch("citeprobe.verification.prestige_verifier._WD_LIMITER.wait"),
        ):
            notable, _ = verify_notable_authors(candidate, FELLOWS_PATH, self.cache, legacy_frozen=False)

        self.assertEqual(len(notable), 1)
        self.assertEqual(notable[0].name, "A. Waibel")
        self.assertEqual(notable[0].verification_source_type, "wikidata_verified")
        self.assertIn("Leopoldina", notable[0].honor_title)
        self.assertIn("Alexander Waibel", notable[0].verification_snippet)
        self.assertTrue(any("https://" in ua for ua in seen_user_agents))

    def test_homepage_dr_surname_bio_and_discovered_coauthors_in_deterministic_report(self) -> None:
        from citeprobe.contracts import (
            CitationCategory,
            EvidenceRecord,
            MentionItem,
            NotableAuthor,
            VerificationStatus,
            VersionReadInfo,
            WorkCoverageBreakdown,
        )
        from citeprobe.reporting.auditor_and_reporter import RestraintAuditor, _deterministic_section
        from citeprobe.reporting.dashboard import detect_coauthor_overlap
        from citeprobe.verification.prestige_verifier import _verify_official_homepage

        author = CitingAuthorRaw(
            name="Jiebo Luo",
            author_position=3,
            affiliation="https://www.cs.rochester.edu/u/jluo/",
            h_index=117,
        )
        self.cache.set(
            "official_homepage",
            self.cache.make_key("https://www.cs.rochester.edu/u/jluo/"),
            {
                "url": "https://www.cs.rochester.edu/u/jluo/",
                "text": "Jiebo Luo | University of Rochester. Dr. Luo is a Fellow of ACM , AAAI , IEEE .",
            },
        )
        hp_res = _verify_official_homepage(author, self.cache, legacy_frozen=False)
        self.assertIsNotNone(hp_res)
        self.assertIn("Fellow of ACM", hp_res[1])

        cfg = load_scholar_config(REPO_ROOT / "configs" / "chen_lu_auto.yaml")
        pool = CandidatePoolResult.model_validate_json(
            (MOCK_DIR / "citing_candidates.json").read_text("utf-8")
        )
        pool.discovered_coauthors = ["Kai Yu"]
        pool.candidates[0].authors = [
            CitingAuthorRaw(name="Kai Yu", author_position=1, role_hint=AuthorRole.first, h_index=66)
        ]
        overlap = detect_coauthor_overlap(cfg, pool)
        self.assertEqual(overlap.get(pool.candidates[0].citing_work_id), ["Kai Yu"])

        sel = WorkSelectionResult.model_validate_json(
            (MOCK_DIR / "representative_works.json").read_text("utf-8")
        )
        work = sel.representative_works[0]
        corpus = CorpusStore.from_json(MOCK_DIR / "parsed_citations.json")
        doc = corpus.get_doc(pool.candidates[1].citing_work_id)
        quote = doc.paragraphs[0].text[:60]
        records = [
            EvidenceRecord(
                evidence_id="W1-E01",
                target_work_id="W1",
                citing_work_id=pool.candidates[0].citing_work_id,
                citing_title=pool.candidates[0].canonical_title,
                citing_year=pool.candidates[0].year,
                merged_versions=pool.candidates[0].merged_versions,
                version_read=VersionReadInfo(
                    source_tier="L1_arxiv_html", parser_engine="arxiv_html", version_label="HTML"
                ),
                verification_status=VerificationStatus.Verified_FullText,
                citation_category=CitationCategory.Method_Extension,
                included_in_positive_impact=True,
                mentions=[
                    MentionItem(
                        section_title="Method",
                        location_label="Para 0",
                        para_idx=0,
                        verbatim_quote=corpus.get_doc(pool.candidates[0].citing_work_id)
                        .paragraphs[0]
                        .text[:60],
                    )
                ],
                decision_rationale="合作团队延续扩展。",
            ),
            EvidenceRecord(
                evidence_id="W1-E02",
                target_work_id="W1",
                citing_work_id=pool.candidates[1].citing_work_id,
                citing_title=pool.candidates[1].canonical_title,
                citing_year=pool.candidates[1].year,
                merged_versions=pool.candidates[1].merged_versions,
                version_read=VersionReadInfo(
                    source_tier="L1_arxiv_html", parser_engine="arxiv_html", version_label="HTML"
                ),
                verification_status=VerificationStatus.Verified_FullText,
                citation_category=CitationCategory.Method_Extension,
                included_in_positive_impact=True,
                mentions=[
                    MentionItem(
                        section_title="Method", location_label="Para 0", para_idx=0, verbatim_quote=quote
                    )
                ],
                notable_authors=[
                    NotableAuthor(
                        name="A. Waibel",
                        author_role=AuthorRole.last,
                        honor_title="Member of German Academy of Sciences Leopoldina",
                        verification_source_type="wikidata_verified",
                        verification_url="https://www.wikidata.org/wiki/Q14918223",
                        verification_snippet="Wikidata verified",
                        team_phrasing_required=True,
                    )
                ],
                decision_rationale="外部团队扩展了核心方法。",
            ),
            EvidenceRecord(
                evidence_id="W1-E03",
                target_work_id="W1",
                citing_work_id=pool.candidates[2].citing_work_id,
                citing_title=pool.candidates[2].canonical_title,
                citing_year=pool.candidates[2].year,
                merged_versions=pool.candidates[2].merged_versions,
                version_read=VersionReadInfo(
                    source_tier="L1_arxiv_html", parser_engine="arxiv_html", version_label="HTML"
                ),
                verification_status=VerificationStatus.Verified_FullText,
                citation_category=CitationCategory.Negative_Or_Limitation,
                included_in_positive_impact=False,
                mentions=[
                    MentionItem(
                        section_title="Experiments",
                        location_label="Para 0",
                        para_idx=0,
                        verbatim_quote=corpus.get_doc(pool.candidates[2].citing_work_id)
                        .paragraphs[0]
                        .text[:60],
                    )
                ],
                decision_rationale="引句将目标模型（Baseline）列为对比基线。",
                linked_trace_ids=["TR-B2-ROLE-W1-C03"],
            ),
        ]
        bd = WorkCoverageBreakdown(
            target_work_id="W1",
            raw_citation_records=10,
            deduplicated_total=8,
            selected_for_fulltext=3,
            skipped_by_budget=5,
            positive_impact_count=2,
            method_adoption_count=0,
            method_extension_count=2,
            positive_eval_only_count=0,
            resource_reuse_only_count=0,
            background_filtered_count=0,
            negative_filtered_count=1,
            unknown_no_fulltext_count=0,
        )
        section_md = _deterministic_section(work, bd, records, cfg, pool)
        self.assertIn("德国国家科学院院士 A. Waibel 所在团队", section_md)
        self.assertIn("独立第三方团队 1 篇，含目标学者或合作团队延续 1 篇", section_md)
        violations = RestraintAuditor(corpus).audit(section_md, records, config=cfg, pool=pool)
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
