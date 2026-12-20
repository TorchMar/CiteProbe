"""Offline tests for ecosystem collection, request boundaries and ablation metrics."""

from __future__ import annotations

import base64
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx

from citeprobe import cli
from citeprobe.contracts import (
    AblationBenchmarkResult,
    CandidatePoolResult,
    EcosystemImpactResult,
    HumanAuditDiffResult,
    ParsedCorpusResult,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
)
from citeprobe.contracts import CitationCategory as C
from citeprobe.contracts import ErrorCauseCode as E
from citeprobe.evaluation import ablation_benchmark as benchmark
from citeprobe.evaluation.ablation_benchmark import run_audit_and_ablation
from citeprobe.infra import CacheMissInReplayError, SQLiteCache
from citeprobe.infra._http import PublicHTTP, http_for
from citeprobe.retrieval.ecosystem_collector import run_part_a_ecosystem
from citeprobe.retrieval.pipeline import run_part_a

_ROOT = Path(__file__).resolve().parents[2]
_SEED = _ROOT / "data/final_raw_audit_sample_40.json"


class EcosystemAndAblationTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.temp = Path(temp)
        self.cache = SQLiteCache(self.temp / "cache.sqlite")
        self.config = load_scholar_config(_ROOT / "configs/wang_rui_full.yaml")
        self.enterContext(patch("citeprobe.infra.cache.RateLimiter.wait"))

    def mock_http(self, handler):
        client = httpx.Client
        return patch(
            "citeprobe.infra._http.httpx.Client",
            side_effect=lambda **kwargs: client(transport=httpx.MockTransport(handler)),
        )

    def test_collects_github_dataset_and_model_and_replays_without_tokens_or_network(self):
        targets = self.config.ecosystem_targets
        config = self.config.model_copy(update={"ecosystem_targets": [targets[0], *targets[-2:]]})
        seen = []

        def respond(request):
            host, path = request.url.host, request.url.path
            seen.append((host, path))
            if host == "api.github.com":
                self.assertEqual(request.headers["Authorization"], "Bearer github-test-token")
                self.assertEqual(request.headers["Accept"], "application/vnd.github+json")
                return httpx.Response(
                    200,
                    json={
                        "stargazers_count": 15,
                        "forks_count": 3,
                        "open_issues_count": 2,
                        "watchers_count": 15,
                        "subscribers_count": 0,
                        "language": "Python",
                        "html_url": "https://localhost/repo",
                        "license": {"spdx_id": "MIT"},
                    },
                )
            self.assertEqual(host, "huggingface.co")
            self.assertEqual(request.headers["Authorization"], "Bearer hf-test-token")
            if path.startswith("/api/datasets/"):
                return httpx.Response(
                    200,
                    json={
                        "downloads": 501,
                        "likes": 11,
                        "cardData": {"task_categories": ["text-generation"], "license": "mit"},
                    },
                )
            if path == "/api/models":
                self.assertEqual(
                    dict(request.url.params),
                    {
                        "filter": "dataset:zwhe99/DeepMath-103K",
                        "sort": "downloads",
                        "direction": "-1",
                        "limit": "100",
                    },
                )
                return httpx.Response(
                    200,
                    json=[
                        {"id": "lab/low", "downloads": 1},
                        {"id": "lab/max", "downloads": 90},
                        {"id": "lab/second", "downloads": 29},
                        {"id": "lab/third", "downloads": 20},
                        {"id": "lab/max", "downloads": 2},
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "downloads": 71,
                    "pipeline_tag": "text-generation",
                    "tags": ["license:apache-2.0"],
                    "likes": 0,
                },
            )

        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "github-test-token", "HF_TOKEN": "hf-test-token"}),
            self.mock_http(respond),
        ):
            result = run_part_a_ecosystem(config, self.cache)
        repo, dataset, model = result.artifacts
        self.assertEqual(
            (repo.stars, repo.watchers, repo.license_name, repo.url),
            (15, 0, "MIT", "https://github.com/cooelf/SG-Net"),
        )
        self.assertEqual(
            (dataset.downloads_30d, dataset.downstream_model_count, dataset.downstream_examples),
            (501, 4, ["lab/max", "lab/second", "lab/third"]),
        )
        self.assertEqual(dataset.note, "")
        self.assertEqual(
            (model.primary_language_or_task, model.license_name, model.likes),
            ("text-generation", "apache-2.0", 0),
        )
        self.assertEqual(len(seen), 4)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Unexpected network call: {request.url}")):
            offline = run_part_a_ecosystem(config, replay)
        self.assertEqual(offline.artifacts, result.artifacts)

    def test_downstream_count_discloses_only_a_full_page_as_a_lower_bound(self):
        config = self.config.model_copy(update={"ecosystem_targets": [self.config.ecosystem_targets[-2]]})

        def respond(request):
            if request.url.path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 12})
            self.assertEqual(request.url.path, "/api/models")
            return httpx.Response(200, json=[{"id": f"lab/model-{i}", "downloads": i} for i in range(100)])

        with self.mock_http(respond):
            (dataset,) = run_part_a_ecosystem(config, self.cache).artifacts
        self.assertEqual(dataset.downstream_model_count, 100)
        self.assertEqual(dataset.downstream_examples, ["lab/model-99", "lab/model-98", "lab/model-97"])
        self.assertEqual(dataset.note, "衍生数量达到单页查询上限 100，仅代表公开衍生模型下界。")

    def test_official_hosts_do_not_follow_cross_host_redirects_and_errors_degrade(self):
        targets = self.config.ecosystem_targets
        config = self.config.model_copy(update={"ecosystem_targets": [*targets[:2], *targets[-2:]]})
        seen = []

        def respond(request):
            seen.append(str(request.url))
            path = request.url.path
            if path.endswith("SG-Net"):
                return httpx.Response(
                    302, headers={"Location": "https://huggingface.co/api/models/recipient"}
                )
            if path.endswith("SumCoT"):
                return httpx.Response(404)
            if path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 8})
            if path == "/api/models":
                return httpx.Response(429)
            if path.endswith("DeepMath-Zero-7B"):
                raise httpx.ConnectError("mock connection failure")
            self.fail(f"Unexpected endpoint: {request.url}")

        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "test-github", "HF_TOKEN": "test-hf"}),
            self.mock_http(respond),
        ):
            http = PublicHTTP(self.cache, 30)
            self.assertFalse(http.get("github", "https://huggingface.co/api/models/recipient").ok)
            self.assertFalse(http.get("huggingface", "http://huggingface.co/api/models/recipient").ok)
            result = run_part_a_ecosystem(config, self.cache)
        self.assertEqual(len(seen), 5)
        self.assertNotIn("recipient", " ".join(seen))
        self.assertEqual([item.fetch_status for item in result.artifacts], ["unavailable"] * 4)
        self.assertIn("HTTP 404", result.artifacts[1].note)
        self.assertIn("HTTP 429", result.artifacts[2].note)
        self.assertIsNone(result.artifacts[2].downstream_model_count)
        self.assertEqual(result.artifacts[2].downloads_30d, 8)
        self.assertIn("连接失败", result.artifacts[-1].note)

    def test_empty_ecosystem_and_replay_cache_miss(self):
        empty = self.config.model_copy(update={"ecosystem_targets": []})
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Unexpected network call: {request.url}")):
            self.assertEqual(run_part_a_ecosystem(empty, replay).artifacts, [])
            with self.assertRaises(CacheMissInReplayError):
                run_part_a_ecosystem(self.config, replay)

    def test_authenticated_ecosystem_keeps_private_and_echoed_values_out_of_cache(self):
        targets = self.config.ecosystem_targets
        cfg = self.config.model_copy(update={"ecosystem_targets": [*targets[:2], targets[-2]]})
        token = "temporary-test-github-token"

        def respond(request):
            path = request.url.path
            if path.endswith("SG-Net"):
                self.assertEqual(request.headers["Authorization"], f"Bearer {token}")
                return httpx.Response(
                    200, json={"visibility": "internal", "description": "private-repository-data"}
                )
            if path.endswith("SumCoT"):
                return httpx.Response(200, json={"description": token})
            if path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 3})
            self.assertEqual(request.headers["Authorization"], "Bearer temporary-test-hf-token")
            return httpx.Response(
                200,
                json=[
                    {"id": "lab/private-model", "private": True},
                    {"id": "lab/public-model", "downloads": 9},
                ],
            )

        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": token, "HF_TOKEN": "temporary-test-hf-token"}),
            self.mock_http(respond),
        ):
            online = run_part_a_ecosystem(cfg, self.cache)
        self.assertEqual(
            [artifact.fetch_status for artifact in online.artifacts], ["unavailable", "unavailable", "ok"]
        )
        self.assertEqual(online.artifacts[2].downstream_examples, ["lab/public-model"])
        for source, url, params, expected in (
            ("github", "https://api.github.com/repos/cooelf/SG-Net", {}, {"private": True}),
            ("github", "https://api.github.com/repos/Alsace08/SumCoT", {}, None),
            (
                "huggingface",
                "https://huggingface.co/api/models",
                {
                    "filter": "dataset:zwhe99/DeepMath-103K",
                    "sort": "downloads",
                    "direction": "-1",
                    "limit": 100,
                },
                [{"id": "lab/public-model", "downloads": 9}],
            ),
        ):
            cache_key = self.cache.make_key({"url": url, "params": params})
            entry = self.cache.get(f"part_a_http_{source}", cache_key)
            body = base64.b64decode(entry["body"])
            self.assertEqual(json.loads(body) if body else None, expected)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Unexpected network call: {request.url}")):
            self.assertEqual(run_part_a_ecosystem(cfg, replay).artifacts, online.artifacts)

    def test_pipeline_writes_ecosystem_only_after_frozen_retrieval_budget_and_four_outputs(self):
        fixture = _ROOT / "tests/fixtures/mvp_mock"
        works = read_json_model(fixture / "representative_works.json", WorkSelectionResult)
        pool = read_json_model(fixture / "citing_candidates.json", CandidatePoolResult)
        corpus = read_json_model(fixture / "parsed_citations.json", ParsedCorpusResult)
        limit = self.config.api_budget.max_http_requests
        contexts = []
        retrieval_keys = {"representative_works", "citing_candidates", "parsed_citations", "part_a_traces"}

        def stage(result):
            def call(**kwargs):
                contexts.append(http_for(self.cache, 2))
                return result

            return call

        def collect(config, cache):
            contexts.append(http_for(cache, 3))
            self.assertEqual(contexts[-1].budget, 30)
            self.assertIsNot(contexts[-1], contexts[0])
            self.assertEqual({path.stem for path in (self.temp / "full").iterdir()}, retrieval_keys)
            return EcosystemImpactResult(
                scholar_name_zh=config.scholar_name_zh, scholar_name_en=config.scholar_name_en
            )

        with (
            patch("citeprobe.retrieval.pipeline.run_part_a_m1", side_effect=stage((works, []))),
            patch("citeprobe.retrieval.pipeline.run_part_a_m2", side_effect=stage(pool)),
            patch("citeprobe.retrieval.pipeline.run_part_a_m3", side_effect=stage((corpus, []))),
            patch("citeprobe.retrieval.pipeline.run_part_a_ecosystem", side_effect=collect) as eco,
        ):
            result = run_part_a(self.config, self.temp / "full", self.cache, Mock())
            self.assertEqual(set(result), retrieval_keys | {"ecosystem_impact"})
            self.assertTrue(all(ctx is contexts[0] and ctx.budget == limit for ctx in contexts[:3]))
            empty = self.config.model_copy(update={"ecosystem_targets": []})
            result = run_part_a(empty, self.temp / "mvp", self.cache, Mock())
            self.assertEqual(set(result), retrieval_keys)
            self.assertFalse((self.temp / "mvp/ecosystem_impact.json").exists())
            eco.assert_called_once()

    def test_audit_labels_and_computes_three_systems_and_independent_subset(self):
        seed = json.loads(_SEED.read_text(encoding="utf-8"))
        first = seed["samples"][0]["evidence_record"]
        llm = Mock()
        llm.chat_json.side_effect = [
            {
                "papers": [
                    {
                        "title": first["citing_title"],
                        "year": first["citing_year"],
                        "citation_category": "Background_Mention",
                        "verbatim_quote": first["mentions"][0]["verbatim_quote"],
                    },
                    {
                        "title": "An invented title not in the seed",
                        "year": 2024,
                        "citation_category": "Method_Adoption",
                        "verbatim_quote": "This unsupported claim must be counted.",
                    },
                ]
            },
            {"papers": []},
            {"papers": []},
            {"papers": []},
        ]
        frozen = self.temp / "frozen"
        frozen.mkdir()
        table = frozen / "evidence_table.json"
        original = json.dumps([sample["evidence_record"] for sample in seed["samples"]]).encode()
        table.write_bytes(original)
        outputs = run_audit_and_ablation(self.config, _SEED, frozen, self.temp / "report", self.cache, llm)
        self.assertEqual(table.read_bytes(), original)
        self.assertEqual(llm.chat_json.call_count, 4)
        for call in llm.chat_json.call_args_list:
            self.assertEqual(call.kwargs, {"tier": "fast", "temperature": 0.0})
            self.assertNotIn(first["citing_title"], json.dumps(call.args))
        audit = read_json_model(outputs["human_audit_diff"], HumanAuditDiffResult)
        by_id = {row.evidence_id: row for row in audit.items}
        self.assertEqual(audit.sampled_count, 40)
        self.assertEqual(audit.exact_category_matches, 34)
        for sample in seed["samples"]:
            item = by_id[sample["evidence_id"]]
            self.assertEqual(
                item.human_gold_category == C.Unknown_No_FullText,
                not sample["has_fulltext"],
                item.evidence_id,
            )
        for key in ("W2-E09", "W2-E15"):
            self.assertEqual(by_id[key].human_gold_category, C.Background_Mention)
            self.assertTrue(by_id[key].category_match)
        for key in ("W2-E07", "W2-E09"):
            self.assertFalse(by_id[key].quote_verified_in_fulltext)
            self.assertIn("字面可回查但引句未覆盖目标作引用锚点", by_id[key].audit_notes)
        self.assertEqual(by_id["W2-E15"].error_cause, E.Self_Or_Coauthor_Boundary)
        self.assertNotIn("Hai  Yan Zhao", by_id["W2-E15"].overlapping_authors)
        self.assertEqual(by_id["W4-E09"].human_gold_category, C.Method_Extension)
        self.assertEqual(by_id["W4-E09"].error_cause, E.Resource_Vs_Method_Boundary)
        for key in ("W1-E04", "W1-E16", "W2-E05"):
            self.assertTrue(by_id[key].notable_author_verified, key)
        survey = by_id["W4-E18"]
        self.assertEqual(
            (survey.human_gold_category, survey.error_cause),
            (C.Background_Mention, E.Survey_Exposition_Overreach),
        )
        self.assertTrue({"Rui Wang", "Hai Zhao", "Zhuosheng Zhang"}.issubset(survey.overlapping_authors))
        self.assertTrue(survey.quote_verified_in_fulltext)
        self.assertIn("复核第84段原文", survey.audit_notes)
        self.assertIn("没有目标作的引文", by_id["W2-E07"].audit_notes)
        self.assertIn("2020c. SG-Net", by_id["W2-E09"].audit_notes)
        self.assertEqual(by_id["W4-E06"].human_gold_category, C.Negative_Or_Limitation)
        self.assertEqual(by_id["W3-E15"].human_gold_category, C.Method_Extension)
        self.assertTrue(by_id["W3-E07"].category_match and by_id["W3-E07"].is_self_or_core_coauthor)
        self.assertFalse(by_id["W2-E15"].quote_verified_in_fulltext)
        result = read_json_model(outputs["ablation_metrics"], AblationBenchmarkResult)
        direct, snippets, full, independent = result.systems
        self.assertEqual(direct.verbatim_quote_grounding_rate, 0.5)
        self.assertEqual(direct.hallucinated_or_unverified_rate, 0.5)
        self.assertEqual(direct.accuracy_7class, 1 / 40)
        self.assertEqual(full.accuracy_7class, audit.exact_accuracy)
        self.assertEqual(full.restraint_compliance_rate, 36 / 40)
        self.assertEqual(full.prestige_verification_accuracy, 1)
        self.assertEqual(full.verbatim_quote_grounding_rate, 62 / 63)
        self.assertEqual(independent.evaluated_count, 40 - audit.self_or_coauthor_count)
        for metric in (
            "verbatim_quote_grounding_rate",
            "resource_separation_f1",
            "restraint_compliance_rate",
        ):
            self.assertGreater(getattr(full, metric), getattr(direct, metric))
            self.assertGreater(getattr(full, metric), getattr(snippets, metric))
        summary = outputs["ablation_summary"].read_text(encoding="utf-8")
        self.assertIn("综述复述过判", summary)
        self.assertNotRegex(summary, r"[\u4e00-\u9fff]\s*[（(]\s*[A-Za-z]")
        self.assertNotRegex(summary, "颠覆|奠基|里程碑|开创性|划时代|革命性")

    def test_author_keys_close_hyphens_but_keep_full_middle_names(self):
        keys = benchmark._author_match_keys
        for name, canonical in (
            ("Zhuo-Sheng Zhang", "Zhuosheng Zhang"),
            ("Zhuo Sheng Zhang", "Zhuosheng Zhang"),
            ("Ruí Wang 0015", "Rui Wang"),
            ("Christopher D. Manning", "Christopher Manning"),
            ("Dragomir R. Radev", "Dragomir Radev"),
            ("Rui M. Wang", "Rui Wang"),
        ):
            self.assertTrue(keys(name) & keys(canonical), name)
        for hyphen in "-‐‑‒–—―−﹘﹣－":
            self.assertIn("space:zhuosheng zhang", keys(f"ZHUO{hyphen}Sheng Zhang"))
        for name in ("Hai  Yan Zhao", "Rui-Lin Wang", "Rui Ming Wang", "Rui M. Ming Wang"):
            self.assertFalse(keys(name) & (keys("Hai Zhao") | keys("Rui Wang")), name)

    def test_fulltext_outside_seed_window_and_minimum_quote_length(self):
        seed = benchmark._load_seed(_SEED, self.temp, self.config)
        first = seed.samples[0]
        quote = "This sentence appears only outside the seed window."
        self.assertFalse(benchmark._quote_grounded(first, quote))
        docs = []
        for sample in seed.samples:
            paragraphs = {p.para_idx: p.text for p in sample.context_paragraphs}
            paragraphs.update(benchmark.FULLTEXT_SUPPORT.get(sample.evidence_id, ()))
            if sample is first:
                paragraphs[999] = quote + " 这是完整正文引句。"
            docs.append(
                {
                    "target_work_id": sample.target_work_id,
                    "citing_work_id": sample.citing_work_id,
                    "has_fulltext": sample.has_fulltext,
                    "version_read": sample.evidence_record.version_read.model_dump(),
                    "paragraphs": [{"para_idx": i, "text": text} for i, text in paragraphs.items()],
                }
            )
        corpus = self.temp / "parsed_citations.json"
        corpus.write_text(json.dumps({"documents": docs}), encoding="utf-8")
        loaded = benchmark._load_seed(_SEED, self.temp, self.config).samples[0]
        self.assertTrue(benchmark._quote_grounded(loaded, quote.replace(" ", " \n "), 999))
        self.assertTrue(benchmark._quote_grounded(loaded, "这是完整正文引句"))
        self.assertFalse(benchmark._quote_grounded(loaded, quote, 998))
        for short in ("", "This", "This sentence", "这是完整正文"):
            self.assertFalse(benchmark._quote_grounded(loaded, short))
        corpus.write_text(corpus.read_text(encoding="utf-8").replace("SG-Net", "other"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "frozen full text: W2-E09"):
            benchmark._load_seed(_SEED, self.temp, self.config)

    def test_prestige_verifies_alias_position_and_homepage_and_detects_omissions(self):
        seed = benchmark._load_seed(_SEED, self.temp, self.config)
        sample = next(s for s in seed.samples if s.evidence_id == "W1-E04")
        fellows = json.loads((_ROOT / "data/fellows_snapshot_seed.json").read_text(encoding="utf-8"))[
            "scholars"
        ]
        expected = benchmark._verified_authors(sample, fellows)
        self.assertIn("ACL Fellow", expected["Dragomir R. Radev"][0])
        claims = sample.evidence_record.notable_authors
        homepage = claims[-1].model_copy(
            update={
                "name": "Dragomir Radev",
                "verification_source_type": "official_homepage",
                "verification_url": "https://example.edu/faculty/radev",
                "honor_title": "ACL Fellow",
            }
        )
        for changes, valid in (
            ({}, True),
            ({"verification_url": "file:///local"}, False),
            ({"honor_title": "高指标学者"}, False),
            ({"honor_title": " "}, False),
            ({"author_role": benchmark.AuthorRole.first}, False),
        ):
            claims[-1] = homepage.model_copy(update=changes)
            full = benchmark._full_prediction(sample, expected)
            self.assertEqual(
                benchmark._audit_item(sample, self.config, full, expected).notable_author_verified,
                valid,
                changes,
            )
        claims[-1] = homepage
        without_snapshot = {k: v for k, v in expected.items() if k != "Dragomir R. Radev"}
        full = benchmark._full_prediction(sample, without_snapshot)
        item = benchmark._audit_item(sample, self.config, full, without_snapshot)
        self.assertTrue(item.notable_author_verified)
        key = sample.evidence_id
        score = benchmark._score(
            "citeprobe_full", [sample], {key: item}, {key: full}, {key: without_snapshot}
        )
        self.assertEqual(score.prestige_verification_accuracy, 1)
        claims.pop()
        full = benchmark._full_prediction(sample, expected)
        self.assertFalse(benchmark._audit_item(sample, self.config, full, expected).notable_author_verified)

    def test_direct_highest_similarity_wins_and_unquoted_claims_cost_one_each(self):
        seed = benchmark._load_seed(_SEED, self.temp, self.config)
        rows = {s.evidence_id: s.evidence_record for s in seed.samples}
        first, second = rows["W1-E01"], rows["W1-E02"]
        near = first.citing_title[:-2] + "xy"
        self.assertTrue(benchmark._match_title(near, first.citing_year, [seed.samples[0]]))
        llm = Mock()
        llm.chat_json.side_effect = [
            {
                "papers": [
                    {"title": near, "year": first.citing_year, "citation_category": "Method_Adoption"},
                    {
                        "title": first.citing_title,
                        "year": first.citing_year,
                        "citation_category": "Background_Mention",
                        "verbatim_quote": first.mentions[0].verbatim_quote,
                    },
                    {
                        "title": second.citing_title,
                        "year": second.citing_year,
                        "citation_category": "Resource_Reuse_Only",
                    },
                ]
            },
            {"papers": []},
            {"papers": []},
            {"papers": []},
        ]
        outputs = run_audit_and_ablation(
            self.config, _SEED, self.temp / "frozen", self.temp / "report", self.cache, llm
        )
        direct = read_json_model(outputs["ablation_metrics"], AblationBenchmarkResult).systems[0]
        self.assertEqual(direct.accuracy_7class, 1 / 40)
        self.assertEqual(direct.verbatim_quote_grounding_rate, 1 / 3)
        self.assertEqual(direct.restraint_compliance_rate, 1 / 3)
        self.assertEqual(direct.hallucinated_or_unverified_rate, 1 / 3)
        self.assertIn("开放式样本外正向主张 1 条", direct.notes)
        struc = next(s for s in seed.samples if s.evidence_id == "W3-E02")
        self.assertTrue(benchmark._match_title(struc.evidence_record.citing_title, 2024, [struc]))
        self.assertFalse(benchmark._match_title(struc.evidence_record.citing_title, 2025, [struc]))
        version = struc.citing_candidate.merged_versions[0].model_copy(update={"year": 2025})
        struc.citing_candidate.merged_versions.append(version)
        self.assertTrue(benchmark._match_title(struc.evidence_record.citing_title, 2025, [struc]))

    def test_restraint_requires_r4_grounding_and_verified_team_claims(self):
        seed = benchmark._load_seed(_SEED, self.temp, self.config)
        sample = next(s for s in seed.samples if s.evidence_id == "W1-E04")
        key = sample.evidence_id
        expected = {"Dragomir R. Radev": ("ACL Fellow", "", True)}
        full = benchmark._full_prediction(sample, expected)
        audit = benchmark._audit_item(sample, self.config, full, expected)
        for category, title, team, compliant in (
            (C.Background_Mention, "ACL Fellow", True, 1),
            (C.Background_Mention, "ACL Fellow", False, 0),
            (C.Background_Mention, "Other Fellow", True, 0),
            (C.Unknown_No_FullText, "ACL Fellow", True, 0),
            (C.Method_Adoption, "ACL Fellow", True, 0),
        ):
            claim = benchmark._Honor("Dragomir Radev", title, team)
            prediction = benchmark._Prediction(category, full.quotes, (claim,))
            answers = benchmark._DirectAnswers({key: prediction}, [], 0, 0)
            score = benchmark._score(
                "direct_llm_qa", [sample], {key: audit}, answers.matched, {key: expected}, answers
            )
            self.assertEqual(score.restraint_compliance_rate, compliant, (category, title, team))

    def test_direct_scoring_counts_only_explicit_valid_categories_and_deduplicates_outputs(self):
        seed = json.loads(_SEED.read_text(encoding="utf-8"))
        rows = {sample["evidence_id"]: sample["evidence_record"] for sample in seed["samples"]}

        def output(key, category=None, quote=""):
            row = rows[key]
            return {
                "title": row["citing_title"],
                "year": row["citing_year"],
                "citation_category": category,
                "verbatim_quote": quote,
            }

        background = output("W1-E01", "Background_Mention", rows["W1-E01"]["mentions"][0]["verbatim_quote"])
        unmatched = {
            "title": "An invented title not in the seed",
            "year": 2024,
            "verbatim_quote": "An unavailable quotation.",
        }
        llm = Mock()
        llm.chat_json.side_effect = [
            {
                "papers": [
                    background,
                    {**background, "citation_category": "Method_Adoption"},
                    output("W1-E16", "Unknown_No_FullText"),
                    output("W1-E02", "invalid"),
                    unmatched,
                    {**unmatched, "title": unmatched["title"].upper()},
                    {"year": 2024},
                ]
            },
            *[{"papers": []} for _ in range(3)],
        ]
        outputs = run_audit_and_ablation(
            self.config, _SEED, self.temp / "frozen", self.temp / "out", self.cache, llm
        )
        result = read_json_model(outputs["ablation_metrics"], AblationBenchmarkResult)
        direct = result.systems[0]
        self.assertEqual(direct.accuracy_7class, 2 / 40)
        self.assertEqual(direct.verbatim_quote_grounding_rate, 1 / 2)
        self.assertEqual(direct.hallucinated_or_unverified_rate, 2 / 5)
        self.assertEqual(direct.restraint_compliance_rate, 2 / 5)
        self.assertIn("返回 7 条", direct.notes)
        self.assertIn("重复 2 条", direct.notes)
        self.assertIn("未匹配 1 条，格式无效 1 条", direct.notes)

    def test_run_blocks_frozen_outputs_before_cache_or_pipeline(self):
        with (
            patch.object(cli, "load_dotenv_if_exists") as dotenv,
            patch.object(cli, "SQLiteCache") as cache,
            patch.object(cli, "run_part_a") as part_a,
        ):
            for name in ("final", "mvp_stage1", "final_raw/nested", "mvp_stage1_raw/nested"):
                args = cli.build_parser().parse_args(["run", "--config", "unused", "--run-id", name])
                with self.assertRaisesRegex(ValueError, "Refusing to overwrite frozen baseline directory"):
                    cli.cmd_run(args)
            dotenv.assert_not_called()
            cache.assert_not_called()
            part_a.assert_not_called()

    def test_abstention_and_cli_import_with_frozen_read_only_input(self):
        llm = Mock()
        llm.chat_json.return_value = {"papers": []}
        source = self.temp / "ablation"
        outputs = run_audit_and_ablation(self.config, _SEED, self.temp / "frozen", source, self.cache, llm)
        direct = read_json_model(outputs["ablation_metrics"], AblationBenchmarkResult).systems[0]
        self.assertIn("模型未返回可评估条目（0/0）", direct.notes)
        self.assertIn(direct.notes, outputs["ablation_summary"].read_text(encoding="utf-8"))
        self.assertEqual(
            (
                direct.accuracy_7class,
                direct.restraint_compliance_rate,
                direct.verbatim_quote_grounding_rate,
                direct.prestige_verification_accuracy,
            ),
            (0, 0, 0, 0),
        )
        frozen_input = _ROOT / "runs/final_raw/part_a"
        args = cli.build_parser().parse_args(
            [
                "run",
                "--config",
                str(_ROOT / "configs/wang_rui_full.yaml"),
                "--part",
                "b",
                "--from-dir",
                str(frozen_input),
                "--ablation-dir",
                str(source),
                "--out-root",
                str(self.temp),
                "--run-id",
                "view",
            ]
        )
        report = self.temp / "view_raw"
        pipeline = Mock()
        pipeline.run_part_b.return_value = {}
        with (
            patch.dict("sys.modules", {"citeprobe.verification.pipeline": pipeline}),
            patch.object(cli, "load_dotenv_if_exists"),
            patch.object(cli, "SQLiteCache"),
            patch.object(cli, "LLMClient"),
            patch("builtins.print"),
        ):
            self.assertEqual(cli.cmd_run(args), 0)
        self.assertEqual(pipeline.run_part_b.call_args.kwargs["part_a_dir"], frozen_input)
        self.assertEqual(pipeline.run_part_b.call_args.kwargs["out_dir"], report)
        for name in ("human_audit_diff.json", "ablation_metrics.json"):
            self.assertEqual((report / name).read_bytes(), (source / name).read_bytes())
        existing = report / "human_audit_diff.json"
        existing.write_bytes(b"preserve")
        cli._copy_ablation_results(source, report, self.config.scholar_name_en)
        self.assertEqual(existing.read_bytes(), b"preserve")
        metrics = outputs["ablation_metrics"]
        raw = json.loads(metrics.read_bytes())
        for scholar in ("Another Scholar", None):
            raw["scholar_name_en"] = scholar
            metrics.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "scholar_name_en"):
                cli._copy_ablation_results(source, self.temp / "invalid", self.config.scholar_name_en)
            self.assertFalse((self.temp / "invalid").exists())
        metrics.write_text(
            json.dumps({"scholar_name_en": self.config.scholar_name_en, "systems": "invalid"}),
            encoding="utf-8",
        )
        with self.assertRaises(ValueError):
            cli._copy_ablation_results(source, self.temp / "invalid", self.config.scholar_name_en)
        self.assertFalse((self.temp / "invalid").exists())

    def test_audit_rejects_changed_gold_evidence_before_model_calls(self):
        llm = Mock()
        for kind in ("context", "bibliography", "snippet"):
            with self.subTest(kind=kind):
                seed = json.loads(_SEED.read_text(encoding="utf-8"))
                if kind == "context":
                    s = next(row for row in seed["samples"] if row["evidence_id"] == "W4-E18")
                    next(row for row in s["context_paragraphs"] if row["para_idx"] == 84)["text"] = (
                        "Different evidence."
                    )
                elif kind == "snippet":
                    s = next(row for row in seed["samples"] if row["evidence_id"] == "W4-E09")
                    s["citing_candidate"]["s2_contexts"] = []
                else:
                    s = next(row for row in seed["samples"] if row["evidence_id"] == "W2-E09")
                    for row in s["initial_slices"]:
                        row["bib_entry_matched"] = row["bib_entry_matched"].replace(
                            "2020c. SG-Net", "2020a. SG-Net"
                        )
                changed = self.temp / f"{kind}.json"
                changed.write_text(json.dumps(seed), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Gold evidence"):
                    run_audit_and_ablation(
                        self.config, changed, self.temp / "frozen", self.temp / "out", self.cache, llm
                    )
        llm.chat_json.assert_not_called()

    def test_audit_propagates_replay_cache_miss_without_writing_results(self):
        llm = Mock()
        llm.chat_json.side_effect = CacheMissInReplayError("missing direct answer")
        output = self.temp / "missing"
        with self.assertRaises(CacheMissInReplayError):
            run_audit_and_ablation(self.config, _SEED, self.temp / "frozen", output, self.cache, llm)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
