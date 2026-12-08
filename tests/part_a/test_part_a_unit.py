from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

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
from citeprobe.infra import CorpusStore, LLMClient, RateLimiter, SQLiteCache
from citeprobe.part_a._http import PublicHTTP
from citeprobe.part_a._text import _pdf_structure, matches_numeric_citation, parse_arxiv_html, parse_pdf
from citeprobe.part_a.citation_collector import _enrich, _oa_rows, _s2_record, normalize_work_key, run_part_a_m2
from citeprobe.part_a.fulltext_slicer import run_part_a_m3
from citeprobe.part_a.pipeline import run_part_a
from citeprobe.part_a.scholar_profiler import Publication, _anchors, parse_dblp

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
            work_id="W1", title=_TITLE, year=2023, venue="ACL", doi=_DOI,
            arxiv_id="2305.13412", openalex_id="W100", s2_paper_id="w1",
            selection_rationale="Fixed MVP paper", core_method_anchors=["SumCoT"],
        )
        self.selection = WorkSelectionResult(
            scholar_name_zh=self.config.scholar_name_zh, scholar_name_en=self.config.scholar_name_en,
            selection_policy_summary="Pinned", representative_works=[self.work],
        )
        limiter = patch.object(RateLimiter, "wait")
        limiter.start()
        self.addCleanup(limiter.stop)

    @contextmanager
    def mock_http(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)

        with patch("citeprobe.part_a._http.httpx.get", side_effect=client.get), \
             patch("citeprobe.part_a._http.httpx.post", side_effect=client.post):
            yield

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
                "SumCoT", "SumCoT code repository",
                "Dataset and code are publicly available at https://example.test/SumCoT",
                "Data are available from the authors", None,
            ],
        }
        with patch.object(client, "chat_json", return_value=response) as model:
            method, resources = _anchors(client, publication, "Abstract with method and resources.", True)
        model.assert_called_once()
        self.assertIn("Summary Chain-of-Thought (SumCoT)", method)
        self.assertIn("SumCoT", method)
        self.assertIn("XSum expert annotations", resources)
        self.assertIn("SumCoT code repository", resources)
        self.assertFalse(any("available" in anchor or "https://" in anchor for anchor in resources))
        self.assertFalse(set(method) & set(resources))

    def test_versions_merge_without_admitting_old_or_unrelated_papers(self):
        title = "Efficient Grounded Generation for Long Scientific Documents"

        def s2(title, year, article, ids):
            return {"citingPaper": {"paperId": article, "title": title, "year": year, "externalIds": ids,
                                   "authors": [{"name": "Kai Li", "authorId": "1"}]},
                    "intents": ["methodology"], "contexts": ["We use the summary method."]}

        def oa(title, year, id_, doi, name):
            return {"id": f"https://openalex.org/{id_}", "title": title, "publication_year": year,
                    "type": "article", "doi": f"https://doi.org/{doi}",
                    "primary_location": {"source": {"display_name": "ACL"}},
                    "authorships": [{"author": {"id": "https://openalex.org/A10", "display_name": name}}]}

        s2_pages = [
            {"data": [s2(title, 2024, "preprint", {"ArXiv": "2406.10001v2"}),
                      s2("Earlier research", 2022, "earlier", {})], "next": 2},
            {"data": [s2("Other open research", 2025, "other", {"ArXiv": "2510.12345"})]},
        ]
        oa_rows = [oa(title + ".", 2025, "W200", "10.18653/v1/2025.acl-long.100", "Kai Li"),
                   oa(title, 2025, "W300", "10.18653/v1/2025.acl-long.101", "Robin Smith")]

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
                return httpx.Response(200, json={"results": [{
                    "id": "https://openalex.org/A10", "summary_stats": {"h_index": 40},
                    "cited_by_count": 6000, "last_known_institutions": [{"display_name": "Test University"}],
                }]})
            self.fail(f"Unexpected request: {request.url}")

        self.assertEqual(normalize_work_key(title + ".", "LI", 2025),
                         normalize_work_key(title, "li", 2025))
        with self.mock_http(respond):
            pool = run_part_a_m2(self.config, self.selection, self.cache)
        funnel = pool.funnels[0]
        self.assertEqual((funnel.raw_citation_records, funnel.deduplicated_total), (5, 3))
        self.assertEqual(funnel.selected_for_fulltext + funnel.skipped_by_budget, 3)
        merged = next(row for row in pool.candidates if row.arxiv_id == "2406.10001")
        self.assertEqual((merged.year, merged.venue, merged.doi),
                         (2025, "ACL", "10.18653/v1/2025.acl-long.100"))
        self.assertTrue({"arxiv", "doi", "s2", "openalex"} <= {v.source for v in merged.merged_versions})
        self.assertEqual(merged.authors[0].role_hint.value, "sole")
        self.assertEqual(merged.authors[0].h_index, 40)
        self.assertEqual([row.citing_work_id for row in pool.candidates],
                         ["W1-C01", "W1-C02", "W1-C03"])

    def test_openalex_uses_public_page_when_cursor_needs_an_api_key(self):
        calls = []

        def respond(request):
            query = request.url.params
            calls.append(query.get("cursor") or query["page"])
            if query.get("cursor") == "*":
                return httpx.Response(200, json={"results": [{"id": "W1"}] * 100,
                                                 "meta": {"count": 101, "next_cursor": "next"}})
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
        paragraphs, _ = _pdf_structure([
            "1 Introduction", "Earlier studies (Gao et al., 2023;",
            "Wang et al., 2023; Sun et al., 2024) use several methods.",
            "We extend [3, 15–", "17, 48] for the current setting.",
        ])
        self.assertEqual(len(paragraphs), 2)
        self.assertIn("Gao et al., 2023; Wang et al., 2023;", paragraphs[0].text)
        self.assertTrue(matches_numeric_citation(paragraphs[1].text, 16))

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

    def test_http_429_backoff_and_strict_replay(self):
        hits = []

        def respond(request):
            hits.append(request)
            return httpx.Response(429 if len(hits) <= 3 else 200, json={"results": []})

        with self.mock_http(respond), patch("citeprobe.part_a._http.time.sleep") as sleep:
            http = PublicHTTP(self.cache, 4)
            self.assertEqual(http.json("s2", "https://api.semanticscholar.org/graph/v1/paper/first"),
                             {"results": []})
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4])
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with patch("citeprobe.part_a._http.httpx.get") as network:
            self.assertEqual(PublicHTTP(replay, 1).json("s2", str(hits[0].url)), {"results": []})
            network.assert_not_called()

    def test_403_falls_back_to_validated_preprint_and_unavailable_stops(self):
        def candidate(index, title, doi):
            return CitingCandidate(
                citing_work_id=f"W1-C{index:02d}", target_work_id="W1", target_work_year=2023,
                canonical_title=title, year=2024, venue="Example Journal", doi=doi,
                merged_versions=[VersionRef(source="doi", url=f"https://doi.org/{doi}", doi=doi)],
                authors=[CitingAuthorRaw(name="Kai Li", author_position=1)],
            )

        fallback = candidate(1, "Efficient Grounded Generation for Scientific Documents", "10.4000/closed")
        missing = candidate(2, "Analysis of Unavailable Scientific Documents", "10.4000/missing")
        pool = CandidatePoolResult(funnels=[{
            "target_work_id": "W1", "raw_citation_records": 2, "deduplicated_total": 2,
            "selected_for_fulltext": 2, "skipped_by_budget": 0,
        }], candidates=[fallback, missing])

        def respond(request):
            if request.url.host == "doi.org":
                return httpx.Response(403, text="Subscription required")
            if request.url.host == "api.openalex.org":
                return httpx.Response(200, json={"results": []})
            if request.url.path == "/api/query":
                entries = ""
                if fallback.canonical_title in request.url.params["search_query"]:
                    entries = "".join(f"""
                    <entry><id>https://arxiv.org/abs/{identifier}</id>
                    <title>{fallback.canonical_title}</title><author><name>{name}</name></author></entry>
                    """ for identifier, name in [("2406.10001v1", "Robin Smith"), ("2406.10002v2", "Kai Li")])
                return httpx.Response(200, content=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>')
            if request.url.path == "/html/2406.10002v2":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html; charset=utf-8"})
            self.fail(f"Unexpected request: {request.url}")

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual([d.version_read.source_tier for d in corpus.documents],
                         ["L3_preprint_fallback", "L4_none"])
        self.assertFalse(corpus.documents[1].has_fulltext)
        self.assertEqual(corpus.documents[1].initial_slices, [])
        self.assertIn("HTTP 403", traces[0].observed_gap)
        self.assertIn("2406.10002v2", traces[0].action_result)
        self.assertEqual(traces[0].trigger_code, TriggerCode.T3_Preprint_Fallback)
        self.assertEqual(len(traces), 1)
        self.assertEqual(DecisionTraceEvent.model_validate_json(traces[0].model_dump_json()), traces[0])

    def test_pipeline_writes_all_four_contracts_and_replays(self):
        oa_work = {
            "id": "https://openalex.org/W100", "title": _TITLE, "publication_year": 2023,
            "doi": f"https://doi.org/{_DOI}", "cited_by_count": 25, "authorships": [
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
                return httpx.Response(200, json={"paperId": "w1", "title": _TITLE, "year": 2023,
                                                "externalIds": {"DOI": _DOI}})
            if path == "/graph/v1/paper/w1/citations":
                return httpx.Response(200, json={"data": [{"citingPaper": {
                    "paperId": "s1", "title": citation_title, "year": 2024,
                    "externalIds": {"ArXiv": "2406.10002"}, "authors": [{"name": "Kai Li"}],
                }}]})
            if path.startswith("/works/https://doi.org/"):
                return httpx.Response(200, json=oa_work)
            if path == "/authors":
                return httpx.Response(200, json={"results": [
                    {"id": "https://openalex.org/A21", "display_name": "Rui Wang"},
                    {"id": "https://openalex.org/A22", "display_name": "Rui Wang"},
                    {"id": "https://openalex.org/A23", "display_name": "Rui Wang"},
                ]})
            if path == "/works":
                key = request.url.params.get("filter")
                return httpx.Response(200, json={"results": [oa_work] if key == "author.id:A21" else []})
            if path == "/html/2406.10002":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            self.fail(f"Unexpected request: {request.url}")

        with self.mock_http(respond):
            paths = run_part_a(self.config, self.directory / "part_a", self.cache, LLMClient(cache=self.cache))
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
        with patch("citeprobe.part_a._http.httpx.get") as network:
            result = run_part_a(self.config, self.directory / "replay", replay, LLMClient(cache=replay))
        network.assert_not_called()
        self.assertEqual(read_json_model(result["parsed_citations"], ParsedCorpusResult), corpus)

    def test_stage2_curated_anchors_are_available_without_a_model(self):
        cfg = load_scholar_config(_CONFIG.with_name("wang_rui_full.yaml"))
        expected = {"W1": ("instance weighting", "IWSLT domain adaptation benchmark"),
                    "W2": ("SG-Net", "SQuAD 2.0"), "W3": ("SumCoT", "XSum expert annotations"),
                    "W4": ("MAPS", "WMT22 translation test set")}
        with patch.object(LLMClient, "chat_json") as model:
            for work in cfg.pinned_works:
                with self.subTest(work=work.work_id):
                    core, resource = _anchors(LLMClient(cache=self.cache), Publication(
                        work.title, work.year, work.venue, doi=work.doi, arxiv=work.arxiv_id,
                    ), "", True)
                    self.assertIn(expected[work.work_id][0], core)
                    self.assertIn(expected[work.work_id][1], resource)
                    self.assertFalse({x.casefold() for x in core} & {x.casefold() for x in resource})
                    self.assertNotIn(work.title, core)
            model.assert_not_called()

    def test_s2_and_openalex_enrich_the_same_author_without_overwriting_metrics(self):
        title = "Efficient Grounded Generation for Scientific Documents"
        source = {"citingPaper": {
            "paperId": "s1", "title": title, "year": 2024, "externalIds": {"DOI": "10.4000/study"},
            "authors": [{"authorId": str(i), "name": name}
                        for i, name in enumerate(("Kai Li", "Tess Sun", "Anne Doe"), 1)],
        }}
        requests = []

        def respond(request):
            requests.append((request.method, request.url.path))
            if request.url.path == "/works/https://doi.org/10.4000/study":
                return httpx.Response(200, json={
                    "id": "https://openalex.org/W200", "doi": "https://doi.org/10.4000/study",
                    "title": title, "publication_year": 2024,
                    "authorships": [{"author": {"id": f"https://openalex.org/A{i}", "display_name": name},
                                    "institutions": [{"display_name": "Test University"}] if i == 1 else []}
                                    for i, name in enumerate(("Kai Li", "Tess Sun", "Anne Doe"), 1)],
                    "locations": [{"is_oa": True, "version": "acceptedVersion",
                                   "pdf_url": "https://example.test/open.pdf"}],
                })
            if request.url.path == "/authors":
                self.assertEqual(request.url.params["filter"], "openalex_id:A1|A3")
                return httpx.Response(200, json={"results": [
                    {"id": "https://openalex.org/A1", "summary_stats": {"h_index": 53}},
                ]})
            if request.url.path == "/graph/v1/author/batch":
                self.assertEqual(request.method, "POST")
                self.assertEqual(json.loads(request.content), {"ids": ["1", "2", "3"]})
                return httpx.Response(200, json=[
                    {"authorId": "3", "hIndex": 47, "citationCount": 5500, "affiliations": ["Lab C"]},
                    {"authorId": "1", "hIndex": 31, "citationCount": 6000, "affiliations": ["Wrong Lab"]},
                    {"authorId": "2", "hIndex": 22, "citationCount": 900, "affiliations": ["Lab B"]},
                ])
            self.fail(f"Unexpected {request.method} {request.url}")

        row = _s2_record(source)
        with self.mock_http(respond):
            _enrich(PublicHTTP(self.cache, 3), [row])
        self.assertIn(("POST", "/graph/v1/author/batch"), requests)
        self.assertEqual([(a.openalex_author_id, a.h_index, a.cited_by_count, a.affiliation)
                          for a in row.authors], [
            ("A1", 53, 6000, "Test University"), ("A2", 22, 900, "Lab B"), ("A3", 47, 5500, "Lab C"),
        ])
        self.assertTrue(any(v.source == "openalex_preprint_pdf" for v in row.versions))
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        replay_row = _s2_record(source)
        with self.mock_http(lambda request: self.fail(f"Network called in replay: {request.url}")):
            _enrich(PublicHTTP(replay, 0), [replay_row])
        self.assertEqual(replay_row, row)

    def test_collects_both_openalex_target_versions_and_deduplicates(self):
        def paper(index):
            return {"id": f"https://openalex.org/W{index}", "title": f"Independent citing work {index}",
                    "publication_year": 2025,
                    "authorships": [{"author": {"display_name": "Kai Li", "id": "https://openalex.org/A10"}}]}

        def respond(request):
            path = request.url.path
            if path == "/works/https://doi.org/10.48550/arXiv.2305.13412":
                return httpx.Response(200, json={"id": "https://openalex.org/W101", "title": _TITLE})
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

    def _stage2_pool(self, title, **fields):
        candidate = CitingCandidate(
            citing_work_id="W1-C01", target_work_id="W1", target_work_year=2023,
            canonical_title=title, year=2024, merged_versions=[VersionRef(source="s2")],
            authors=[CitingAuthorRaw(name="Kai Li", author_position=1)], **fields,
        )
        return CandidatePoolResult(funnels=[{
            "target_work_id": "W1", "raw_citation_records": 1, "deduplicated_total": 1,
            "selected_for_fulltext": 1, "skipped_by_budget": 0,
        }], candidates=[candidate])

    def test_second_arxiv_query_recovers_revised_title_without_accepting_homonym(self):
        title = "Efficient Grounded Generation for Large Scientific Documents with Limited Data"
        pool = self._stage2_pool(title, doi="10.4000/restricted")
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
                        xml += f"<entry><id>https://arxiv.org/abs/{identifier}</id><title>{title} Robust</title>"
                        xml += f"<author><name>{author}</name></author></entry>"
                return httpx.Response(200, content=xml + "</feed>")
            if request.url.path == "/html/2412.12346v2":
                return httpx.Response(200, text=_HTML, headers={"Content-Type": "text/html"})
            self.fail(f"Unexpected document: {request.url}")

        with self.mock_http(respond):
            corpus, traces = run_part_a_m3(self.config, self.selection, pool, self.cache)
        self.assertEqual(queries, [f'ti:"{title}"', "au:li AND all:efficient AND all:grounded AND all:generation AND all:large"])
        self.assertEqual(corpus.documents[0].version_read.source_tier, "L3_preprint_fallback")
        self.assertEqual(traces[0].trigger_code, TriggerCode.T3_Preprint_Fallback)
        self.assertIn("HTTP 403", traces[0].observed_gap)

    def test_grobid_binds_target_and_falls_back_when_unavailable(self):
        pool = self._stage2_pool("Peer paper", doi="10.4000/paper")
        pool.candidates[0].merged_versions.append(
            VersionRef(source="openalex_location_pdf", url="https://example.test/paper.pdf")
        )
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), "A real paragraph from the MuPDF fallback.")
            pdf = document.tobytes()
        xml = f'''<TEI xmlns="http://www.tei-c.org/ns/1.0">
          <text><body><div><head>Methods</head>
            <p>Other work <ref type="bibr" target="#b2">(Wang et al., 2023)</ref>.</p>
            <p>We follow <ref type="bibr" target="#b7">[7]</ref> in the experiments.</p>
          </div></body><back><listBibl>
            <biblStruct xml:id="b2"><analytic><title>Another title</title></analytic></biblStruct>
            <biblStruct xml:id="b7"><analytic><title>{_TITLE}</title></analytic>
              <monogr><imprint><date when="2023"/></imprint></monogr></biblStruct>
          </listBibl></back></text></TEI>'''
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
                with patch.dict("os.environ", {"GROBID_URL": "http://localhost:8070"}), self.mock_http(respond):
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
