"""Offline cross-scholar and release checks. Never open a production cache."""

import hashlib
import json
import shutil
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import pymupdf

from citeprobe.contracts import CandidatePoolResult, ReleaseCheckResult, load_scholar_config, read_json_model
from citeprobe.discovery.scholar_profiler import (
    Publication,
    _anchors,
    _metadata,
    _pinned_publication,
    _resolve_first_author_surname,
    run_part_a_m1,
)
from citeprobe.evaluation.release_checker import _dashboard_structure, _Failure, main, run_release_check
from citeprobe.infra import CacheMissInReplayError, SQLiteCache
from citeprobe.infra._http import Download
from citeprobe.retrieval._text import (
    _author_year_pattern,
    _fallback_anchor,
    parse_arxiv_html,
    parse_grobid_tei,
    parse_pdf,
)
from citeprobe.retrieval.citation_collector import _RESOURCES, _resource_pattern_for_work
from citeprobe.retrieval.fulltext_slicer import run_part_a_m3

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
                xml = (
                    f"<dblpperson><r><article>{byline}<title>{work.title}</title><year>{work.year}</year>"
                    f"<ee>https://doi.org/{work.doi}</ee></article></r></dblpperson>"
                )
                return httpx.Response(200, text=xml)
            if url.path.endswith("/authors") and url.params.get("filter"):
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": "A5100605093",
                                "orcid": config.disambiguation_ids.orcid if conflicting else orcid + "/",
                            },
                            {"id": "A45", "orcid": "https://orcid.org/other"},
                        ]
                    },
                )
            if url.path.endswith("/authors"):
                rows = [{"id": "A42", "display_name": name}]
                if not outside:
                    rows.append(author)
                return httpx.Response(200, json={"meta": {"count": 3126}, "results": rows})
            if url.path.endswith("/authors/A5100605099"):
                return httpx.Response(200, json=author)
            if "/works/" in url.path:
                return httpx.Response(
                    200,
                    json={
                        "id": "W13",
                        "title": work.title,
                        "doi": work.doi,
                        "authorships": [{"author": author}],
                    },
                )
            if url.path.endswith("/works"):
                return httpx.Response(200, json={"results": []})
            return httpx.Response(200, json={"title": work.title, "authors": [{"name": "Wrong Name"}]})

        client = httpx.Client
        transport = httpx.MockTransport(respond)
        with (
            patch("citeprobe.infra._http.httpx.Client", side_effect=lambda **kw: client(transport=transport)),
            patch("citeprobe.infra._http._public_destination", side_effect=lambda url: url),
            patch("citeprobe.infra._http.RateLimiter.wait"),
        ):
            return run_part_a_m1(config, self.cache, Mock())

    def test_first_author_and_split_profiles(self):
        selection, traces = self.profile()
        self.assertEqual(selection.representative_works[0].first_author_surname, "cao")
        self.assertCountEqual(selection.resolved_author_ids["openalex"], ["A5100605099", "A5100605093"])
        self.assertIn("A42", selection.excluded_homonyms[0])
        self.assertIn("3126", traces[0].action_result)
        self.assertEqual(
            [u.params["filter"] for u in self.urls if u.path.endswith("/authors") and "filter" in u.params],
            ["orcid:0000-0001-8687-4806"],
        )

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
            {"data": [{"title": hint.title, "externalIds": {"DOI": wrong.doi}}]}
            if url.endswith("/match")
            else {}
        )
        self.assertEqual(_metadata(http, pinned), ({}, {}))

    def test_wang_no_supplement_or_sampling_drift(self):
        selection, _ = self.profile(WANG)
        work = selection.representative_works[0]
        self.assertEqual(work.first_author_surname, "wang")
        self.assertFalse(
            any("orcid:" in str(u.params.get("filter")) or "/authors/" in u.path for u in self.urls)
        )
        self.assertIs(
            _resource_pattern_for_work(work, WANG.scholar_name_en, legacy_frozen=WANG.legacy_frozen_replay),
            _RESOURCES,
        )
        self.assertIsNot(
            _resource_pattern_for_work(work, WANG.scholar_name_en, legacy_frozen=False),
            _RESOURCES,
        )
        self.assertEqual(
            work.core_method_anchors,
            [
                "SumCoT",
                "four-element extraction (entity, date, event, result)",
                "element-aware chain-of-thought prompting",
            ],
        )
        self.assertEqual(
            work.resource_anchors,
            [
                "expert-aligned element-aware test sets",
                "CNN/DailyMail expert annotations",
                "XSum expert annotations",
            ],
        )

    def test_surname_precedence(self):
        pub = Publication("Title", 2021, "ACL")
        oa = {
            "authorships": [
                {"author": {"display_name": "Lu Chen"}},
                {"author_position": "first", "raw_author_name": "R.-S. Cao 0002"},
            ]
        }
        self.assertEqual(_resolve_first_author_surname(pub, {}, oa, "Lu Chen"), "cao")
        s2 = {"authors": [{"name": "Rui Wang 0015"}]}
        self.assertEqual(_resolve_first_author_surname(pub, s2, oa, "Lu Chen"), "wang")
        self.assertEqual(_resolve_first_author_surname(pub, {}, {}, "Lu Chen 0002"), "")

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

    def test_target_bibliography_overrides_only_weak_scholar_hint(self):
        work = self.profile()[0].representative_works[0]
        entry = f"Ruisheng Cao, Lu Chen, and Kai Yu. 2021. {work.title}"
        unknown = work.model_copy(update={"first_author_surname": ""})
        html = (
            f"<article><section><p>Following Cao et al. (2021), we use graphs.</p></section>"
            f"<div class='ltx_bibliography'><li id='b1'>{entry}</li></div></article>"
        )
        hits = parse_arxiv_html(html.encode(), unknown, "W1-C01", "chen")[1]
        self.assertEqual([s.anchor_text for s in hits], ["Cao et al. (2021)"])
        self.assertRegex("Cao et al. (2021)", _author_year_pattern(work, "R. Chen, et al. 2021.", "chen"))
        self.assertNotRegex("Chen et al. (2021)", _author_year_pattern(unknown, entry, "chen"))

    def test_model_evaluated_on_benchmark_is_not_a_dataset(self):
        pub = Publication("SQLNet: A Model Evaluated on the Spider Benchmark", 2021, "ACL")
        methods, resources = _anchors(Mock(), pub, "", False)
        self.assertIn("SQLNet", methods)
        self.assertEqual(resources, [])

    def test_anchors_without_abstract_and_with_conflicting_llm(self):
        pub = Publication(CHEN.pinned_works[0].title, 2021, "ACL")
        methods, resources = _anchors(Mock(), pub, "", False)
        self.assertEqual(methods[:2], ["LGESQL", "Line Graph Enhanced Text-to-SQL Model"])
        self.assertEqual(resources, [])
        llm = Mock()
        llm.chat_json.return_value = {"resource_anchors": ["Spider", "WikiSQL", "LGESQL codebase"]}
        _, resources = _anchors(llm, pub, "Evaluated on Spider and WikiSQL.", True)
        self.assertEqual(resources, [])
        _, resources = _anchors(llm, pub, "We release our code. We release ExampleSQL, a new dataset.", True)
        self.assertEqual(resources, ["LGESQL codebase", "ExampleSQL"])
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
                unknown = work.model_copy(update={"first_author_surname": ""})
                self.assertFalse(parser(payload, unknown, "W1-C01", "chen")[1])
        for family in ("Cao", "Cao-Yu"):
            pattern = _author_year_pattern(unknown, f"R.-S. {family}, L. Chen. 2021. LGESQL.", "chen")
            self.assertRegex(f"{family} et al., 2021", pattern)
        edited = work.model_copy(update={"resource_anchors": ["WebSRC", "dataset"]})
        self.assertEqual(_fallback_anchor("Only the WebSRC dataset", edited), "WebSRC")
        self.assertFalse(_fallback_anchor("Only the dataset", edited))
        pattern = _resource_pattern_for_work(edited, "Lu Chen")
        self.assertRegex("We used WebSRC", pattern)
        self.assertRegex("We used CoSQL", pattern)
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
            candidates=[SEED["samples"][0]["citing_candidate"]],
        )
        with (
            patch("citeprobe.retrieval.fulltext_slicer.http_for") as factory,
            patch("citeprobe.retrieval.fulltext_slicer._grobid_endpoint", return_value=""),
        ):
            factory.return_value.get.side_effect = lambda _, url: Download(url, 200, "text/html", html)
            corpus, _ = run_part_a_m3(CHEN, selection, pool, self.cache)
            self.assertEqual(corpus.documents[0].initial_slices[0].anchor_text, "Cao et al. (2021)")

    def test_unrelated_links_do_not_hide_unlinked_citations(self):
        work = self.profile()[0].representative_works[0]
        for parser, wrapper, linked in [
            (parse_arxiv_html, "<article><section><p>{}</p></section></article>", "<a href='#bib.b2'>{}</a>"),
            (
                parse_grobid_tei,
                "<TEI xmlns='http://www.tei-c.org/ns/1.0'><text><body><p>{}</p></body></text></TEI>",
                "<ref type='bibr' target='#b2'>{}</ref>",
            ),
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
        for file in [
            ".gitignore",
            "pyproject.toml",
            ".env.example",
            "configs/chen_lu_smoke.yaml",
            "configs/wang_rui_mvp.yaml",
            "configs/wang_rui_full.yaml",
            "data/fellows_snapshot_seed.json",
        ]:
            target = self.root / file
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / file, target)
        (self.run_dir / "part_a").mkdir(parents=True)
        sample = SEED["samples"][0]
        record = sample["evidence_record"]
        self.config = load_scholar_config(ROOT / "configs/wang_rui_full.yaml").model_copy(
            update={"max_representative_works": 1, "ecosystem_targets": []}
        )
        names = {
            "scholar_name_zh": self.config.scholar_name_zh,
            "scholar_name_en": self.config.scholar_name_en,
        }
        self.write(
            "part_a/representative_works.json",
            dict(**names, selection_policy_summary="单篇离线测试", representative_works=SEED["works"][:1]),
        )
        funnel = {
            "target_work_id": "W1",
            "raw_citation_records": 2,
            "deduplicated_total": 1,
            "selected_for_fulltext": 1,
            "skipped_by_budget": 0,
        }
        self.write(
            "part_a/citing_candidates.json", {"funnels": [funnel], "candidates": [sample["citing_candidate"]]}
        )
        self.write(
            "part_a/parsed_citations.json",
            {
                "documents": [
                    {
                        "citing_work_id": record["citing_work_id"],
                        "target_work_id": "W1",
                        "has_fulltext": True,
                        "version_read": record["version_read"],
                        "paragraphs": sample["context_paragraphs"],
                    }
                ]
            },
        )
        self.write("evidence_table.json", [record])
        self.write(
            "coverage_stats.json",
            dict(
                **names,
                per_work=[
                    dict(
                        **funnel,
                        positive_impact_count=0,
                        method_adoption_count=0,
                        method_extension_count=0,
                        positive_eval_only_count=0,
                        resource_reuse_only_count=0,
                        background_filtered_count=1,
                        negative_filtered_count=0,
                        unknown_no_fulltext_count=0,
                    )
                ],
            ),
        )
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
            return {
                p: hashlib.sha256(p.read_bytes()).digest()
                for p in self.root.rglob("*")
                if p.is_file() and not p.is_relative_to(self.out)
            }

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

    def test_published_inputs_and_instructions_are_scanned_and_protected(self):
        for folder in ("docs", ".github", "experiments"):
            with self.subTest(folder=folder):
                target = self.root / folder
                target.mkdir()
                guide = target / "guide.md"
                guide.write_text("C:" + "/Users/" + "Example/private", encoding="utf-8")
                self.check("SEC-03")
                guide.write_text("https://example.org/users/scholar", encoding="utf-8")
                self.check()
                with self.assertRaises(ValueError):
                    run_release_check(self.root, self.config, self.run_dir, target / "output", self.cache)
                self.assertFalse((target / "output").exists())

    def test_public_urls_and_local_paths_in_json(self):
        self.write(
            "public.json",
            {"url": "https://example.org/users/author/论文/1", "title": "task-classification-benchmark"},
        )
        self.check()
        private = "E:" + "/文档/文件"
        (self.run_dir / "private.json").write_text(json.dumps({"source": private}), encoding="utf-8")
        self.check("SEC-03")

    def test_wrong_publication_and_mismatched_evidence(self):
        for name, field in [
            ("part_a/representative_works.json", "representative_works"),
            ("evidence_table.json", None),
        ]:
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
        path.write_text(
            '<a href="https://example.org/source">来源</a><img src="data:image/png;base64,AA==">',
            encoding="utf-8",
        )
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
        self.write(
            "part_a/ecosystem_impact.json",
            {"scholar_name_zh": CHEN.scholar_name_zh, "scholar_name_en": CHEN.scholar_name_en},
        )
        self.check("CON-03")

    def test_invalid_audit_and_missing_deliverables(self):
        self.write("part_a/ablation_metrics.json", {})
        (self.run_dir / "decision_trace.jsonl").unlink()
        (self.run_dir / "survey_report.html").write_text(
            "<link href='https://example.org/site.css' rel='stylesheet'>", encoding="utf-8"
        )
        self.check("CON-03", "DEL-01", "DEL-02")

    def replay_frozen_evidence(self, config, part_a, output, seed, cache, llm):
        self.assertIs(cache, llm.cache)
        self.assertTrue(cache.replay_only)
        shutil.copyfile(self.run_dir / "evidence_table.json", output / "evidence_table.json")

    def test_warm_and_cold_replay_never_loads_dotenv(self):
        self.enterContext(
            patch("citeprobe.verification.pipeline.run_part_b", side_effect=self.replay_frozen_evidence)
        )
        smoke = self.root / "runs/smoke"
        shutil.copytree(self.run_dir, smoke)
        self.cache.set("part_a_http_dblp", "test", True)
        cold = SQLiteCache(self.root / "cold.db")
        original = self.cache
        hot = original.db_path
        options = {"smoke_config": self.config, "smoke_run_dir": smoke, "verify_replay": True}

        def digest():
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (hot, cold.db_path)}

        def replay(config, out_dir, cache, llm, selection_from=None):
            self.assertIs(cache, llm.cache)
            self.assertTrue(cache.replay_only)
            self.assertNotIn(cache.db_path, (hot, cold.db_path))
            self.assertTrue(cache.get("part_a_http_dblp", "test"))
            return {
                k: self.run_dir / "part_a" / (k + ".json")
                for k in ("representative_works", "citing_candidates", "parsed_citations")
            }

        before = digest()
        with (
            chdir(self.root),
            patch("citeprobe.infra.llm.load_dotenv_if_exists", side_effect=AssertionError("dotenv")),
            patch("httpx.Client.send") as send,
        ):
            for present in (False, True):
                with self.subTest(present=present):
                    if present:
                        # Synthetic empty fixture, outside the checkout and the delivery package.
                        (self.root / ".env").touch()
                    with patch(
                        "citeprobe.evaluation.release_checker.run_part_a", side_effect=replay
                    ) as runner:
                        self.check(**options)
                        self.assertEqual(runner.call_count, 2)
                        result = self.check("REP-02-SMOKE", smoke_cache_db=cold.db_path, **options)
                        self.assertIn("part_a_http_dblp", result.checks[-1].detail)
                    self.cache = cold
                    try:
                        failed = self.check("REP-01", "REP-02", "REP-02-SMOKE", **options)
                        for check in failed.checks:
                            if check.check_id.startswith("REP-02"):
                                self.assertIn("part_a_http_dblp", check.detail)
                    finally:
                        self.cache = original
                    self.assertEqual(before, digest())
            send.assert_not_called()

    def test_unopened_missing_database_is_not_created(self):
        missing = self.root / "absent" / "missing.db"
        self.cache = missing
        self.check("REP-01", "REP-02", verify_replay=True)
        self.assertFalse(missing.parent.exists())

    def test_legacy_baseline_does_not_certify_final_delivery(self):
        header = (
            "evidence_id,target_work_id,citing_work_id,citing_title,citing_year,citing_venue,"
            "verification_status,citation_category,secondary_positive_evaluation,included_in_positive_impact,"
            "version_read_label,version_read_url,notable_authors,verbatim_quotes,decision_rationale,linked_trace_ids"
        )
        (self.run_dir / "evidence_table.csv").write_text(header, encoding="utf-8")
        base = self.check()
        self.assertIn("冻结基线", base.summary)
        self.assertIn("未启用", base.summary)
        final = self.check("DEL-04", "DEL-03", "CON-04", final_delivery=True)
        self.assertIn("二十列", " ".join(final.blocking_failures))

    def test_direct_entry_prevents_eager_creation_or_dotenv_load(self):
        path = self.root / "missing-cache" / "db"
        with (
            chdir(self.root),
            redirect_stdout(StringIO()),
            patch("citeprobe.infra.llm.load_dotenv_if_exists") as loader,
        ):
            (self.root / ".env").touch()
            status = main(
                [
                    "--cache-db",
                    str(path),
                    "--run-dir",
                    str(self.run_dir),
                    "--out-dir",
                    str(self.out),
                    "--verify-replay",
                ]
            )
            self.assertEqual(status, 1)
            loader.assert_not_called()
        self.assertFalse(path.parent.exists())
        result = read_json_model(self.out / "release_check_report.json", ReleaseCheckResult)
        self.assertTrue(any(s.startswith("REP-01") for s in result.blocking_failures))

    def test_shared_cli_does_not_initialize_cache_or_read_environment(self):
        from citeprobe.cli import main as cli_main

        missing = self.root / "absent" / "db"
        with redirect_stdout(StringIO()), patch("citeprobe.cli.load_dotenv_if_exists") as loader:
            status = cli_main(
                [
                    "check-release",
                    "--cache-db",
                    str(missing),
                    "--run-dir",
                    str(self.run_dir),
                    "--out-dir",
                    str(self.out),
                    "--verify-replay",
                    "--final",
                    "--smoke-cache-db",
                    str(missing),
                ]
            )
            self.assertEqual(status, 1)
            loader.assert_not_called()
        self.assertFalse(missing.parent.exists())

    def test_final_report_rejects_tampered_outputs(self):
        from citeprobe.infra.llm import BudgetExceededError
        from citeprobe.verification.pipeline import run_part_b

        llm = Mock()
        llm.chat_json.side_effect = llm.chat.side_effect = BudgetExceededError("test")
        with patch("httpx.Client.send") as network:
            outputs = run_part_b(
                self.config,
                self.run_dir / "part_a",
                self.run_dir,
                self.root / "data/fellows_snapshot_seed.json",
                self.cache,
                llm,
            )
            network.assert_not_called()
        self.check()
        self.assertIn("defense_and_report_pack", outputs)
        self.check("DEL-04", final_delivery=True)
        for name, old, new in (
            ("survey_report.html", "afterprint", "invalid"),
            ("survey_report.html", "原文支撑理由", "缺失问题"),
            ("survey_report.md", "## 证据表", "## 已改动"),
            (
                "defense_and_report_pack.json",
                '"all_funnels_conserved": true',
                '"all_funnels_conserved": false',
            ),
            ("evidence_table.csv", "W1-E01", "W1-E99"),
        ):
            with self.subTest(name=name, old=old):
                path = self.run_dir / name
                original = path.read_bytes()
                self.assertIn(old, original.decode("utf-8"))
                path.write_bytes(original.replace(old.encode(), new.encode(), 1))
                try:
                    self.check("DEL-04", "DEL-03", final_delivery=True)
                finally:
                    path.write_bytes(original)

    def test_final_requires_ledger_and_cross_scholar_run(self):
        from citeprobe.evaluation.release_checker import _CSV_HEADER

        (self.run_dir / "evidence_table.csv").write_text(",".join(_CSV_HEADER), encoding="utf-8")
        final = self.check("DEL-03", "CON-04", "DEL-04", "REP-02", final_delivery=True, verify_replay=True)
        self.assertIn("defense_and_report_pack.json", " ".join(final.blocking_failures))
        self.assertIn("陈露", " ".join(final.blocking_failures))

    def test_missing_question_or_print_restore_is_blocking(self):
        cases = [{"evidence_id": "W4-E18"}]
        page = (
            "<style>@page {size:A4 portrait} @media print {}</style>"
            '<div id="paper"></div><a href="#defense-case"></a>'
            '<script id="citeprobe-state" type="application/json">'
            + json.dumps({"defense_cases": cases})
            + "</script>"
            "<script>判断依据所在 原文支撑理由 下一步动作的决策依据 缺少该材料时结论如何调整 "
            'window.addEventListener("beforeprint",start);'
            'window.addEventListener("afterprint",finish)</script>'
        )
        _dashboard_structure(page, cases)
        for field in ("W4-E18", "原文支撑理由", "paper", "@media print", "afterprint"):
            with self.subTest(field=field), self.assertRaises(_Failure):
                _dashboard_structure(page.replace(field, "", 1), cases)

    def _stop(self, fulltext):
        row = dict(SEED["samples"][0]["evidence_record"])
        row.update(
            verification_status="Unverified_No_FullText",
            citation_category="Unknown_No_FullText",
            mentions=[],
            notable_authors=[],
            included_in_positive_impact=False,
            linked_trace_ids=["budget"],
        )
        if not fulltext:
            row["version_read"] = {
                "source_tier": "L4_none",
                "parser_engine": "none",
                "version_label": "缺全文",
            }
            self.write(
                "part_a/parsed_citations.json",
                {
                    "documents": [
                        {
                            "citing_work_id": row["citing_work_id"],
                            "target_work_id": "W1",
                            "has_fulltext": False,
                            "version_read": row["version_read"],
                        }
                    ]
                },
            )
        self.write("evidence_table.json", [row])
        stats = json.loads((self.run_dir / "coverage_stats.json").read_bytes())
        stats["per_work"][0].update(unknown_no_fulltext_count=1, background_filtered_count=0)
        self.write("coverage_stats.json", stats)
        trace = dict(SEED["samples"][0]["linked_traces"][0])
        trace.update(
            trace_id="budget",
            trigger_code="T6_Stop_Unknown_Or_Budget",
            target_work_id="W1",
            citing_work_id=row["citing_work_id"],
            observed_gap="无法取得公开全文或调用预算耗尽。",
            action_result="LLM 调用预算耗尽，停止继续核查。" if fulltext else "未取得公开全文",
        )
        self.write("decision_trace.jsonl", trace)
        return trace

    def test_full_text_but_t6_budget_exhausted(self):
        self._stop(True)
        result = self.check()
        self.assertIn("预算止损 1 篇", next(c.detail for c in result.checks if c.check_id == "CON-02"))

    def test_missing_text_with_no_budget_claim(self):
        self._stop(False)
        self.check()

    def test_unverified_with_text_requires_matching_budget_event(self):
        trace = self._stop(True)
        for field, value in [
            ("trace_id", "other"),
            ("target_work_id", "W3"),
            ("citing_work_id", "W1-C99"),
            ("trigger_code", "T1_Disambiguation"),
            ("action_result", "未取得公开全文"),
        ]:
            with self.subTest(field=field):
                self.write("decision_trace.jsonl", {**trace, field: value})
                self.check("CON-02")

    def test_cold_cache_reports_namespace_without_http(self):
        self.cache = SQLiteCache(self.root / "empty.sqlite3")
        with patch("httpx.Client.send") as send:
            report = self.check("REP-01", "REP-02", verify_replay=True)
            send.assert_not_called()
        self.assertIn("part_a_http_dblp", report.checks[-1].detail)

    def test_replay_compares_work_identity_and_paragraphs(self):
        original = {
            k: self.run_dir / "part_a" / (k + ".json")
            for k in ("representative_works", "citing_candidates", "parsed_citations")
        }
        for key in ("representative_works", "parsed_citations"):
            with self.subTest(key=key):
                data = json.loads(original[key].read_bytes())
                if key == "representative_works":
                    data[key][0]["title"] = "Another paper"
                else:
                    data["documents"][0]["paragraphs"][0]["text"] = "Different text"
                self.write("changed.json", data)
                changed = {**original, key: self.run_dir / "changed.json"}
                with patch("citeprobe.evaluation.release_checker.run_part_a", return_value=changed):
                    self.check("REP-02", verify_replay=True)

    def test_replay_uses_disposable_copy_and_checks_smoke(self):
        classify = self.enterContext(
            patch("citeprobe.verification.pipeline.run_part_b", side_effect=self.replay_frozen_evidence)
        )

        def replay(config, out_dir, cache, llm, selection_from=None):
            self.assertIs(cache, llm.cache)
            self.assertTrue(cache.replay_only)
            self.assertNotEqual(cache.db_path, self.cache.db_path)
            return {
                k: self.run_dir / "part_a" / (k + ".json")
                for k in ("representative_works", "citing_candidates", "parsed_citations")
            }

        smoke = self.root / "runs/smoke"
        shutil.copytree(self.run_dir, smoke)
        with patch("citeprobe.evaluation.release_checker.run_part_a", side_effect=replay) as runner:
            controls = [run / "part_a/representative_works.json" for run in (self.run_dir, smoke)]
            self.check(
                verify_replay=True,
                smoke_config=self.config,
                smoke_run_dir=smoke,
                selection_from=controls[0],
                smoke_selection_from=controls[1],
            )
            self.assertEqual(runner.call_count, 2)
            self.assertEqual(classify.call_count, 2)
            self.assertEqual([call.kwargs["selection_from"] for call in runner.call_args_list], controls)
            for call in runner.call_args_list:
                self.assertFalse(call.kwargs["cache"].db_path.exists())
