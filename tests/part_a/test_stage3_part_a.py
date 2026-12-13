"""Offline contract, request boundary and benchmark regression tests for Stage 3."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx

from citeprobe.contracts import (
    AblationBenchmarkResult, CandidatePoolResult, CitationCategory as C, EcosystemImpactResult,
    ErrorCauseCode as E, HumanAuditDiffResult, ParsedCorpusResult, WorkSelectionResult,
    load_scholar_config, read_json_model,
)
from citeprobe.infra import CacheMissInReplayError, SQLiteCache
from citeprobe.part_a._http import PublicHTTP, http_for
from citeprobe.part_a.ablation_benchmark import run_audit_and_ablation
from citeprobe.part_a.ecosystem_collector import run_part_a_ecosystem
from citeprobe.part_a.pipeline import run_part_a

_ROOT = Path(__file__).resolve().parents[2]
_SEED = _ROOT / "data/final_raw_audit_sample_40.json"


class Stage3PartATests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.temp = Path(temp)
        self.cache = SQLiteCache(self.temp / "cache.sqlite")
        self.config = load_scholar_config(_ROOT / "configs/wang_rui_full.yaml")
        self.enterContext(patch("citeprobe.infra.cache.RateLimiter.wait"))

    def mock_http(self, handler):
        client = httpx.Client
        return patch("citeprobe.part_a._http.httpx.Client",
                     side_effect=lambda **kwargs: client(transport=httpx.MockTransport(handler)))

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
                return httpx.Response(200, json={
                    "stargazers_count": 15, "forks_count": 3, "open_issues_count": 2,
                    "watchers_count": 15, "subscribers_count": 0, "language": "Python",
                    "html_url": "https://localhost/repo", "license": {"spdx_id": "MIT"},
                })
            self.assertEqual(host, "huggingface.co")
            self.assertEqual(request.headers["Authorization"], "Bearer hf-test-token")
            if path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 501, "likes": 11,
                    "cardData": {"task_categories": ["text-generation"], "license": "mit"}})
            if path == "/api/models":
                self.assertEqual(dict(request.url.params), {"filter": "dataset:zwhe99/DeepMath-103K", "limit": "100"})
                return httpx.Response(200, json=[{"id": "lab/low", "downloads": 1},
                    {"id": "lab/max", "downloads": 90}, {"id": "lab/second", "downloads": 29},
                    {"id": "lab/third", "downloads": 20}, {"id": "lab/max", "downloads": 2}])
            return httpx.Response(200, json={"downloads": 71, "pipeline_tag": "text-generation",
                                             "tags": ["license:apache-2.0"], "likes": 0})

        with patch.dict("os.environ", {"GITHUB_TOKEN": "github-test-token", "HF_TOKEN": "hf-test-token"}), \
             self.mock_http(respond):
            result = run_part_a_ecosystem(config, self.cache)
        repo, dataset, model = result.artifacts
        self.assertEqual((repo.stars, repo.watchers, repo.license_name, repo.url),
                         (15, 0, "MIT", "https://github.com/cooelf/SG-Net"))
        self.assertEqual((dataset.downloads_30d, dataset.downstream_model_count, dataset.downstream_examples),
                         (501, 4, ["lab/max", "lab/second", "lab/third"]))
        self.assertEqual((model.primary_language_or_task, model.license_name, model.likes),
                         ("text-generation", "apache-2.0", 0))
        self.assertEqual(len(seen), 4)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Unexpected network call: {request.url}")):
            offline = run_part_a_ecosystem(config, replay)
        self.assertEqual(offline.artifacts, result.artifacts)

    def test_official_hosts_do_not_follow_cross_host_redirects_and_errors_degrade(self):
        targets = self.config.ecosystem_targets
        config = self.config.model_copy(update={"ecosystem_targets": [*targets[:2], *targets[-2:]]})
        seen = []

        def respond(request):
            seen.append(str(request.url))
            path = request.url.path
            if path.endswith("SG-Net"):
                return httpx.Response(302, headers={"Location": "https://huggingface.co/api/models/recipient"})
            if path.endswith("SumCoT"):
                return httpx.Response(404)
            if path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 8})
            if path == "/api/models":
                return httpx.Response(429)
            if path.endswith("DeepMath-Zero-7B"):
                raise httpx.ConnectError("mock connection failure")
            self.fail(f"Unexpected endpoint: {request.url}")

        with patch.dict("os.environ", {"GITHUB_TOKEN": "test-github", "HF_TOKEN": "test-hf"}), self.mock_http(respond):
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
                return httpx.Response(200, json={"visibility": "internal", "description": "private-repository-data"})
            if path.endswith("SumCoT"):
                return httpx.Response(200, json={"description": token})
            if path.startswith("/api/datasets/"):
                return httpx.Response(200, json={"downloads": 3})
            self.assertEqual(request.headers["Authorization"], "Bearer temporary-test-hf-token")
            return httpx.Response(200, json=[{"id": "lab/private-model", "private": True},
                                             {"id": "lab/public-model", "downloads": 9}])

        with patch.dict("os.environ", {"GITHUB_TOKEN": token, "HF_TOKEN": "temporary-test-hf-token"}), \
             self.mock_http(respond):
            online = run_part_a_ecosystem(cfg, self.cache)
        self.assertEqual([artifact.fetch_status for artifact in online.artifacts], ["unavailable", "unavailable", "ok"])
        self.assertEqual(online.artifacts[2].downstream_examples, ["lab/public-model"])
        for source, url, params, expected in (
            ("github", "https://api.github.com/repos/cooelf/SG-Net", {}, {"private": True}),
            ("github", "https://api.github.com/repos/Alsace08/SumCoT", {}, None),
            ("huggingface", "https://huggingface.co/api/models", {"filter": "dataset:zwhe99/DeepMath-103K", "limit": 100},
             [{"id": "lab/public-model", "downloads": 9}]),
        ):
            cache_key = self.cache.make_key({"url": url, "params": params})
            entry = self.cache.get(f"part_a_http_{source}", cache_key)
            body = base64.b64decode(entry["body"])
            self.assertEqual(json.loads(body) if body else None, expected)
        replay = SQLiteCache(self.cache.db_path, replay_only=True)
        with self.mock_http(lambda request: self.fail(f"Unexpected network call: {request.url}")):
            self.assertEqual(run_part_a_ecosystem(cfg, replay).artifacts, online.artifacts)

    def test_pipeline_writes_ecosystem_only_after_frozen_stage2_budget_and_four_outputs(self):
        fixture = _ROOT / "tests/fixtures/mvp_mock"
        works = read_json_model(fixture / "representative_works.json", WorkSelectionResult)
        pool = read_json_model(fixture / "citing_candidates.json", CandidatePoolResult)
        corpus = read_json_model(fixture / "parsed_citations.json", ParsedCorpusResult)
        limit = self.config.api_budget.max_http_requests
        contexts = []
        stage2_keys = {"representative_works", "citing_candidates", "parsed_citations", "part_a_traces"}

        def stage(result):
            def call(**kwargs):
                contexts.append(http_for(self.cache, 2))
                return result
            return call

        def collect(config, cache):
            contexts.append(http_for(cache, 3))
            self.assertEqual(contexts[-1].budget, 30)
            self.assertIsNot(contexts[-1], contexts[0])
            self.assertEqual({path.stem for path in (self.temp / "full").iterdir()}, stage2_keys)
            return EcosystemImpactResult(scholar_name_zh=config.scholar_name_zh, scholar_name_en=config.scholar_name_en)

        with patch("citeprobe.part_a.pipeline.run_part_a_m1", side_effect=stage((works, []))), \
             patch("citeprobe.part_a.pipeline.run_part_a_m2", side_effect=stage(pool)), \
             patch("citeprobe.part_a.pipeline.run_part_a_m3", side_effect=stage((corpus, []))), \
             patch("citeprobe.part_a.pipeline.run_part_a_ecosystem", side_effect=collect) as eco:
            result = run_part_a(self.config, self.temp / "full", self.cache, Mock())
            self.assertEqual(set(result), stage2_keys | {"ecosystem_impact"})
            self.assertTrue(all(ctx is contexts[0] and ctx.budget == limit for ctx in contexts[:3]))
            empty = self.config.model_copy(update={"ecosystem_targets": []})
            result = run_part_a(empty, self.temp / "mvp", self.cache, Mock())
            self.assertEqual(set(result), stage2_keys)
            self.assertFalse((self.temp / "mvp/ecosystem_impact.json").exists())
            eco.assert_called_once()

    def test_audit_labels_and_computes_three_systems_and_independent_subset(self):
        seed = json.loads(_SEED.read_text(encoding="utf-8"))
        first = seed["samples"][0]["evidence_record"]
        llm = Mock()
        llm.chat_json.side_effect = [{"papers": [
            {"title": first["citing_title"], "year": first["citing_year"], "citation_category": "Background_Mention",
             "verbatim_quote": first["mentions"][0]["verbatim_quote"]},
            {"title": "An invented title not in the seed", "year": 2024, "citation_category": "Method_Adoption",
             "verbatim_quote": "This unsupported claim must be counted."},
        ]}, {"papers": []}, {"papers": []}, {"papers": []}]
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
        survey = by_id["W4-E18"]
        self.assertEqual((survey.human_gold_category, survey.error_cause), (C.Background_Mention, E.Survey_Exposition_Overreach))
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
        self.assertEqual(independent.evaluated_count, 40 - audit.self_or_coauthor_count)
        for metric in ("verbatim_quote_grounding_rate", "resource_separation_f1", "restraint_compliance_rate"):
            self.assertGreater(getattr(full, metric), getattr(direct, metric))
            self.assertGreater(getattr(full, metric), getattr(snippets, metric))
        summary = outputs["ablation_summary"].read_text(encoding="utf-8")
        self.assertIn("综述复述过判", summary)
        self.assertNotRegex(summary, r"[\u4e00-\u9fff]\s*[（(]\s*[A-Za-z]")

    def test_direct_scoring_counts_only_explicit_valid_categories_and_deduplicates_outputs(self):
        seed = json.loads(_SEED.read_text(encoding="utf-8"))
        rows = {sample["evidence_id"]: sample["evidence_record"] for sample in seed["samples"]}

        def output(key, category=None, quote=""):
            row = rows[key]
            return {"title": row["citing_title"], "year": row["citing_year"],
                    "citation_category": category, "verbatim_quote": quote}

        background = output("W1-E01", "Background_Mention", rows["W1-E01"]["mentions"][0]["verbatim_quote"])
        unmatched = {"title": "An invented title not in the seed", "year": 2024,
                     "verbatim_quote": "An unavailable quotation."}
        llm = Mock()
        llm.chat_json.side_effect = [{"papers": [background, {**background, "citation_category": "Method_Adoption"},
            output("W1-E16", "Unknown_No_FullText"), output("W1-E02", "invalid"), unmatched,
            {**unmatched, "title": unmatched["title"].upper()}, {"year": 2024},
        ]}, *[{"papers": []} for _ in range(3)]]
        outputs = run_audit_and_ablation(self.config, _SEED, self.temp / "frozen", self.temp / "out", self.cache, llm)
        result = read_json_model(outputs["ablation_metrics"], AblationBenchmarkResult)
        direct = result.systems[0]
        self.assertEqual(direct.accuracy_7class, 2 / 40)
        self.assertEqual(direct.verbatim_quote_grounding_rate, 1 / 2)
        self.assertEqual(direct.hallucinated_or_unverified_rate, 2 / 5)
        self.assertEqual(direct.restraint_compliance_rate, 2 / 5)
        self.assertIn("返回 7 条", direct.notes)
        self.assertIn("重复 2 条", direct.notes)
        self.assertIn("未匹配 1 条，格式无效 1 条", direct.notes)

    def test_audit_rejects_changed_gold_evidence_before_model_calls(self):
        llm = Mock()
        for kind in ("context", "bibliography"):
            with self.subTest(kind=kind):
                seed = json.loads(_SEED.read_text(encoding="utf-8"))
                if kind == "context":
                    s = next(row for row in seed["samples"] if row["evidence_id"] == "W4-E18")
                    next(row for row in s["context_paragraphs"] if row["para_idx"] == 84)["text"] = "Different evidence."
                else:
                    s = next(row for row in seed["samples"] if row["evidence_id"] == "W2-E09")
                    for row in s["initial_slices"]:
                        row["bib_entry_matched"] = row["bib_entry_matched"].replace("2020c. SG-Net", "2020a. SG-Net")
                changed = self.temp / f"{kind}.json"
                changed.write_text(json.dumps(seed), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Gold evidence"):
                    run_audit_and_ablation(self.config, changed, self.temp / "frozen", self.temp / "out", self.cache, llm)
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
