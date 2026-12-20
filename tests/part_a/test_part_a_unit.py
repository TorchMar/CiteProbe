from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

from citeprobe.contracts import (
    CandidatePoolResult,
    CitingAuthorRaw,
    CitingCandidate,
    DecisionTraceEvent,
    ParsedCorpusResult,
    RepresentativeWork,
    TriggerCode,
    VersionRef,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
)
from citeprobe.discovery.scholar_profiler import Publication, _anchors, parse_dblp
from citeprobe.infra import CacheMissInReplayError, CorpusStore, LLMClient, RateLimiter, SQLiteCache
from citeprobe.infra._http import Download, FetchError, PublicHTTP, safe_source_url
from citeprobe.retrieval._text import (
    _pdf_structure,
    matches_numeric_citation,
    parse_arxiv_html,
    parse_grobid_tei,
    parse_pdf,
)
from citeprobe.retrieval.citation_collector import (
    _add_openalex_work,
    _Citation,
    _discover,
    _enrich,
    _oa_rows,
    _position_authors,
    _s2_record,
    normalize_work_key,
    run_part_a_m2,
)
from citeprobe.retrieval.fulltext_slicer import _ReadCandidate, run_part_a_m3
from citeprobe.retrieval.pipeline import run_part_a

_CONFIG = Path(__file__).resolve().parents[2] / "configs" / "wang_rui_mvp.yaml"
_TITLE = "Element-aware Summarization with Large Language Models: Expert-aligned Evaluation and Chain-of-Thought Method"
_DOI = "10.18653/v1/2023.acl-long.482"
_HTML = f"""<html><body><article>
<section><h2>Introduction</h2><p>We investigate how models summarize documents.</p></section>
<section><h2>Methods</h2>
<p>Our extraction follows <cite><bibref bibrefs="bib.bib12">[12]</bibref></cite> before generation.</p>
<p>An unrelated comparison <cite><a href="#bib.bib3">Wang et al. (2023)</a></cite> is separate.</p>
</section>
<section class="ltx_bibliography"><h2>References</h2><ul>
<li class="ltx_bibitem" id="bib.bib3">Xiao Wang. 2023. Another research article.</li>
<li class="ltx_bibitem" id="bib.bib12">Yiming Wang, Zhuosheng Zhang, and Rui Wang. 2023. {_TITLE}.</li>
</ul></section></article></body></html>"""
_DBLP = f"""<?xml version="1.0"?>
<!DOCTYPE dblpperson SYSTEM "dblp.dtd">
<dblpperson><r><inproceedings><author>Yiming Wang</author><author>Zhuosheng Zhang</author>
<author>Rui Wang 0015</author><title>{_TITLE}.</title><year>2023</year><booktitle>ACL</booktitle>
<ee>https://doi.org/{_DOI}</ee></inproceedings></r>
<r><inproceedings><author>Rui Wang 0015</author><author>Masao Utiyama</author>
<title>Machine Translation for the Soci&eacute;t&eacute;.</title>
<year>2018</year><booktitle>ACL</booktitle></inproceedings></r></dblpperson>"""


class PartATest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.cache = SQLiteCache(self.directory / "cache.sqlite")
        self.config = load_scholar_config(_CONFIG)
        self.work = RepresentativeWork(
            work_id="W1",
            title=_TITLE,
            year=2023,
            venue="ACL",
            doi=_DOI,
            arxiv_id="2305.13412",
            openalex_id="W100",
            s2_paper_id="w1",
            selection_rationale="Fixed MVP paper",
            core_method_anchors=["SumCoT"],
        )
        self.selection = WorkSelectionResult(
            scholar_name_zh=self.config.scholar_name_zh,
            scholar_name_en=self.config.scholar_name_en,
            selection_policy_summary="Pinned",
            representative_works=[self.work],
        )
        limiter = patch.object(RateLimiter, "wait")
        limiter.start()
        self.addCleanup(limiter.stop)

    @contextmanager
    def mock_http(self, handler, *, pin_public_ip=False):
        client_type = httpx.Client
        transport = httpx.MockTransport(handler)

        def client(*args, **kwargs):
            return client_type(transport=transport)

        resolver = (
            nullcontext()
            if pin_public_ip
            else patch(
                "citeprobe.infra._http._public_destination",
                side_effect=lambda url: url,
            )
        )
        with (
            patch("citeprobe.infra._http.httpx.Client", side_effect=client),
            patch("citeprobe.infra._http._document_client", side_effect=client),
            resolver,
        ):
            yield

    def test_discovery_searches_beyond_citation_count_and_reserves_prestige(self):
        popular = [
            _Citation(f"Paper {i}", 2025, "", arxiv=f"2501.{10000 + i}", cited_by=900 - i) for i in range(50)
        ]
        popular[0].authors = _position_authors([("First Author", "A1", "")])
        popular[0].authors[0].h_index = 40
        use = _Citation(
            "Transfer",
            2025,
            "",
            arxiv="2502.12345",
            contexts=["Following Lee et al. (2023), we adapt the objective."],
        )
        named = _Citation("SumCoT for retrieval", 2025, "", arxiv="2502.12346")
        comparison = _Citation(
            "Reference", 2025, "", arxiv="2502.12347", contexts=["We use SumCoT as a baseline."]
        )
        rows = [*popular, comparison, named, use]
        chosen = _discover(rows, 4, self.work)
        self.assertEqual([row for row, _ in chosen], [popular[0], use, comparison, named])
        self.assertIn("高声望", chosen[0][1])
        self.assertIn("采用", chosen[1][1])
        self.assertNotIn("采用", chosen[2][1])
        self.assertEqual(_discover(rows[::-1], 4, self.work), chosen)

    def test_discovery_uses_title_when_contexts_missing_and_fills_small_pool(self):
        review = _Citation("SumCoT Survey", 2024, "", arxiv="2401.11111")
        closed = _Citation("SumCoT Revisited", 2025, "")
        available = _Citation("A SumCoT Study", 2024, "", doi="10.18653/v1/abc")
        rows = [review, closed, available]
        self.assertEqual(_discover(rows, 1, self.work)[0][0], available)
        self.assertEqual(len(_discover(rows, 12, self.work)), 3)
        self.assertEqual(_discover([], 12, self.work), [])

    def test_dblp_extracts_links_authors_and_entities(self):
        publications = parse_dblp(_DBLP.encode())
        self.assertEqual(publications[0].authors, ("Yiming Wang", "Zhuosheng Zhang", "Rui Wang 0015"))
        self.assertEqual(publications[0].doi, _DOI)
        self.assertEqual(publications[1].title, "Machine Translation for the Société")

    def test_model_anchor_lists_keep_names_and_drop_access_instructions(self):
        publication = Publication(_TITLE, 2023, "ACL", doi=_DOI)
        client = LLMClient(cache=self.cache)
        response = {
            "core_method_anchors": ["Summary  Chain-of-Thought (SumCoT)", "XSum expert annotations"],
            "resource_anchors": [
                "SumCoT",
                "SumCoT code repository",
                "Dataset and code are publicly available at https://example.test/SumCoT",
                "Data are available from the authors",
                None,
            ],
        }
        with patch.object(client, "chat_json", return_value=response) as model:
            method, resources = _anchors(
                client, publication, "Abstract with method and resources.", True, legacy_frozen=True
            )
        model.assert_called_once()
        self.assertIn("Summary Chain-of-Thought (SumCoT)", method)
        self.assertIn("SumCoT", method)
        self.assertIn("XSum expert annotations", resources)
        self.assertIn("SumCoT code repository", resources)
        self.assertFalse(any("available" in anchor or "https://" in anchor for anchor in resources))
        self.assertFalse(set(method) & set(resources))

        # Default (legacy_frozen=False) never injects pre-curated keywords by DOI.
        with patch.object(client, "chat_json", return_value={"core_method_anchors": ["AutoMethod"]}):
            auto_method, auto_res = _anchors(client, publication, "Abstract text.", True)
        self.assertIn("AutoMethod", auto_method)
        self.assertNotIn("XSum expert annotations", auto_res)

    def test_versions_merge_without_admitting_old_or_unrelated_papers(self):
        title = "Efficient Grounded Generation for Long Scientific Documents"

        def s2(title, year, article, ids):
            return {
                "citingPaper": {
                    "paperId": article,
                    "title": title,
                    "year": year,
                    "externalIds": ids,
                    "authors": [{"name": "Kai Li", "authorId": "1"}],
                },
                "intents": ["methodology"],
                "contexts": ["We use the summary method."],
            }

        def oa(title, year, id_, doi, name):
            return {
                "id": f"https://openalex.org/{id_}",
                "title": title,
                "publication_year": year,
                "type": "article",
                "doi": f"https://doi.org/{doi}",
                "primary_location": {"source": {"display_name": "ACL"}},
                "authorships": [{"author": {"id": "https://openalex.org/A10", "display_name": name}}],
            }

        s2_pages = [
            {
                "data": [
                    s2(title, 2024, "preprint", {"ArXiv": "2406.10001v2"}),
                    s2("Earlier research", 2022, "earlier", {}),
                ],
                "next": 2,
            },
            {"data": [s2("Other open research", 2025, "other", {"ArXiv": "2510.12345"})]},
        ]
        oa_rows = [
            oa(title + ".", 2025, "W200", "10.18653/v1/2025.acl-long.100", "Kai Li"),
            oa(title, 2025, "W300", "10.18653/v1/2025.acl-long.101", "Robin Smith"),
        ]

        def respond(request):
            path = request.url.path
            if path == "/graph/v1/paper/w1/citations":
                return httpx.Response(200, json=s2_pages[bool(int(request.url.params["offset"]))])
            if path.startswith("/works/https://doi.org/10.48550/"):
                return httpx.Response(404)
            if path == "/graph/v1/author/batch":
                return httpx.Response(200, json=[])
            if path == "/works":
                self.assertEqual(request.url.params["filter"], "cites:W100")
                return httpx.Response(200, json={"results": oa_rows})
            if path == "/authors":
                self.assertEqual(request.url.params["filter"], "openalex_id:A10")
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": "https://openalex.org/A10",
                                "summary_stats": {"h_index": 40},
                                "cited_by_count": 6000,
                                "last_known_institutions": [{"display_name": "Test University"}],
                            }
                        ]
                    },
                )
            self.fail(f"Unexpected request: {request.url}")

        self.assertEqual(normalize_work_key(title + ".", "LI", 2025), normalize_work_key(title, "li", 2025))
        with self.mock_http(respond):
            pool = run_part_a_m2(self.config, self.selection, self.cache)
        funnel = pool.funnels[0]
        self.assertEqual((funnel.raw_citation_records, funnel.deduplicated_total), (5, 3))
        self.assertEqual(funnel.selected_for_fulltext + funnel.skipped_by_budget, 3)
        merged = next(row for row in pool.candidates if row.arxiv_id == "2406.10001")
        self.assertEqual(
            (merged.year, merged.venue, merged.doi), (2025, "ACL", "10.18653/v1/2025.acl-long.100")
        )
        self.assertTrue({"arxiv", "doi", "s2", "openalex"} <= {v.source for v in merged.merged_versions})
        self.assertEqual(merged.authors[0].role_hint.value, "sole")
        self.assertEqual(merged.authors[0].h_index, 40)
        self.assertEqual([row.citing_work_id for row in pool.candidates], ["W1-C01", "W1-C02", "W1-C03"])

    def test_openalex_uses_public_page_when_cursor_needs_an_api_key(self):
        calls = []

        def respond(request):
            query = request.url.params
            calls.append(query.get("cursor") or query["page"])
            if query.get("cursor") == "*":
                return httpx.Response(
                    200, json={"results": [{"id": "W1"}] * 100, "meta": {"count": 101, "next_cursor": "next"}}
                )
            if query.get("cursor") == "next":
                return httpx.Response(401)
            self.assertEqual(query["page"], "2")
            return httpx.Response(200, json={"results": [{"id": "W101"}], "meta": {"count": 101}})

        with self.mock_http(respond):
            pages = list(_oa_rows(PublicHTTP(self.cache, 3), "W100"))
        self.assertEqual(calls, ["*", "next", "2"])
        self.assertEqual([len(page) for page in pages], [100, 1])

    def test_numeric_ranges_match_whole_numbers(self):
        for text in ("Use [10-14].", "Use [10, 12].", "Use [10–14, 21].", "Use [3, 10–12, 48]."):
            self.assertTrue(matches_numeric_citation(text, 12), text)
        for text in ("Use [1, 21].", "Use [112].", "Use [10-11, 13-22]."):
            self.assertFalse(matches_numeric_citation(text, 12), text)

    def test_pdf_rejoins_wrapped_author_year_and_numeric_groups(self):
        paragraphs, _ = _pdf_structure(
            [
                "1 Introduction",
                "Earlier studies (Gao et al., 2023;",
                "Wang et al., 2023; Sun et al., 2024) use several methods.",
                "We extend [3, 15–",
                "17, 48] for the current setting.",
            ]
        )
        self.assertEqual(len(paragraphs), 2)
        self.assertIn("Gao et al., 2023; Wang et al., 2023;", paragraphs[0].text)
        self.assertTrue(matches_numeric_citation(paragraphs[1].text, 16))

    def test_similar_title_different_author_does_not_bind_other_citation(self):
        work = self.work.model_copy(
            update={
                "title": "Instance Weighting for Neural Machine Translation Domain Adaptation",
                "year": 2017,
                "first_author_surname": "Wang",
            }
        )
        html = f"""<article><h1>Methods</h1><p>Our objective generalizes
        [<a href="#r1">19</a>, <a href="#r2">20</a>].</p>
        <li class="ltx_bibitem" id="r1">B. Chen, 2017. Cost Weighting for Neural Machine Translation Domain Adaptation.</li>
        <li class="ltx_bibitem" id="r2">R. Wang, 2017. {work.title}.</li></article>"""
        _, slices = parse_arxiv_html(html.encode(), work, "C1")
        self.assertEqual([s.anchor_text for s in slices], ["20"])
        _, frozen = parse_arxiv_html(html.encode(), work, "C1", legacy_frozen=True)
        self.assertEqual([s.anchor_text for s in frozen], ["19", "20"])

    def test_arxiv_frontmatter_links_extension_without_contact_info(self):
        html = f"""<article><h1>New paper</h1>
        <span class="ltx_note_frontmatter"><span class="ltx_note_content">
        Contact author@example.org for additional information about [3].
        This paper extends our earlier work <cite>[<a href="#ref">3</a>]</cite> to other tasks.
        </span></span><section><p>We describe SumCoT here.</p></section>
        <li class="ltx_bibitem" id="ref">Wang et al. 2023. {_TITLE}.</li></article>"""
        paragraphs, slices = parse_arxiv_html(html.encode(), self.work, "C1")
        self.assertEqual([s.anchor_text for s in slices], ["[3]"])
        self.assertEqual(paragraphs[0].text, "We describe SumCoT here.")
        self.assertIn("extends our earlier work", slices[0].initial_text)
        self.assertNotIn("@", slices[0].initial_text)

    def test_arxiv_dom_binds_bibref_and_preserves_paragraph_order(self):
        paragraphs, hits = parse_arxiv_html(_HTML.encode(), self.work, "W1-C01", "wang")
        self.assertEqual([p.para_idx for p in paragraphs], [0, 1, 2])
        self.assertEqual([p.section_title for p in paragraphs], ["Introduction", "Methods", "Methods"])
        self.assertEqual([(hit.para_idx, hit.anchor_text) for hit in hits], [(1, "[12]")])
        self.assertIn(_TITLE, hits[0].bib_entry_matched)
        self.assertEqual(hits[0].initial_text, paragraphs[1].text)

    def test_pdf_reference_resolves_numeric_range(self):
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), "1 Introduction")
            page.insert_text((50, 105), "This unrelated result follows [1, 21].")
            page.insert_text((50, 130), "Our algorithm extends the published baseline [10-14].")
            page.insert_text((50, 170), "References")
            page.insert_text((50, 195), "[12] Yiming Wang, Zhuosheng Zhang, Rui Wang. 2023.")
            page.insert_text((50, 215), _TITLE[:78])
            page.insert_text((50, 235), _TITLE[78:])
            pdf = document.tobytes()
        paragraphs, hits = parse_pdf(pdf, self.work, "W1-C01", "wang")
        self.assertEqual(len(paragraphs), 2)
        self.assertEqual([(hit.para_idx, hit.anchor_text) for hit in hits], [(1, "[10-14]")])

    def test_sg_net_print_years_and_numeric_precedence(self):
        title = "SG-Net: Syntax Guided Transformer for Language Representation"
        work = self.work.model_copy(
            update={
                "title": title,
                "year": 2020,
                "arxiv_id": "2012.13915",
                "doi": "10.1109/TPAMI.2020.3046683",
                "core_method_anchors": ["SG-Net"],
            }
        )
        for year in (2021, 2022):
            with self.subTest(year=year):
                refs = ["References", f"[29] Zhuosheng Zhang. {year}. {title}."]
                with patch(
                    "citeprobe.retrieval._text._pdf_blocks",
                    return_value=[
                        f"Another study by Zhang et al., {year} gave a different result [14].",
                        "We extend the existing parser [29].",
                        *refs,
                    ],
                ):
                    _, hits = parse_pdf(b"", work, "W1-C01", "zhang")
                self.assertEqual([(hit.para_idx, hit.anchor_text) for hit in hits], [(1, "[29]")])
                self.assertIn(title, hits[0].bib_entry_matched)
        with patch(
            "citeprobe.retrieval._text._pdf_blocks", return_value=["Our approach builds on SG-Net.", *refs]
        ):
            _, hits = parse_pdf(b"", work, "W1-C01", "zhang")
        self.assertEqual([hit.anchor_text for hit in hits], ["SG-Net"])

    def test_parser_method_anchors_are_document_fallbacks(self):
        work = self.work.model_copy(update={"work_id": "W4", "core_method_anchors": ["MAPS"]})
        reference = f"Yiming Wang. 2023. {_TITLE}."
        plain = ["The system maps the inputs.", "We use MAPS.", f"We follow {_TITLE}."]
        author_year = "We follow Wang et al. (2023)."
        inputs = (
            (parse_arxiv_html, "<a href='#target'>[6]</a>", "<a href='#other'>[2]</a>"),
            (
                parse_grobid_tei,
                "<ref type='bibr' target='#target'>[6]</ref>",
                "<ref type='bibr' target='#other'>[2]</ref>",
            ),
            (parse_pdf, "[6]", ""),
        )
        for parser, explicit, unrelated in inputs:
            cases = [
                ([plain[0]], []),
                (plain, [(1, "MAPS"), (2, _TITLE)]),
                ([*plain, author_year], [(3, "Wang et al. (2023)")]),
                ([*plain, f"We cite {explicit}."], [(3, "[6]")]),
            ]
            if unrelated:
                cases.append(([f"We compare MAPS and Wang et al. (2023) with {unrelated}."], []))
            for paragraphs, expected in cases:
                with self.subTest(parser=parser.__name__, paragraphs=paragraphs):
                    body = "".join(f"<p>{p}</p>" for p in paragraphs)
                    if parser is parse_arxiv_html:
                        payload = f"""<article><h2>Methods</h2>{body}
                            <div class="ltx_bibliography"><ul><li id="target">{reference}</li></ul></div>
                            </article>""".encode()
                    elif parser is parse_grobid_tei:
                        payload = f"""<TEI xmlns="http://www.tei-c.org/ns/1.0">
                            <text><body><div><head>Methods</head>{body}</div></body>
                            <back><biblStruct xml:id="target">{reference}</biblStruct></back></text>
                            </TEI>""".encode()
                    else:
                        payload = b""
                    with patch(
                        "citeprobe.retrieval._text._pdf_blocks",
                        return_value=[*paragraphs, "References", f"[6] {reference}"],
                    ):
                        _, hits = parser(payload, work, "W4-C01", "wang")
                    self.assertEqual([(hit.para_idx, hit.anchor_text) for hit in hits], expected)

    def test_model_anchor_replay_propagates_missing_cache(self):
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        publication = Publication(_TITLE, 2023, "ACL", doi=_DOI)
        with self.assertRaises(CacheMissInReplayError):
            _anchors(LLMClient(cache=replay), publication, "Paper abstract", True)

    def test_http_429_backoff_and_strict_replay(self):
        hits = []

        def respond(request):
            hits.append(request)
            return httpx.Response(429 if len(hits) <= 3 else 200, json={"results": []})

        with self.mock_http(respond), patch("citeprobe.infra._http.time.sleep") as sleep:
            http = PublicHTTP(self.cache, 4)
            self.assertEqual(
                http.json("s2", "https://api.semanticscholar.org/graph/v1/paper/first"), {"results": []}
            )
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4])
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with patch("citeprobe.infra._http.httpx.Client") as network:
            self.assertEqual(PublicHTTP(replay, 1).json("s2", str(hits[0].url)), {"results": []})
            network.assert_not_called()

    def test_public_download_pins_address_and_validates_each_redirect(self):
        seen = []

        def resolve(host, *_args, **_kwargs):
            addresses = {
                "paper.test": ["1.1.1.1"],
                "copy.test": ["8.8.8.8"],
                "mixed.test": ["8.8.8.8", "192.168.1.1"],
            }
            return [(2, 1, 6, "", (address, 443)) for address in addresses[host]]

        def respond(request):
            host = request.headers["host"]
            seen.append((host, request.url.host, request.extensions["sni_hostname"]))
            if host == "paper.test":
                destination = {"/blocked": "https://127.0.0.1/paper", "/public": "https://copy.test/paper"}
                return httpx.Response(302, headers={"Location": destination[request.url.path]})
            return httpx.Response(200, content=b"public control")

        with (
            self.mock_http(respond, pin_public_ip=True),
            patch("citeprobe.infra._http.getproxies", return_value={}),
            patch("citeprobe.infra._http.socket.getaddrinfo", side_effect=resolve),
        ):
            http = PublicHTTP(self.cache, 4)
            self.assertFalse(http.get("public", "https://paper.test/blocked").ok)
            self.assertFalse(http.get("public", "https://mixed.test/paper").ok)
            public = http.get("public", "https://paper.test/public")
            self.assertEqual((public.url, public.body), ("https://copy.test/paper", b"public control"))
            self.assertEqual(http.remaining, 0)
        self.assertEqual(
            seen,
            [
                ("paper.test", "1.1.1.1", "paper.test"),
                ("paper.test", "1.1.1.1", "paper.test"),
                ("copy.test", "8.8.8.8", "copy.test"),
            ],
        )
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with patch("citeprobe.infra._http.socket.getaddrinfo") as resolver:
            self.assertEqual(PublicHTTP(replay, 4).get("public", "https://paper.test/public"), public)
            resolver.assert_not_called()

    def test_auth_headers_stay_on_the_configured_api_origin(self):
        def respond(request):
            self.assertEqual(request.url.host, "api.semanticscholar.org")
            self.assertEqual(request.headers["x-api-key"], "test-key")
            if request.url.path.endswith("/author/batch"):
                return httpx.Response(307, headers={"Location": "https://other.test/collect"})
            return httpx.Response(200, json={"results": []})

        with patch.dict("os.environ", {"S2_API_KEY": "test-key"}), self.mock_http(respond):
            public = PublicHTTP(self.cache, 2)
            with self.assertRaises(FetchError):
                public.post_json(
                    "s2", "https://api.semanticscholar.org/graph/v1/author/batch", {}, {"ids": ["a"]}
                )
            with self.assertRaises(FetchError):
                public.json("s2", "https://other.test/graph/v1/paper/a")
            self.assertEqual(
                public.json("s2", "https://api.semanticscholar.org/graph/v1/paper/a"), {"results": []}
            )

    def test_public_proxies_preserve_hostname_without_local_dns(self):
        client_type = httpx.Client

        def respond(request):
            self.assertEqual(request.url.host, "paper.test")
            self.assertEqual(request.headers["host"], "paper.test")
            self.assertNotIn("sni_hostname", request.extensions)
            if request.url.path == "/blocked":
                return httpx.Response(302, headers={"location": "https://127.0.0.1/secret"})
            return httpx.Response(200, content=b"public result")

        for proxies, expected in (
            ({"all": " socks5://proxy.test:1080 "}, "socks5://proxy.test:1080"),
            ({"https": "https://proxy.test", "all": "http://other.test"}, "https://proxy.test"),
        ):
            with (
                self.subTest(proxy=expected),
                patch("citeprobe.infra._http.getproxies", return_value=proxies),
                patch("citeprobe.infra._http.proxy_bypass", return_value=False),
                patch("citeprobe.infra._http.socket.getaddrinfo") as resolver,
                patch(
                    "citeprobe.infra._http.httpx.Client",
                    side_effect=lambda **_: client_type(transport=httpx.MockTransport(respond)),
                ) as client,
            ):
                http = PublicHTTP(self.cache, 4)
                public = http.get("public", f"https://paper.test/{expected.split(':')[0]}")
                self.assertEqual(public.body, b"public result")
                for url in (
                    "https://localhost/paper",
                    "https://192.168.1.1/paper",
                    "https://paper.test:8080/paper",
                    "https://paper.test/blocked",
                ):
                    self.assertEqual(http.get("public", url), Download("", 0))
                resolver.assert_not_called()
                self.assertEqual(client.call_count, 2)
                self.assertTrue(
                    all(
                        call.kwargs == {"proxy": expected, "trust_env": False}
                        for call in client.call_args_list
                    )
                )

    def test_public_proxy_initialization_errors_return_failed_download(self):
        with (
            patch("citeprobe.infra._http.proxy_bypass", return_value=False),
            patch("citeprobe.infra._http.getproxies", return_value={"all": "socks5://proxy.test"}),
            patch("citeprobe.infra._http.socket.getaddrinfo") as resolver,
        ):
            for error in (ValueError, ImportError, RuntimeError):
                with (
                    self.subTest(error=error),
                    patch("citeprobe.infra._http.httpx.Client", side_effect=error),
                ):
                    result = PublicHTTP(self.cache, 1).get("public", f"https://paper.test/{error.__name__}")
                    self.assertEqual(result, Download("", 0))
            resolver.assert_not_called()

    def test_public_downgrade_decodes_gzip_and_api_downgrade_stays_blocked(self):
        requests = []

        def respond(request):
            requests.append(str(request.url))
            if request.url.host == "doi.org":
                self.assertNotIn("x-api-key", request.headers)
                return httpx.Response(302, headers={"location": "http://paper.test/html"})
            if request.url.host == "api.semanticscholar.org":
                self.assertEqual(request.headers["x-api-key"], "test-key")
                return httpx.Response(302, headers={"location": str(request.url.copy_with(scheme="http"))})
            self.assertIn("gzip", request.headers["accept-encoding"])
            content = b"public result" if request.url.path == "/html" else b"x" * 200
            encoded = gzip.compress(content)
            return httpx.Response(
                200,
                headers={
                    "content-type": "  Text/HTML  ; charset=utf-8",
                    "content-encoding": "gzip",
                    "content-length": str(len(encoded)),
                },
                stream=httpx.ByteStream(encoded),
            )

        with (
            self.mock_http(respond),
            patch.dict("os.environ", {"S2_API_KEY": "test-key"}),
            patch("citeprobe.infra._http._DATA_LIMIT", 32),
        ):
            http = PublicHTTP(self.cache, 4)
            public = http.get("public", "https://doi.org/10.4000/example")
            self.assertEqual(public, Download("http://paper.test/html", 200, "text/html", b"public result"))
            api_url = "https://api.semanticscholar.org/graph/v1/paper/example"
            self.assertEqual(http.get("s2", api_url), Download("", 0))
            self.assertEqual(http.get("public", "http://paper.test/large"), Download("", 0))
        self.assertEqual(
            requests,
            ["https://doi.org/10.4000/example", "http://paper.test/html", api_url, "http://paper.test/large"],
        )

    def test_http_body_limit_stops_stream_and_provenance_omits_secrets(self):
        class OversizedStream(httpx.SyncByteStream):
            def __iter__(self):
                yield b"A" * 65536
                yield b"B" * 65536
                raise AssertionError("Read beyond the size limit")

        def respond(request):
            if request.url.path == "/large":
                return httpx.Response(200, stream=OversizedStream())
            return httpx.Response(200, content=b"ok")

        with self.mock_http(respond), patch("citeprobe.infra._http._DATA_LIMIT", 65536):
            http = PublicHTTP(self.cache, 2)
            self.assertFalse(http.get("public", "https://paper.test/large").ok)
            control = http.get("public", "https://paper.test/small?X-Amz-Signature=test-signature")
            self.assertEqual((control.body, control.url), (b"ok", "https://paper.test/small"))
        for unsafe in (
            "javascript:void(0)",
            "https://user:password@paper.test/paper",
            "http://[broken",
            "http://[::1]/paper",
        ):
            self.assertEqual(safe_source_url(unsafe), "")
        self.assertEqual(
            safe_source_url("https://paper.test/paper?id=other&sig=value", reject_signed=True), ""
        )

    def test_exhausted_http_budget_replays_m3_l4_without_hiding_misses(self):
        config = self.config.model_copy(
            update={
                "api_budget": self.config.api_budget.model_copy(
                    update={"max_http_requests": 1},
                )
            }
        )
        pool = self._fulltext_pool(
            "Unavailable after one request", doi="10.4000/paper", arxiv_id="2412.12345"
        )

        def respond(request):
            self.assertEqual(request.url.host, "doi.org")
            return httpx.Response(403)

        with self.mock_http(respond):
            online, _ = run_part_a_m3(config, self.selection, pool, self.cache)
        self.assertEqual(online.documents[0].version_read.source_tier, "L4_none")
        self.assertIn("Part A HTTP request budget exhausted", online.documents[0].fallback_notes)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Network called in replay: {request.url}")):
            offline, _ = run_part_a_m3(config, self.selection, pool, replay)
            with self.assertRaises(CacheMissInReplayError):
                PublicHTTP(replay, 1).get("public", "https://example.test/never-attempted")
            with self.assertRaisesRegex(FetchError, "budget exhausted"):
                PublicHTTP(replay, 0).get("public", "https://example.test/never-attempted")
        self.assertEqual(online, offline)

    def test_exhausted_retry_remains_a_budget_error_in_replay(self):
        url = "https://api.semanticscholar.org/graph/v1/paper/x"
        with self.mock_http(lambda request: httpx.Response(429)), patch("citeprobe.infra._http.time.sleep"):
            self.assertEqual(PublicHTTP(self.cache, 4).get("s2", url).status, 429)
            with self.assertRaisesRegex(FetchError, "budget exhausted"):
                PublicHTTP(self.cache, 1).get("s2", url)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Network called in replay: {request.url}")):
            with self.assertRaisesRegex(FetchError, "budget exhausted"):
                PublicHTTP(replay, 1).get("s2", url)
            self.assertEqual(PublicHTTP(replay, 4).get("s2", url).status, 429)

    def test_403_falls_back_to_validated_preprint_and_unavailable_stops(self):
        def candidate(index, title, doi):
            return CitingCandidate(
                citing_work_id=f"W1-C{index:02d}",
                target_work_id="W1",
                target_work_year=2023,
                canonical_title=title,
                year=2024,
                venue="Example Journal",
                doi=doi,
                merged_versions=[VersionRef(source="doi", url=f"https://doi.org/{doi}", doi=doi)],
                authors=[CitingAuthorRaw(name="Kai Li", author_position=1)],
            )

        fallback = candidate(1, "Efficient Grounded Generation for Scientific Documents", "10.4000/closed")
        missing = candidate(2, "Analysis of Unavailable Scientific Documents", "10.4000/missing")
        pool = CandidatePoolResult(
            funnels=[
                {
                    "target_work_id": "W1",
                    "raw_citation_records": 2,
                    "deduplicated_total": 2,
                    "selected_for_fulltext": 2,
                    "skipped_by_budget": 0,
                }
            ],
            candidates=[fallback, missing],
        )

        def respond(request):
            if request.url.host == "doi.org":
                return httpx.Response(403, text="Subscription required")
            if request.url.host == "api.openalex.org":
                return httpx.Response(200, json={"results": []})
            if request.url.path == "/api/query":
                entries = ""
                if fallback.canonical_title in request.url.params["search_query"]:
                    entries = "".join(
                        f"""
                    <entry><id>https://arxiv.org/abs/{identifier}</id>
                    <title>{fallback.canonical_title}</title><author><name>{name}</name></author></entry>
                    """
                        for identifier, name in [("2406.10001v1", "Robin Smith"), ("2406.10002v2", "Kai Li")]
                    )
                return httpx.Response(
                    200, content=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
                )
            if request.url.path == "/html/2406.10002v2":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html; charset=utf-8"})
            self.fail(f"Unexpected request: {request.url}")

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual(
            [d.version_read.source_tier for d in corpus.documents], ["L3_preprint_fallback", "L4_none"]
        )
        self.assertFalse(corpus.documents[1].has_fulltext)
        self.assertEqual(corpus.documents[1].initial_slices, [])
        self.assertIn("HTTP 403", traces[0].observed_gap)
        self.assertIn("2406.10002v2", traces[0].action_result)
        self.assertEqual(traces[0].trigger_code, TriggerCode.T3_Preprint_Fallback)
        self.assertEqual(len(traces), 1)
        self.assertEqual(DecisionTraceEvent.model_validate_json(traces[0].model_dump_json()), traces[0])

    def test_pipeline_writes_all_four_contracts_and_replays(self):
        oa_work = {
            "id": "https://openalex.org/W100",
            "title": _TITLE,
            "publication_year": 2023,
            "doi": f"https://doi.org/{_DOI}",
            "cited_by_count": 25,
            "authorships": [
                {"author": {"id": "https://openalex.org/A21", "display_name": "Rui Wang"}},
                {"author": {"id": "https://openalex.org/A22", "display_name": "Zhuosheng Zhang"}},
            ],
        }
        citation_title = "Efficient Grounded Generation for Scientific Documents"

        def respond(request):
            path = request.url.path
            if request.url.host == "dblp.org" and path.endswith("/w/RuiWang15.xml"):
                return httpx.Response(200, text=_DBLP)
            if path.startswith("/graph/v1/paper/DOI:"):
                return httpx.Response(
                    200, json={"paperId": "w1", "title": _TITLE, "year": 2023, "externalIds": {"DOI": _DOI}}
                )
            if path == "/graph/v1/paper/w1/citations":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "citingPaper": {
                                    "paperId": "s1",
                                    "title": citation_title,
                                    "year": 2024,
                                    "externalIds": {"ArXiv": "2406.10002"},
                                    "authors": [{"name": "Kai Li"}],
                                }
                            }
                        ]
                    },
                )
            if path.startswith("/works/https://doi.org/"):
                return httpx.Response(200, json=oa_work)
            if path == "/authors":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {"id": "https://openalex.org/A21", "display_name": "Rui Wang"},
                            {"id": "https://openalex.org/A22", "display_name": "Rui Wang"},
                            {"id": "https://openalex.org/A23", "display_name": "Rui Wang"},
                        ]
                    },
                )
            if path == "/works":
                key = request.url.params.get("filter")
                return httpx.Response(200, json={"results": [oa_work] if key == "author.id:A21" else []})
            if path == "/html/2406.10002":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            self.fail(f"Unexpected request: {request.url}")

        with self.mock_http(respond):
            paths = run_part_a(
                self.config, self.directory / "part_a", self.cache, LLMClient(cache=self.cache)
            )
        works = read_json_model(paths["representative_works"], WorkSelectionResult)
        self.assertEqual(works.resolved_author_ids["dblp"], ["w/RuiWang15"])
        self.assertEqual(works.resolved_author_ids["openalex"], ["A21"])
        self.assertTrue(any("A23" in error for error in works.excluded_homonyms))
        self.assertIn("SumCoT", works.representative_works[0].core_method_anchors)
        self.assertTrue(works.representative_works[0].resource_anchors)
        pool = read_json_model(paths["citing_candidates"], CandidatePoolResult)
        self.assertEqual(len(pool.candidates), 1)
        corpus = read_json_model(paths["parsed_citations"], ParsedCorpusResult)
        self.assertEqual(len(CorpusStore(corpus).expand_context("W1-C01", para_idx=1, window=2)), 3)
        traces = read_jsonl_models(paths["part_a_traces"], DecisionTraceEvent)
        self.assertEqual(traces[0].trigger_code, TriggerCode.T1_Disambiguation)
        self.assertIn("NICT", traces[0].conclusion_delta)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with patch("citeprobe.infra._http.httpx.Client") as network:
            result = run_part_a(self.config, self.directory / "replay", replay, LLMClient(cache=replay))
        network.assert_not_called()
        self.assertEqual(read_json_model(result["parsed_citations"], ParsedCorpusResult), corpus)

    def test_frozen_curated_anchors_are_available_without_a_model(self):
        cfg = load_scholar_config(_CONFIG.with_name("wang_rui_full.yaml"))
        expected = {
            "W1": ("instance weighting", "IWSLT domain adaptation benchmark"),
            "W2": ("SG-Net", "SQuAD 2.0"),
            "W3": ("SumCoT", "XSum expert annotations"),
            "W4": ("MAPS", "WMT22 translation test set"),
        }
        with patch.object(LLMClient, "chat_json") as model:
            for work in cfg.pinned_works:
                with self.subTest(work=work.work_id):
                    core, resource = _anchors(
                        LLMClient(cache=self.cache),
                        Publication(
                            work.title,
                            work.year,
                            work.venue,
                            doi=work.doi,
                            arxiv=work.arxiv_id,
                        ),
                        "",
                        True,
                        legacy_frozen=cfg.legacy_frozen_replay,
                    )
                    self.assertIn(expected[work.work_id][0], core)
                    self.assertIn(expected[work.work_id][1], resource)
                    self.assertFalse({x.casefold() for x in core} & {x.casefold() for x in resource})
                    self.assertNotIn(work.title, core)
                    if work.work_id == "W2":
                        self.assertIn("GLUE", resource)
            model.assert_not_called()

    def test_s2_and_openalex_enrich_the_same_author_without_overwriting_metrics(self):
        title = "Efficient Grounded Generation for Scientific Documents"
        source = {
            "citingPaper": {
                "paperId": "s1",
                "title": title,
                "year": 2024,
                "externalIds": {"DOI": "10.4000/study"},
                "authors": [
                    {"authorId": str(i), "name": name}
                    for i, name in enumerate(("Kai Li", "Tess Sun", "Anne Doe"), 1)
                ],
            }
        }
        requests = []

        def respond(request):
            requests.append((request.method, request.url.path))
            if request.url.path == "/works/https://doi.org/10.4000/study":
                return httpx.Response(
                    200,
                    json={
                        "id": "https://openalex.org/W200",
                        "doi": "https://doi.org/10.4000/study",
                        "title": title,
                        "publication_year": 2024,
                        "authorships": [
                            {
                                "author": {"id": f"https://openalex.org/A{i}", "display_name": name},
                                "institutions": [{"display_name": "Test University"}] if i == 1 else [],
                            }
                            for i, name in enumerate(("Kai Li", "Tess Sun", "Anne Doe"), 1)
                        ],
                        "locations": [
                            {
                                "is_oa": True,
                                "version": "acceptedVersion",
                                "pdf_url": "https://example.test/open.pdf",
                            }
                        ],
                    },
                )
            if request.url.path == "/authors":
                self.assertEqual(request.url.params["filter"], "openalex_id:A1|A3")
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {"id": "https://openalex.org/A1", "summary_stats": {"h_index": 53}},
                        ]
                    },
                )
            if request.url.path == "/graph/v1/author/batch":
                self.assertEqual(request.method, "POST")
                self.assertEqual(json.loads(request.content), {"ids": ["1", "2", "3"]})
                return httpx.Response(
                    200,
                    json=[
                        {"authorId": "3", "hIndex": 47, "citationCount": 5500, "affiliations": ["Lab C"]},
                        {"authorId": "1", "hIndex": 31, "citationCount": 6000, "affiliations": ["Wrong Lab"]},
                        {"authorId": "2", "hIndex": 22, "citationCount": 900, "affiliations": ["Lab B"]},
                    ],
                )
            self.fail(f"Unexpected {request.method} {request.url}")

        row = _s2_record(source)
        with self.mock_http(respond):
            http = PublicHTTP(self.cache, 3)
            _add_openalex_work(http, row)
            _enrich(http, [row])
        self.assertIn(("POST", "/graph/v1/author/batch"), requests)
        self.assertEqual(
            [(a.openalex_author_id, a.h_index, a.cited_by_count, a.affiliation) for a in row.authors],
            [
                ("A1", 53, 6000, "Test University"),
                ("A2", 22, 900, "Lab B"),
                ("A3", 47, 5500, "Lab C"),
            ],
        )
        self.assertTrue(any(v.source == "openalex_preprint_pdf" for v in row.versions))
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        replay_row = _s2_record(source)
        with self.mock_http(lambda request: self.fail(f"Network called in replay: {request.url}")):
            http = PublicHTTP(replay, 0)
            _add_openalex_work(http, replay_row)
            _enrich(http, [replay_row])
        self.assertEqual(replay_row, row)

    def test_openalex_enrichment_rejects_same_title_with_another_identity(self):
        title = "A Syntax Guided Model for Scientific Documents"
        row = _s2_record(
            {
                "citingPaper": {
                    "title": title,
                    "year": 2024,
                    "externalIds": {"DOI": "10.4000/expected"},
                    "authors": [{"name": "Kai Li"}],
                }
            }
        )
        conflicting = {
            "id": "https://openalex.org/W900",
            "title": title,
            "publication_year": 2024,
            "doi": "10.4000/different",
            "authorships": [
                {"author": {"display_name": "Kai Li", "id": "https://openalex.org/A900"}},
            ],
            "locations": [{"is_oa": True, "pdf_url": "https://arxiv.org/pdf/2412.99999"}],
        }
        with self.mock_http(lambda request: httpx.Response(200, json=conflicting)):
            _add_openalex_work(PublicHTTP(self.cache, 1), row)
        self.assertEqual((row.arxiv, row.pdf, row.authors[0].openalex_author_id), ("", "", ""))

    def test_collects_both_openalex_target_versions_and_deduplicates(self):
        def paper(index):
            return {
                "id": f"https://openalex.org/W{index}",
                "title": f"Independent citing work {index}",
                "publication_year": 2025,
                "authorships": [{"author": {"display_name": "Kai Li", "id": "https://openalex.org/A10"}}],
            }

        def respond(request):
            path = request.url.path
            if path == "/works/https://doi.org/10.48550/arXiv.2305.13412":
                return httpx.Response(
                    200,
                    json={
                        "id": "https://openalex.org/W101",
                        "title": _TITLE,
                        "doi": "https://doi.org/10.48550/arXiv.2305.13412",
                    },
                )
            if path == "/graph/v1/paper/w1/citations":
                return httpx.Response(200, json={"data": []})
            if path == "/works":
                rows = {"cites:W100": [paper(200)], "cites:W101": [paper(200), paper(201)]}
                return httpx.Response(200, json={"results": rows[request.url.params["filter"]]})
            if path == "/authors":
                return httpx.Response(200, json={"results": []})
            self.fail(f"Unexpected URL: {request.url}")

        with self.mock_http(respond):
            result = run_part_a_m2(self.config, self.selection, self.cache)
        self.assertEqual(result.funnels[0].raw_citation_records, 3)
        self.assertEqual(result.funnels[0].deduplicated_total, 2)

    def _fulltext_pool(self, title, **fields):
        candidate = CitingCandidate(
            citing_work_id="W1-C01",
            target_work_id="W1",
            target_work_year=2023,
            canonical_title=title,
            year=2024,
            merged_versions=[VersionRef(source="s2")],
            authors=[CitingAuthorRaw(name="Kai Li", author_position=1)],
            **fields,
        )
        return CandidatePoolResult(
            funnels=[
                {
                    "target_work_id": "W1",
                    "raw_citation_records": 1,
                    "deduplicated_total": 1,
                    "selected_for_fulltext": 1,
                    "skipped_by_budget": 0,
                }
            ],
            candidates=[candidate],
        )

    def test_m2_aligned_versions_deduplicate_and_m3_records_the_real_fallback_path(self):
        title = "A Syntax Guided Model for Scientific Documents"
        doi = "10.4000/closed"
        pdf_url = "https://arxiv.org/pdf/2412.12346v2.pdf"
        requests = []
        authorships = [
            {
                "author": {"id": f"https://openalex.org/A{i}", "display_name": name},
                "institutions": [{"display_name": f"Test Institute {i}"}],
            }
            for i, name in enumerate(("Xiaojun Wan", "Guoqing Wang"), 1)
        ]
        formal = {
            "id": "https://openalex.org/W200",
            "title": title,
            "publication_year": 2024,
            "doi": doi,
            "authorships": authorships,
        }
        preprint = {
            "id": "https://openalex.org/W201",
            "publication_year": 2024,
            "type": "preprint",
            "title": f"{title}: Extensions and Preliminary Experiments",
            "authorships": authorships,
            "doi": "10.48550/arXiv.2412.12346",
        }

        def respond(request):
            path = request.url.path
            requests.append((request.url.host, path))
            if path == "/graph/v1/paper/w1/citations":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "citingPaper": {
                                    "paperId": "formal",
                                    "title": title,
                                    "year": 2024,
                                    "externalIds": {"DOI": doi},
                                    "openAccessPdf": {"url": pdf_url},
                                    "authors": [
                                        {"name": "Xiao-Jun Wan", "authorId": "1"},
                                        {"name": "Guo-Qing Wang", "authorId": "2"},
                                    ],
                                }
                            }
                        ]
                    },
                )
            if path == "/works/https://doi.org/10.48550/arXiv.2305.13412":
                return httpx.Response(404)
            if path == "/works":
                return httpx.Response(200, json={"results": [preprint]})
            if path == f"/works/https://doi.org/{doi}":
                return httpx.Response(
                    200,
                    json={
                        **formal,
                        "locations": [
                            {
                                "is_oa": True,
                                "version": "submittedVersion",
                                "pdf_url": pdf_url,
                            }
                        ],
                    },
                )
            if path == "/authors":
                return httpx.Response(401)
            if path == "/graph/v1/author/batch":
                self.assertEqual(json.loads(request.content), {"ids": ["1", "2"]})
                return httpx.Response(
                    200,
                    json=[
                        {"authorId": "1", "hIndex": 40, "citationCount": 7000},
                        {"authorId": "2", "hIndex": 35, "citationCount": 5000},
                    ],
                )
            if request.url.host == "doi.org":
                return httpx.Response(403)
            if path == "/html/2412.12346v2":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            self.fail(f"Unexpected {request.method} {request.url}")

        with self.mock_http(respond):
            pool = run_part_a_m2(self.config, self.selection, self.cache)
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual((pool.funnels[0].raw_citation_records, pool.funnels[0].deduplicated_total), (2, 1))
        (candidate,) = pool.candidates
        self.assertEqual((candidate.doi, candidate.arxiv_id), (doi, "2412.12346"))
        self.assertEqual(
            [(a.name, a.openalex_author_id, a.h_index, a.affiliation) for a in candidate.authors],
            [
                ("Xiao-Jun Wan", "A1", 40, "Test Institute 1"),
                ("Guo-Qing Wang", "A2", 35, "Test Institute 2"),
            ],
        )
        self.assertEqual(requests[-2:], [("doi.org", f"/{doi}"), ("arxiv.org", "/html/2412.12346v2")])
        self.assertEqual(corpus.documents[0].version_read.source_tier, "L3_preprint_fallback")
        self.assertIn("HTTP 403", corpus.documents[0].fallback_notes)
        self.assertIn("限定于", corpus.documents[0].fallback_notes)
        (trace,) = traces
        self.assertEqual(trace.trigger_code, TriggerCode.T3_Preprint_Fallback)
        self.assertIn("HTTP 403", trace.observed_gap)

    def test_openalex_title_search_continues_when_an_advertised_copy_fails(self):
        title = "Peer paper"
        pool = self._fulltext_pool(title, doi="10.4000/paper")
        pool.candidates[0].merged_versions.append(
            VersionRef(source="openalex", url="https://openalex.org/W300")
        )
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), "This is the OpenAlex published-version copy.")
            pdf = document.tobytes()

        def record(url, version):
            return {
                "title": title,
                "authorships": [{"author": {"display_name": "Kai Li"}}],
                "locations": [{"is_oa": True, "version": version, "pdf_url": url}],
            }

        def respond(request):
            if request.url.path == "/works/W300":
                return httpx.Response(200, json=record("https://example.test/blocked.pdf", "acceptedVersion"))
            if request.url.path == "/works":
                self.assertEqual(request.url.params["search"], title)
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                **record("https://example.test/unrelated.pdf", "publishedVersion"),
                                "doi": "10.4000/different",
                            },
                            record("https://example.test/open.pdf", "publishedVersion"),
                        ]
                    },
                )
            if request.url.path == "/open.pdf":
                return httpx.Response(200, content=pdf, headers={"Content-Type": "application/pdf"})
            if request.url.host == "doi.org" or request.url.path == "/blocked.pdf":
                return httpx.Response(403)
            self.fail(f"Unexpected {request.method} {request.url}")

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual(corpus.documents[0].version_read.source_tier, "L2_acl_pdf")
        self.assertEqual(corpus.documents[0].version_read.read_url, "https://example.test/open.pdf")
        self.assertEqual(traces, [])

    def test_m3_rejects_cross_paper_redirects_and_unsafe_report_links(self):
        pool = self._fulltext_pool(
            "Peer paper",
            doi="10.4000/closed",
            arxiv_id="2412.12345",
            open_access_pdf_url="javascript:void(0)",
        )

        def respond(request):
            if request.url.host == "doi.org" or request.url.path == "/html/2412.12345":
                return httpx.Response(302, headers={"Location": "https://arxiv.org/html/2412.12346"})
            if request.url.path == "/html/2412.12346":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            return httpx.Response(404)

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        document = corpus.documents[0]
        self.assertFalse(document.has_fulltext)
        self.assertEqual(traces, [])
        self.assertEqual(document.version_read.read_url, "https://doi.org/10.4000/closed")
        self.assertNotIn("javascript:", document.fallback_notes)

    def test_ar5iv_abstract_redirect_falls_through_to_arxiv_pdf(self):
        identifier = "2412.12345"
        candidate = self._fulltext_pool("Peer paper", arxiv_id=identifier).candidates[0]
        mirror = f"https://ar5iv.labs.arxiv.org/html/{identifier}"
        pdf_url = f"https://arxiv.org/pdf/{identifier}.pdf"
        requests = []

        def respond(request):
            url = str(request.url)
            requests.append(url)
            if url == mirror:
                return httpx.Response(302, headers={"location": f"https://arxiv.org/abs/{identifier}"})
            if request.url.path.startswith("/abs/"):
                return httpx.Response(200, text=_HTML, headers={"content-type": "text/html"})
            if url == pdf_url:
                return httpx.Response(200, content=b"%PDF-1.7\n", headers={"content-type": "application/pdf"})
            return httpx.Response(404)

        with (
            self.mock_http(respond),
            patch("citeprobe.retrieval._text._pdf_blocks", return_value=["Our approach builds on SumCoT."]),
        ):
            reader = _ReadCandidate(candidate, self.work, PublicHTTP(self.cache, 4), "wang")
            document, trace = reader.run()
        self.assertIn("重定向至非正文页面", reader.attempts[mirror])
        self.assertEqual(
            requests,
            [f"https://arxiv.org/html/{identifier}", mirror, f"https://arxiv.org/abs/{identifier}", pdf_url],
        )
        self.assertIsNone(trace)
        self.assertEqual(document.version_read.parser_engine, "pymupdf")
        self.assertEqual(document.version_read.read_url, pdf_url)

    def test_arxiv_papers_path_retains_verified_fulltext_url(self):
        identifier = "2412.12345"
        candidate = self._fulltext_pool("Peer paper", arxiv_id=identifier).candidates[0]
        url = f"https://arxiv.org/papers/{identifier}v2"
        http = Mock()
        http.get.return_value = Download(url, 200, "text/html", _HTML.encode())
        document = _ReadCandidate(candidate, self.work, http, "wang").html(identifier, "L1_arxiv_html")
        self.assertIsNotNone(document)
        self.assertEqual(document.version_read.read_url, url)
        self.assertEqual(document.version_read.version_label, f"arXiv:{identifier}v2 HTML")

    def test_grobid_rejects_deep_or_dtd_documents(self):
        namespace = 'xmlns="http://www.tei-c.org/ns/1.0"'
        deep = f"<TEI {namespace}><text><body>" + "<div>" * 260 + "<p>test</p>" + "</div>" * 260
        deep += "</body></text></TEI>"
        dtd = f'<!DOCTYPE TEI [<!ENTITY sample "text">]><TEI {namespace}><text><body><p>&sample;</p>'
        dtd += "</body></text></TEI>"
        for content in (deep.encode(), dtd.encode("utf-16")):
            self.assertEqual(parse_grobid_tei(content, self.work, "W1-C01"), ([], []))

    def test_second_arxiv_query_recovers_revised_title_without_accepting_homonym(self):
        title = "Efficient Grounded Generation for Large Scientific Documents with Limited Data"
        pool = self._fulltext_pool(title, doi="10.4000/restricted")
        queries = []

        def respond(request):
            if request.url.host == "doi.org":
                return httpx.Response(403)
            if request.url.host == "api.openalex.org":
                return httpx.Response(200, json={"results": []})
            if request.url.path == "/api/query":
                query = request.url.params["search_query"]
                queries.append(query)
                xml = '<feed xmlns="http://www.w3.org/2005/Atom">'
                if query.startswith("au:li"):
                    self.assertEqual(request.url.params["max_results"], "5")
                    for identifier, author in [("2412.12345v1", "Anne Doe"), ("2412.12346v2", "Kai Li")]:
                        xml += (
                            f"<entry><id>https://arxiv.org/abs/{identifier}</id><title>{title} Robust</title>"
                        )
                        xml += f"<author><name>{author}</name></author></entry>"
                return httpx.Response(200, content=xml + "</feed>")
            if request.url.path == "/html/2412.12346v2":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            self.fail(f"Unexpected document: {request.url}")

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual(
            queries,
            [f'ti:"{title}"', "au:li AND all:efficient AND all:grounded AND all:generation AND all:large"],
        )
        self.assertEqual(corpus.documents[0].version_read.source_tier, "L3_preprint_fallback")
        self.assertEqual(traces[0].trigger_code, TriggerCode.T3_Preprint_Fallback)
        self.assertIn("HTTP 403", traces[0].observed_gap)

    def test_grobid_binds_target_and_falls_back_when_unavailable(self):
        pool = self._fulltext_pool("Peer paper", doi="10.4000/paper")
        pool.candidates[0].merged_versions.append(
            VersionRef(source="openalex_location_pdf", url="https://example.test/paper.pdf")
        )
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), "A real paragraph from the MuPDF fallback.")
            pdf = document.tobytes()
        xml = f"""<TEI xmlns="http://www.tei-c.org/ns/1.0">
          <text><body><div><head>Methods</head>
            <p>Other work <ref type="bibr" target="#b2">(Wang et al., 2023)</ref>.</p>
            <p>We follow <ref type="bibr" target="#b7">[7]</ref> in the experiments.</p>
          </div></body><back><listBibl>
            <biblStruct xml:id="b2"><analytic><title>Another title</title></analytic></biblStruct>
            <biblStruct xml:id="b7"><analytic><title>{_TITLE}</title></analytic>
              <monogr><imprint><date when="2023"/></imprint></monogr></biblStruct>
          </listBibl></back></text></TEI>"""
        for healthy in (True, False):
            with self.subTest(healthy=healthy):

                def respond(request):
                    if request.url.host == "example.test":
                        return httpx.Response(200, content=pdf, headers={"Content-Type": "application/pdf"})
                    if request.url.path == "/api/isalive":
                        return httpx.Response(200 if healthy else 503, text="true")
                    if request.url.path == "/api/processFulltextDocument" and healthy:
                        self.assertEqual(request.method, "POST")
                        self.assertIn(b'name="input"', request.content)
                        return httpx.Response(200, text=xml, headers={"Content-Type": "application/xml"})
                    self.fail(f"Unexpected request: {request.url}")

                cache = SQLiteCache(self.directory / f"grobid-{healthy}.sqlite")
                with (
                    patch.dict("os.environ", {"GROBID_URL": "http://localhost:8070"}),
                    self.mock_http(respond),
                ):
                    result, _ = run_part_a_m3(self.config, self.selection, pool, cache)
                doc = result.documents[0]
                self.assertEqual(doc.version_read.source_tier, "L2_acl_pdf")
                self.assertEqual(doc.version_read.parser_engine, "grobid" if healthy else "pymupdf")
                if healthy:
                    self.assertEqual([(a.para_idx, a.anchor_text) for a in doc.initial_slices], [(1, "[7]")])
                    self.assertEqual(doc.paragraphs[1].section_title, "Methods")
                else:
                    self.assertIn("MuPDF fallback", doc.paragraphs[0].text)


if __name__ == "__main__":
    unittest.main()
