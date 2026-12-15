"""Offline cross-scholar and release checks. Never open a production cache."""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import pymupdf

from citeprobe.contracts import CandidatePoolResult, ReleaseCheckResult, load_scholar_config, read_json_model
from citeprobe.infra import CacheMissInReplayError, SQLiteCache
from citeprobe.part_a._http import Download
from citeprobe.part_a._text import (
    _author_year_pattern, _fallback_anchor, parse_arxiv_html, parse_grobid_tei, parse_pdf,
)
from citeprobe.part_a.citation_collector import _RESOURCES, _resource_pattern_for_work
from citeprobe.part_a.fulltext_slicer import run_part_a_m3
from citeprobe.part_a.release_checker import run_release_check
from citeprobe.part_a.scholar_profiler import (
    Publication, _anchors, _metadata, _pinned_publication, _resolve_first_author_surname, run_part_a_m1,
)

ROOT = Path(__file__).resolve().parents[2]
CHEN = load_scholar_config(ROOT / "configs/chen_lu_smoke.yaml")
WANG = load_scholar_config(ROOT / "configs/wang_rui_mvp.yaml")
SEED = json.loads((ROOT / "data/final_raw_audit_sample_40.json").read_text(encoding="utf-8"))


class ScholarTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = SQLiteCache(Path(tmp.name) / "test.sqlite3")
        self.urls = []

    def profile(self, config=CHEN, outside=False, conflicting=False):
        work = config.pinned_works[0]
        name = config.scholar_name_en
        orcid = "https://orcid.org/" + config.disambiguation_ids.orcid
        author = {"id": "A5100605099", "display_name": name}
        if conflicting:
            author["orcid"] = "https://orcid.org/0000-0002-1825-0097"
        authors = ["Ruisheng Cao", "Lu Chen 0002", "Zhi Chen", "Yanbin Zhao", "Su Zhu", "Kai Yu"]
        if config == WANG:
            authors = ["Yiming Wang", "Rui Wang 0015"]
        byline = "".join(f"<author>{person}</author>" for person in authors)

        def respond(request):
            url = request.url
            self.urls.append(url)
            if url.host == "dblp.org":
                xml = (f"<dblpperson><r><article>{byline}<title>{work.title}</title><year>{work.year}</year>"
                       f"<ee>https://doi.org/{work.doi}</ee></article></r></dblpperson>")
                return httpx.Response(200, text=xml)
            if url.path.endswith("/authors") and url.params.get("filter"):
                return httpx.Response(200, json={"results": [
                    {"id": "A5100605093", "orcid": config.disambiguation_ids.orcid if conflicting else orcid + "/"},
                    {"id": "A45", "orcid": "https://orcid.org/other"},
                ]})
            if url.path.endswith("/authors"):
                rows = [{"id": "A42", "display_name": name}]
                if not outside:
                    rows.append(author)
                return httpx.Response(200, json={"meta": {"count": 3126}, "results": rows})
            if url.path.endswith("/authors/A5100605099"):
                return httpx.Response(200, json=author)
            if "/works/" in url.path:
                return httpx.Response(200, json={"id": "W13", "title": work.title, "doi": work.doi,
                                                 "authorships": [{"author": author}]})
            if url.path.endswith("/works"):
                return httpx.Response(200, json={"results": []})
            return httpx.Response(200, json={"title": work.title, "authors": [{"name": "Wrong Name"}]})

        client = httpx.Client
        transport = httpx.MockTransport(respond)
        with patch("citeprobe.part_a._http.httpx.Client", side_effect=lambda **kw: client(transport=transport)), \
                patch("citeprobe.part_a._http._public_destination", side_effect=lambda url: url), \
                patch("citeprobe.part_a._http.RateLimiter.wait"):
            return run_part_a_m1(config, self.cache, Mock())

    def test_first_author_and_split_profiles(self):
        selection, traces = self.profile()
        self.assertEqual(selection.representative_works[0].first_author_surname, "cao")
        self.assertCountEqual(selection.resolved_author_ids["openalex"], ["A5100605099", "A5100605093"])
        self.assertIn("A42", selection.excluded_homonyms[0])
        self.assertIn("3126", traces[0].action_result)
        self.assertEqual([u.params["filter"] for u in self.urls if u.path.endswith("/authors") and
                          "filter" in u.params], ["orcid:0000-0001-8687-4806"])

    def test_publication_owner_outside_search_page(self):
        selection, _ = self.profile(outside=True)
        self.assertIn("A5100605099", selection.resolved_author_ids["openalex"])
        self.assertEqual(sum(u.path.endswith("/authors/A5100605099") for u in self.urls), 1)

    def test_conflicting_orcid_overrides_same_name_and_work(self):
        selection, traces = self.profile(conflicting=True)
        self.assertIn("保留论文记录，排除个人档案", traces[0].action_result)
        self.assertIn("A5100605099", traces[0].action_result)
        self.assertEqual(selection.resolved_author_ids["openalex"], ["A5100605093"])
        self.assertTrue(any("A5100605099" in row and "标识" in row for row in selection.excluded_homonyms))

    def test_title_match_cannot_override_conflicting_doi(self):
        hint = CHEN.pinned_works[0]
        wrong = Publication(hint.title, hint.year, "ACL", authors=("Wrong Name",), doi="10.1234/other")
        pinned = _pinned_publication(hint, [wrong], False)
        self.assertFalse(pinned.authors)
        http = Mock()
        http.json.side_effect = lambda _, url, params: (
            {"data": [{"title": hint.title, "externalIds": {"DOI": wrong.doi}}]} if url.endswith("/match") else {}
        )
        self.assertEqual(_metadata(http, pinned), ({}, {}))

    def test_wang_no_supplement_or_sampling_drift(self):
        selection, _ = self.profile(WANG)
        work = selection.representative_works[0]
        self.assertEqual(work.first_author_surname, "wang")
        self.assertFalse(any("orcid:" in str(u.params.get("filter")) or "/authors/" in u.path for u in self.urls))
        self.assertIs(_resource_pattern_for_work(work, WANG.scholar_name_en), _RESOURCES)
        self.assertEqual(work.core_method_anchors, ["SumCoT", "four-element extraction (entity, date, event, result)",
                                                    "element-aware chain-of-thought prompting"])
        self.assertEqual(work.resource_anchors, ["expert-aligned element-aware test sets",
                                                 "CNN/DailyMail expert annotations", "XSum expert annotations"])

    def test_surname_precedence(self):
        pub = Publication("Title", 2021, "ACL")
        oa = {"authorships": [{"author": {"display_name": "Lu Chen"}},
                              {"author_position": "first", "raw_author_name": "R.-S. Cao 0002"}]}
        self.assertEqual(_resolve_first_author_surname(pub, {}, oa, "Lu Chen"), "cao")
        s2 = {"authors": [{"name": "Rui Wang 0015"}]}
        self.assertEqual(_resolve_first_author_surname(pub, s2, oa, "Lu Chen"), "wang")
        self.assertEqual(_resolve_first_author_surname(pub, {}, {}, "Lu Chen 0002"), "chen")

    def test_arxiv_alias_of_conference_paper_is_valid(self):
        hint = CHEN.pinned_works[0]
        paper = _pinned_publication(hint, [], False)
        preprint = {"externalIds": {"DOI": "10.48550/arXiv." + hint.arxiv_id, "ArXiv": hint.arxiv_id}}
        http = Mock()
        http.json.side_effect = [preprint, {"doi": hint.doi}]
        self.assertEqual(_metadata(http, paper)[0], preprint)
        self.assertEqual(http.json.call_count, 2)

    def test_compound_surname_and_two_author_byline(self):
        pub = Publication("Title", 2021, "ACL", authors=("R.-S. Cao-Yu 0002",))
        self.assertEqual(_resolve_first_author_surname(pub, {}, {}, "Lu Chen"), "cao-yu")
        work = self.profile()[0].representative_works[0]
        pattern = _author_year_pattern(work, "Ruisheng Cao and Lu Chen. 2021. LGESQL.", "cao")
        self.assertRegex("Cao et al., 2021", pattern)
        self.assertNotRegex("Chen et al., 2021", pattern)
        self.assertIsNone(_author_year_pattern(work, "and Lu Chen. 2021. LGESQL.", "cao"))

    def test_model_evaluated_on_benchmark_is_not_a_dataset(self):
        pub = Publication("SQLNet: A Model Evaluated on the Spider Benchmark", 2021, "ACL")
        methods, resources = _anchors(Mock(), pub, "", False)
        self.assertIn("SQLNet", methods)
        self.assertIn("Spider", resources)
        self.assertNotIn("SQLNet", resources)

    def test_anchors_without_abstract_and_with_conflicting_llm(self):
        pub = Publication(CHEN.pinned_works[0].title, 2021, "ACL")
        methods, resources = _anchors(Mock(), pub, "", False)
        self.assertEqual(methods[:2], ["LGESQL", "Line Graph Enhanced Text-to-SQL Model"])
        self.assertIn("LGESQL codebase", resources)
        _, resources = _anchors(Mock(), pub, "Evaluated on Spider and WikiSQL.", False)
        self.assertIn("Spider", resources)
        self.assertIn("WikiSQL", resources)
        llm = Mock()
        llm.chat_json.return_value = {"core_method_anchors": ["WebSRC"]}
        dataset = Publication("WebSRC: A Dataset for Web-Based Structural Reading Comprehension", 2021, "")
        methods, resources = _anchors(llm, dataset, "Dataset", True)
        self.assertIn("WebSRC", resources)
        self.assertIn("Web-Based Structural Reading Comprehension", methods)
        self.assertFalse(set(methods) & set(resources))

    def test_unlinked_citations_and_resource_fallback(self):
        selection, _ = self.profile()
        work = selection.representative_works[0]
        text = "Following Cao et al. (2021), we model line-graph relations in the encoder."
        html = f"<article><section><h2>Methods</h2><p>{text}</p></section></article>".encode()
        tei = f"<TEI xmlns='http://www.tei-c.org/ns/1.0'><text><body><div><p>{text}</p></div></body></text></TEI>".encode()
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50, 105), text)
            pdf = doc.tobytes()
        for parser, payload in [(parse_arxiv_html, html), (parse_grobid_tei, tei), (parse_pdf, pdf)]:
            with self.subTest(parser=parser.__name__):
                self.assertEqual(parser(payload, work, "W1-C01")[1][0].anchor_text, "Cao et al. (2021)")
                self.assertFalse(parser(payload, work, "W1-C01", "chen")[1])
        for family in ("Cao", "Cao-Yu"):
            pattern = _author_year_pattern(work, f"R.-S. {family}, L. Chen. 2021. LGESQL.", "chen")
            self.assertRegex(f"{family} et al., 2021", pattern)
        edited = work.model_copy(update={"resource_anchors": ["WebSRC", "dataset"]})
        self.assertEqual(_fallback_anchor("Only the WebSRC dataset", edited), "WebSRC")
        self.assertFalse(_fallback_anchor("Only the dataset", edited))
        pattern = _resource_pattern_for_work(edited, "Lu Chen")
        self.assertRegex("We used WebSRC", pattern)
        self.assertRegex("We used CoSQL", pattern)
        pool = CandidatePoolResult(funnels=[dict(
            target_work_id="W1", raw_citation_records=1, deduplicated_total=1,
            selected_for_fulltext=1, skipped_by_budget=0,
        )], candidates=[SEED["samples"][0]["citing_candidate"]])
        with patch("citeprobe.part_a.fulltext_slicer.http_for") as factory, \
                patch("citeprobe.part_a.fulltext_slicer._grobid_endpoint", return_value=""):
            factory.return_value.get.side_effect = lambda _, url: Download(url, 200, "text/html", html)
            corpus, _ = run_part_a_m3(CHEN, selection, pool, self.cache)
            self.assertEqual(corpus.documents[0].initial_slices[0].anchor_text, "Cao et al. (2021)")

    def test_unrelated_links_do_not_hide_unlinked_citations(self):
        work = self.profile()[0].representative_works[0]
        for parser, wrapper, linked in [
            (parse_arxiv_html, "<article><section><p>{}</p></section></article>", "<a href='#bib.b2'>{}</a>"),
            (parse_grobid_tei, "<TEI xmlns='http://www.tei-c.org/ns/1.0'><text><body><p>{}</p></body></text></TEI>",
             "<ref type='bibr' target='#b2'>{}</ref>"),
        ]:
            with self.subTest(parser=parser.__name__):
                cite = "Cao et al. (2021)"
                html = wrapper.format(f"We compare {cite} with {linked.format('[2]')}.")
                self.assertEqual([s.anchor_text for s in parser(html.encode(), work, "W1-C01")[1]], [cite])
                hidden = wrapper.format(f"We compare against {linked.format(cite)}.")
                self.assertFalse(parser(hidden.encode(), work, "W1-C01")[1])

    def test_only_recorded_anchor_fallback_can_be_replayed(self):
        pub = Publication(CHEN.pinned_works[0].title, 2021, "ACL")
        model = Mock(cache=self.cache, base_url="https://example.org", fast_model="original-model")
        model.chat_json.side_effect = RuntimeError("service unavailable")
        expected = _anchors(model, pub, "Spider", True)
        model.cache = SQLiteCache(self.cache.db_path, replay_only=True)
        model.chat_json.side_effect = CacheMissInReplayError("llm_chat")
        self.assertEqual(_anchors(model, pub, "Spider", True), expected)
        with self.assertRaises(CacheMissInReplayError):
            _anchors(model, pub, "Unrelated abstract", True)
        model.fast_model = "different-model"
        with self.assertRaises(CacheMissInReplayError):
            _anchors(model, pub, "Spider", True)
        model.fast_model = "original-model"
        model.cache = self.cache
        model.chat_json.side_effect = None
        model.chat_json.return_value = {"core_method_anchors": ["Example"]}
        self.assertIn("Example", _anchors(model, pub, "Spider", True)[0])
        model.cache = SQLiteCache(self.cache.db_path, replay_only=True)
        model.chat_json.side_effect = CacheMissInReplayError("llm_chat")
        with self.assertRaises(CacheMissInReplayError):
            _anchors(model, pub, "Spider", True)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / "runs/sample"
        self.out = self.root / "reports"
        self.cache = SQLiteCache(self.root / "cache.db")
        self.cache.set("test", "ok", 1)
        for file in [".gitignore", "pyproject.toml", ".env.example", "configs/chen_lu_smoke.yaml",
                     "configs/wang_rui_mvp.yaml", "configs/wang_rui_full.yaml", "data/fellows_snapshot_seed.json"]:
            target = self.root / file
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / file, target)
        (self.run_dir / "part_a").mkdir(parents=True)
        sample = SEED["samples"][0]
        record = sample["evidence_record"]
        self.config = load_scholar_config(ROOT / "configs/wang_rui_full.yaml").model_copy(
            update={"max_representative_works": 1, "ecosystem_targets": []})
        names = dict(scholar_name_zh=self.config.scholar_name_zh, scholar_name_en=self.config.scholar_name_en)
        self.write("part_a/representative_works.json", dict(
            **names, selection_policy_summary="单篇离线测试", representative_works=SEED["works"][:1]))
        funnel = dict(target_work_id="W1", raw_citation_records=2, deduplicated_total=1,
                      selected_for_fulltext=1, skipped_by_budget=0)
        self.write("part_a/citing_candidates.json", dict(funnels=[funnel], candidates=[sample["citing_candidate"]]))
        self.write("part_a/parsed_citations.json", dict(documents=[dict(
            citing_work_id=record["citing_work_id"], target_work_id="W1", has_fulltext=True,
            version_read=record["version_read"], paragraphs=sample["context_paragraphs"])]))
        self.write("evidence_table.json", [record])
        self.write("coverage_stats.json", dict(**names, per_work=[dict(
            **funnel, positive_impact_count=0, method_adoption_count=0, method_extension_count=0,
            positive_eval_only_count=0, resource_reuse_only_count=0, background_filtered_count=1,
            negative_filtered_count=0, unknown_no_fulltext_count=0)]))
        self.write("audit_report.json", {"passed": True})
        for file in ("decision_trace.jsonl", "part_a/part_a_traces.jsonl"):
            self.write(file, sample["linked_traces"][0])
        for file in ("survey_report.md", "survey_report.html", "evidence_table.csv"):
            (self.run_dir / file).write_text("离线样例", encoding="utf-8")

    def write(self, name, obj):
        (self.run_dir / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def check(self, *expected, **kwargs):
        paths = run_release_check(self.root, self.config, self.run_dir, self.out, self.cache, **kwargs)
        report = read_json_model(paths["release_check_report"], ReleaseCheckResult)
        self.assertEqual(report.passed, not expected, report.blocking_failures)
        self.assertEqual(set(expected), {c.check_id for c in report.checks if not c.passed})
        self.assertEqual(len(report.blocking_failures), len(expected))
        summary = paths["release_check_summary"].read_text(encoding="utf-8")
        self.assertNotRegex(summary, r"[\u4e00-\u9fff][（(][^）)]*[A-Za-z]")
        return report

    def test_success_and_read_only(self):
        def digest():
            return {p: hashlib.sha256(p.read_bytes()).digest() for p in self.root.rglob("*")
                    if p.is_file() and not p.is_relative_to(self.out)}
        before = digest()
        report = self.check()
        self.assertEqual(len(report.checks), 11)
        self.assertIn("跳过", report.checks[-1].detail)
        self.assertEqual(before, digest())
        with self.assertRaises(ValueError):
            run_release_check(self.root, self.config, self.run_dir, self.run_dir / "out", self.cache)

    def test_secrets_and_paths_are_never_echoed(self):
        secret = "x" * 28
        private = "C:" + "/Users/" + "TestStudent/private"
        (self.run_dir / "leak.md").write_text("sk-" + secret + "\nghp_" + secret + private, encoding="utf-8")
        (self.root / "src/__pycache__").mkdir(parents=True)
        (self.run_dir / ".env").touch()
        self.check("SEC-01", "SEC-02", "SEC-03", "SEC-04")
        for path in self.out.iterdir():
            content = path.read_text(encoding="utf-8")
            self.assertNotIn(secret, content)
            self.assertNotIn("TestStudent", content)

    def test_public_urls_and_local_paths_in_json(self):
        self.write("public.json", {"url": "https://example.org/users/author/论文/1",
                                   "title": "task-classification-benchmark"})
        self.check()
        private = "E:" + "/文档/文件"
        (self.run_dir / "private.json").write_text(json.dumps({"source": private}), encoding="utf-8")
        self.check("SEC-03")

    def test_wrong_publication_and_mismatched_evidence(self):
        for name, field in [("part_a/representative_works.json", "representative_works"),
                            ("evidence_table.json", None)]:
            with self.subTest(name=name):
                path = self.run_dir / name
                original = path.read_bytes()
                data = json.loads(original)
                (data[field] if field else data)[0]["doi"] = "10.1234/other"
                self.write(name, data)
                self.check("CON-01")
                path.write_bytes(original)

    def test_duplicate_paragraph_number(self):
        path = "part_a/parsed_citations.json"
        data = json.loads((self.run_dir / path).read_bytes())
        paragraphs = data["documents"][0]["paragraphs"]
        paragraphs.append({**paragraphs[0], "text": "conflicting paragraph"})
        self.write(path, data)
        self.check("CON-02")

    def test_external_dashboard_assets_and_duplicate_trace(self):
        path = self.run_dir / "survey_report.html"
        path.write_text('<a href="https://example.org/source">来源</a><img src="data:image/png;base64,AA==">',
                        encoding="utf-8")
        self.check()
        path.write_text('<img src="//example.org/image.png">', encoding="utf-8")
        trace = self.run_dir / "decision_trace.jsonl"
        trace.write_bytes(trace.read_bytes() + b"\n" + trace.read_bytes())
        self.check("DEL-01", "DEL-02")

    def test_invalid_quote_and_counter(self):
        record = json.loads((self.run_dir / "evidence_table.json").read_bytes())[0]
        record["mentions"][0]["verbatim_quote"] = "invented sentence that never occurred"
        self.write("evidence_table.json", [record])
        self.check("CON-02")
        stats = json.loads((self.run_dir / "coverage_stats.json").read_bytes())
        stats["per_work"][0]["raw_citation_records"] += 1
        self.write("coverage_stats.json", stats)
        self.check("CON-01", "CON-02")

    def test_ecosystem_must_belong_to_target_scholar(self):
        self.write("part_a/ecosystem_impact.json", dict(scholar_name_zh=CHEN.scholar_name_zh,
                                                       scholar_name_en=CHEN.scholar_name_en))
        self.check("CON-03")

    def test_invalid_audit_and_missing_deliverables(self):
        self.write("part_a/ablation_metrics.json", {})
        (self.run_dir / "decision_trace.jsonl").unlink()
        (self.run_dir / "survey_report.html").write_text(
            "<link href='https://example.org/site.css' rel='stylesheet'>", encoding="utf-8")
        self.check("CON-03", "DEL-01", "DEL-02")

    def test_cold_cache_reports_namespace_without_http(self):
        self.cache = SQLiteCache(self.root / "empty.sqlite3")
        with patch("httpx.Client.send") as send:
            report = self.check("REP-01", "REP-02", verify_replay=True)
            send.assert_not_called()
        self.assertIn("part_a_http_dblp", report.checks[-1].detail)

    def test_replay_compares_work_identity_and_paragraphs(self):
        original = {k: self.run_dir / "part_a" / (k + ".json")
                    for k in ("representative_works", "citing_candidates", "parsed_citations")}
        for key in ("representative_works", "parsed_citations"):
            with self.subTest(key=key):
                data = json.loads(original[key].read_bytes())
                if key == "representative_works":
                    data[key][0]["title"] = "Another paper"
                else:
                    data["documents"][0]["paragraphs"][0]["text"] = "Different text"
                self.write("changed.json", data)
                changed = {**original, key: self.run_dir / "changed.json"}
                with patch("citeprobe.part_a.release_checker.run_part_a", return_value=changed):
                    self.check("REP-02", verify_replay=True)

    def test_replay_uses_disposable_copy_and_checks_smoke(self):
        def replay(config, out_dir, cache, llm):
            self.assertIs(cache, llm.cache)
            self.assertTrue(cache.replay_only)
            self.assertNotEqual(cache.db_path, self.cache.db_path)
            return {k: self.run_dir / "part_a" / (k + ".json")
                    for k in ("representative_works", "citing_candidates", "parsed_citations")}
        smoke = self.root / "runs/smoke"
        shutil.copytree(self.run_dir, smoke)
        with patch("citeprobe.part_a.release_checker.run_part_a", side_effect=replay) as runner:
            self.check(verify_replay=True, smoke_config=self.config, smoke_run_dir=smoke)
            self.assertEqual(runner.call_count, 2)
            for call in runner.call_args_list:
                self.assertFalse(call.kwargs["cache"].db_path.exists())
