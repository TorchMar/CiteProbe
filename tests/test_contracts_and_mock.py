"""Unit tests validating frozen contracts, shared infra, and golden mvp_mock fixtures."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from citeprobe.cli import build_parser, cmd_check_release
from citeprobe.contracts import (
    AblationBenchmarkResult,
    AblationSystemMetrics,
    AuthorRole,
    CandidatePoolResult,
    CitationCategory,
    CitingAuthorRaw,
    CitingCandidate,
    DecisionTraceEvent,
    EcosystemImpactResult,
    ErrorCauseCode,
    EvidenceRecord,
    HumanAuditDiffResult,
    HumanAuditItem,
    NotableAuthor,
    ParsedCorpusResult,
    ReleaseCheckItem,
    ReleaseCheckResult,
    RepresentativeWork,
    VerificationStatus,
    VersionReadInfo,
    VersionRef,
    WorkCoverageBreakdown,
    WorkFunnelInit,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
    write_json_model,
)
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import BudgetExceededError, LLMClient, extract_json_object

REPO_ROOT = Path(__file__).resolve().parents[1]
MOCK_DIR = REPO_ROOT / "tests" / "fixtures" / "mvp_mock"


class TestContractsAndInfra(unittest.TestCase):
    def test_fixture_prompt_is_offline_and_uses_mock_evidence(self):
        args = build_parser().parse_args(["verify-fixtures", "--show-prompt"])
        with patch.object(LLMClient, "chat", side_effect=AssertionError), patch("builtins.print") as output:
            self.assertEqual(args.func(args), 0)
        messages = json.loads(output.call_args.args[0])
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        payload = json.loads(messages[1]["content"])
        self.assertIn("[Para 1]", payload["正文片段"])
        self.assertIn("SumCoT", payload["正文片段"])
        self.assertIn("tentative_category", payload["输出JSON字段说明"])

    def test_fixture_check_rejects_missing_config(self):
        args = build_parser().parse_args(["verify-fixtures"])
        with patch.object(Path, "is_file", return_value=False), patch("builtins.print"):
            self.assertEqual(args.func(args), 1)

    def test_configs_and_fellows_seed_load(self) -> None:
        mvp_cfg = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_mvp.yaml")
        full_cfg = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_full.yaml")
        self.assertEqual(mvp_cfg.scholar_name_zh, "王瑞")
        self.assertEqual(mvp_cfg.max_representative_works, 1)
        self.assertEqual(mvp_cfg.max_citing_per_work, 8)
        self.assertEqual(len(mvp_cfg.ecosystem_targets), 0)
        self.assertEqual(full_cfg.max_representative_works, 4)
        self.assertEqual(len(full_cfg.pinned_works), 4)
        self.assertEqual(len(full_cfg.ecosystem_targets), 7)

        fellows = json.loads((REPO_ROOT / "data" / "fellows_snapshot_seed.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(fellows["scholars"]), 20)

    def test_ecosystem_fixture_audit_seed_and_contracts(self) -> None:
        ecosystem = read_json_model(MOCK_DIR / "ecosystem_impact.json", EcosystemImpactResult)
        self.assertEqual(len(ecosystem.artifacts), 2)
        self.assertEqual(ecosystem.artifacts[0].platform, "github")
        self.assertEqual(ecosystem.artifacts[1].platform, "huggingface_dataset")

        seed_path = REPO_ROOT / "data" / "final_raw_audit_sample_40.json"
        seed = json.loads(seed_path.read_text(encoding="utf-8"))
        self.assertEqual(seed["sampled_count"], 40)
        samples = seed["samples"]
        self.assertEqual(len(samples), 40)
        per_work: dict[str, int] = {}
        ids: set[str] = set()
        for sample in samples:
            ev = EvidenceRecord.model_validate(sample["evidence_record"])
            CitingCandidate.model_validate(sample["citing_candidate"])
            per_work[ev.target_work_id] = per_work.get(ev.target_work_id, 0) + 1
            ids.add(ev.evidence_id)
        self.assertEqual(per_work, {"W1": 10, "W2": 10, "W3": 10, "W4": 10})
        for spotlight in ("W4-E18", "W4-E04", "W4-E06", "W4-E08", "W3-E07", "W3-E15"):
            self.assertIn(spotlight, ids)

        with self.assertRaises(ValidationError):
            HumanAuditItem(
                evidence_id="W4-E18",
                target_work_id="W4",
                citing_work_id="W4-C18",
                citing_title="Survey",
                system_category=CitationCategory.Method_Extension,
                human_gold_category=CitationCategory.Background_Mention,
                category_match=False,
                error_cause=ErrorCauseCode.None_Match,
                audit_notes="Mismatch without error cause must fail.",
            )

        with self.assertRaises(ValidationError):
            HumanAuditItem(
                evidence_id="W4-E18",
                target_work_id="W4",
                citing_work_id="W4-C18",
                citing_title="Survey",
                system_category=CitationCategory.Method_Extension,
                human_gold_category=CitationCategory.Background_Mention,
                category_match=True,
                error_cause=ErrorCauseCode.Survey_Exposition_Overreach,
                audit_notes="Wrong category_match flag must fail.",
            )

        items = [
            HumanAuditItem(
                evidence_id=f"W1-E{idx:02d}",
                target_work_id="W1",
                citing_work_id=f"W1-C{idx:02d}",
                citing_title=f"Paper {idx}",
                system_category=CitationCategory.Background_Mention,
                human_gold_category=(
                    CitationCategory.Method_Extension if idx == 1 else CitationCategory.Background_Mention
                ),
                category_match=(idx != 1),
                error_cause=(
                    ErrorCauseCode.Implicit_Contrast_Or_Context_Gap if idx == 1 else ErrorCauseCode.None_Match
                ),
                audit_notes="Verified audit item.",
            )
            for idx in range(1, 36)
        ]
        diff = HumanAuditDiffResult(
            sampled_count=35,
            exact_category_matches=34,
            exact_accuracy=round(34 / 35, 4),
            self_or_coauthor_count=0,
            items=items,
        )
        self.assertEqual(diff.sampled_count, 35)

        ablation = AblationBenchmarkResult(
            benchmark_sample_size=40,
            systems=[
                AblationSystemMetrics(
                    system_id=sid,
                    system_label_zh=sid,
                    evaluated_count=40,
                    accuracy_7class=0.8,
                    macro_f1_7class=0.75,
                    positive_precision=0.8,
                    positive_recall=0.75,
                    positive_f1=0.77,
                    resource_separation_f1=0.8,
                    verbatim_quote_grounding_rate=1.0,
                    hallucinated_or_unverified_rate=0.0,
                    prestige_verification_accuracy=0.95,
                    restraint_compliance_rate=1.0,
                )
                for sid in ("direct_llm_qa", "s2_snippet_only", "citeprobe_full")
            ],
            key_findings=["Full system outperforms baselines."],
        )
        self.assertEqual(len(ablation.systems), 3)

    def test_mvp_mock_fixtures_and_corpus_store(self) -> None:
        works = read_json_model(MOCK_DIR / "representative_works.json", WorkSelectionResult)
        pool = read_json_model(MOCK_DIR / "citing_candidates.json", CandidatePoolResult)
        corpus = read_json_model(MOCK_DIR / "parsed_citations.json", ParsedCorpusResult)
        traces = read_jsonl_models(MOCK_DIR / "part_a_traces.jsonl", DecisionTraceEvent)

        self.assertEqual(len(works.representative_works), 1)
        self.assertEqual(len(pool.candidates), 6)
        self.assertEqual(len(corpus.documents), 6)
        self.assertEqual(len(traces), 2)

        store = CorpusStore(corpus)
        expanded = store.expand_context("W1-C02", para_idx=1, window=2)
        self.assertEqual([p.para_idx for p in expanded], [0, 1, 2, 3])

        exp_sections = store.search_sections("W1-C02", ["adaptation", "results"])
        self.assertEqual(len(exp_sections), 2)

        self.assertTrue(
            store.verify_substring(
                "W1-C01",
                "directly adopt the SumCoT four-element extraction   pipeline proposed by Wang et al. (2023)",
            )
        )
        self.assertFalse(store.verify_substring("W1-C01", "this fabricated quote does not exist"))
        self.assertFalse(store.verify_substring("W1-C06", "anything"))

    def test_r1_forward_citation_validator(self) -> None:
        with self.assertRaises(ValidationError):
            CitingCandidate(
                citing_work_id="W1-BAD",
                target_work_id="W1",
                target_work_year=2023,
                canonical_title="Old Reference Paper",
                year=2019,
                merged_versions=[VersionRef(source="acl")],
                authors=[CitingAuthorRaw(name="John Doe", author_position=1)],
            )

    def test_r3_coauthor_restraint_validator(self) -> None:
        with self.assertRaises(ValidationError):
            NotableAuthor(
                name="Mirella Lapata",
                author_role=AuthorRole.last,
                honor_title="ACL Fellow",
                verification_source_type="static_fellow_snapshot",
                verification_url="https://www.aclweb.org/aclwiki/ACL_Fellows",
                verification_snippet="Listed on ACL Fellows.",
                team_phrasing_required=False,
            )

        with self.assertRaises(ValidationError):
            NotableAuthor(
                name="Mirella Lapata",
                author_role=AuthorRole.sole,
                honor_title="ACL Fellow",
                verification_source_type="static_fellow_snapshot",
                verification_url="not-a-valid-url",
                verification_snippet="Listed on ACL Fellows.",
                team_phrasing_required=False,
            )

    def test_r2_and_r4_evidence_record_validators(self) -> None:
        base_kwargs = {
            "evidence_id": "W1-E01",
            "target_work_id": "W1",
            "citing_work_id": "W1-C03",
            "citing_title": "Sample",
            "citing_year": 2024,
            "merged_versions": [VersionRef(source="acl")],
            "version_read": VersionReadInfo(
                source_tier="L2_acl_pdf",
                parser_engine="pymupdf",
                read_url="https://aclanthology.org/sample.pdf",
                version_label="ACL PDF",
            ),
            "decision_rationale": "仅复用测试集，未采用原方法。",
        }
        # R2: Resource_Reuse_Only cannot be marked included_in_positive_impact=True
        with self.assertRaises(ValidationError):
            EvidenceRecord(
                **base_kwargs,
                verification_status=VerificationStatus.Verified_FullText,
                citation_category=CitationCategory.Resource_Reuse_Only,
                included_in_positive_impact=True,
            )

        # R4: Unverified_No_FullText must pair with Unknown_No_FullText
        with self.assertRaises(ValidationError):
            EvidenceRecord(
                **base_kwargs,
                verification_status=VerificationStatus.Unverified_No_FullText,
                citation_category=CitationCategory.Background_Mention,
                included_in_positive_impact=False,
            )

        # Valid Unknown_No_FullText record succeeds
        valid_unknown = EvidenceRecord(
            **base_kwargs,
            verification_status=VerificationStatus.Unverified_No_FullText,
            citation_category=CitationCategory.Unknown_No_FullText,
            included_in_positive_impact=False,
        )
        self.assertFalse(valid_unknown.included_in_positive_impact)

    def test_funnel_and_coverage_conservation(self) -> None:
        with self.assertRaises(ValidationError):
            WorkFunnelInit(
                target_work_id="W1",
                raw_citation_records=100,
                deduplicated_total=80,
                selected_for_fulltext=10,
                skipped_by_budget=60,
            )

        good = WorkCoverageBreakdown(
            target_work_id="W1",
            raw_citation_records=148,
            deduplicated_total=120,
            selected_for_fulltext=6,
            skipped_by_budget=114,
            positive_impact_count=2,
            method_adoption_count=1,
            method_extension_count=1,
            positive_eval_only_count=0,
            resource_reuse_only_count=1,
            background_filtered_count=1,
            negative_filtered_count=1,
            unknown_no_fulltext_count=1,
        )
        good.validate_conservation()

        with self.assertRaises(ValidationError):
            WorkCoverageBreakdown(
                target_work_id="W1",
                raw_citation_records=148,
                deduplicated_total=120,
                selected_for_fulltext=6,
                skipped_by_budget=114,
                positive_impact_count=3,  # Mismatch: 1+1+0 != 3
                method_adoption_count=1,
                method_extension_count=1,
                positive_eval_only_count=0,
                resource_reuse_only_count=1,
                background_filtered_count=1,
                negative_filtered_count=1,
                unknown_no_fulltext_count=0,
            )

    def test_extract_json_object_strips_think_and_fences(self) -> None:
        raw = """<think>
Let me inspect the citation carefully. It only uses the test split.
</think>
```json
{"category": "Resource_Reuse_Only", "is_ambiguous": false}
```"""
        parsed = extract_json_object(raw)
        self.assertEqual(parsed["category"], "Resource_Reuse_Only")
        self.assertFalse(parsed["is_ambiguous"])

    def test_sqlite_cache_and_replay_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_cache.sqlite3"
            cache = SQLiteCache(db_path=db_path, replay_only=False)
            key = SQLiteCache.make_key({"q": "wang rui"})
            cache.set("dblp", key, {"pid": "162/0530-15"})
            self.assertEqual(cache.get("dblp", key), {"pid": "162/0530-15"})

            replay_cache = SQLiteCache(db_path=db_path, replay_only=True)
            self.assertEqual(replay_cache.get("dblp", key), {"pid": "162/0530-15"})
            with self.assertRaises(CacheMissInReplayError):
                replay_cache.get("dblp", "nonexistent_key")

    def test_release_contracts_smoke_config_and_cli(self) -> None:
        # 1. Backward compatibility of RepresentativeWork.first_author_surname
        mock_selection = read_json_model(MOCK_DIR / "representative_works.json", WorkSelectionResult)
        self.assertEqual(mock_selection.representative_works[0].first_author_surname, "")

        smoke_work = RepresentativeWork(
            work_id="W1",
            title="LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations",
            year=2021,
            venue="ACL 2021",
            doi="10.18653/v1/2021.acl-long.198",
            arxiv_id="2106.01093",
            selection_rationale="Cross-scholar generalization smoke test.",
            core_method_anchors=["LGESQL", "line graph enhanced text-to-SQL"],
            resource_anchors=["LGESQL codebase"],
            first_author_surname="cao",
        )
        self.assertEqual(smoke_work.first_author_surname, "cao")

        # 2. ReleaseCheckItem & ReleaseCheckResult serialization and validation
        with self.assertRaises(ValidationError):
            ReleaseCheckItem(
                check_id="CHK-BAD",
                category="unknown_category",  # type: ignore[arg-type]
                passed=True,
                detail="Invalid category must fail.",
            )

        check_result = ReleaseCheckResult(
            passed=True,
            checked_at="2026-12-14T00:00:00+00:00",
            target_runs=["runs/final_raw", "runs/chen_lu_smoke_raw"],
            checks=[
                ReleaseCheckItem(
                    check_id="SEC-01",
                    category="security",
                    passed=True,
                    detail="未检出密钥或私有路径残留。",
                    checked_paths=["configs/chen_lu_smoke.yaml"],
                ),
                ReleaseCheckItem(
                    check_id="CON-01",
                    category="conservation",
                    passed=True,
                    detail="漏斗计数与引句回查全部守恒。",
                ),
                ReleaseCheckItem(
                    check_id="DEL-01",
                    category="deliverable",
                    passed=True,
                    detail="调研报告与结构化证据表齐全。",
                ),
                ReleaseCheckItem(
                    check_id="REP-01",
                    category="reproducibility",
                    passed=True,
                    detail="本地缓存就绪。",
                ),
            ],
            blocking_failures=[],
            summary="封版自检通过：共 4 项检查全部合格。",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = Path(tmpdir) / "release_check_report.json"
            write_json_model(report_path, check_result)
            loaded = read_json_model(report_path, ReleaseCheckResult)
            self.assertTrue(loaded.passed)
            self.assertEqual(len(loaded.checks), 4)
            self.assertEqual(loaded.checks[0].category, "security")

        # 3. Load and validate configs/chen_lu_smoke.yaml
        smoke_cfg = load_scholar_config(REPO_ROOT / "configs" / "chen_lu_smoke.yaml")
        self.assertEqual(smoke_cfg.mode, "mvp")
        self.assertEqual(smoke_cfg.scholar_name_zh, "陈露")
        self.assertEqual(smoke_cfg.scholar_name_en, "Lu Chen")
        self.assertEqual(smoke_cfg.disambiguation_ids.dblp_pid, "69/157-2")
        self.assertEqual(smoke_cfg.disambiguation_ids.orcid, "0000-0001-8687-4806")
        self.assertEqual(smoke_cfg.max_representative_works, 1)
        self.assertEqual(smoke_cfg.max_citing_per_work, 8)
        self.assertEqual(smoke_cfg.api_budget.max_http_requests, 180)
        self.assertEqual(len(smoke_cfg.pinned_works), 1)
        self.assertEqual(smoke_cfg.pinned_works[0].doi, "10.18653/v1/2021.acl-long.198")
        self.assertEqual(len(smoke_cfg.ecosystem_targets), 0)
        self.assertIn("Kai Yu", smoke_cfg.core_coauthors)
        self.assertIn("Ruisheng Cao", smoke_cfg.core_coauthors)

        # 4. CLI check-release parser defaults, frozen-dir protection, and lazy dispatch signature
        parser = build_parser()
        default_args = parser.parse_args(["check-release"])
        self.assertEqual(Path(default_args.config), REPO_ROOT / "configs" / "wang_rui_full.yaml")
        self.assertEqual(Path(default_args.run_dir), REPO_ROOT / "runs" / "final_raw")
        self.assertEqual(Path(default_args.smoke_config), REPO_ROOT / "configs" / "chen_lu_smoke.yaml")
        self.assertEqual(default_args.smoke_run_dir, "")
        self.assertEqual(Path(default_args.out_dir), REPO_ROOT / "runs" / "stage4_release_check_raw")
        self.assertFalse(default_args.verify_replay)

        frozen_args = parser.parse_args(["check-release", "--out-dir", str(REPO_ROOT / "runs" / "final_raw")])
        with self.assertRaises(ValueError):
            cmd_check_release(frozen_args)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "release_out"
            cache_db = Path(tmpdir) / "cache.sqlite3"
            custom_args = parser.parse_args(
                [
                    "check-release",
                    "--smoke-run-dir",
                    str(REPO_ROOT / "runs" / "chen_lu_smoke_raw"),
                    "--out-dir",
                    str(out_dir),
                    "--cache-db",
                    str(cache_db),
                    "--selection-from",
                    "main.json",
                    "--smoke-selection-from",
                    "second.json",
                    "--verify-replay",
                ]
            )
            captured: dict[str, object] = {}

            def fake_release_check(**kwargs):
                captured.update(kwargs)
                out_path = kwargs["out_dir"] / "release_check_report.json"
                write_json_model(out_path, check_result)
                return {"release_check_report": out_path}

            fake_module = unittest.mock.MagicMock(run_release_check=fake_release_check)
            with patch.dict("sys.modules", {"citeprobe.evaluation.release_checker": fake_module}):
                exit_code = cmd_check_release(custom_args)

            self.assertEqual(exit_code, 0)
            self.assertEqual(captured["repo_root"], REPO_ROOT)
            self.assertEqual(captured["run_dir"], REPO_ROOT / "runs" / "final_raw")
            self.assertEqual(captured["out_dir"], out_dir)
            self.assertEqual(captured["smoke_run_dir"], REPO_ROOT / "runs" / "chen_lu_smoke_raw")
            self.assertTrue(captured["verify_replay"])
            self.assertEqual(captured["smoke_config"].scholar_name_en, "Lu Chen")
            self.assertEqual(captured["cache"], cache_db)
            self.assertEqual(captured["selection_from"], Path("main.json"))
            self.assertEqual(captured["smoke_selection_from"], Path("second.json"))
            self.assertFalse(cache_db.exists())


class TestLLMClient(unittest.TestCase):
    base_url = "https://models.sjtu.edu.cn/api/v1"
    messages = [{"role": "user", "content": "Summarize this citation."}]

    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ))
        for name in tuple(os.environ):
            if name.startswith("LLM_"):
                del os.environ[name]
        self.enterContext(patch("citeprobe.infra.llm.load_dotenv_if_exists"))
        self.http_client = self.enterContext(patch("citeprobe.infra.llm.httpx.Client"))
        self.http = self.http_client.return_value.__enter__.return_value

    def _response(self, status: int = 200, *, headers=None, **message) -> httpx.Response:
        return httpx.Response(
            status,
            request=httpx.Request("POST", f"{self.base_url}/chat/completions"),
            headers=headers,
            json={"choices": [{"message": message}]},
        )

    def _cache(self) -> SQLiteCache:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return SQLiteCache(directory / "llm.sqlite3")

    def _cache_key(self, llm: LLMClient) -> str:
        return SQLiteCache.make_key(
            {
                "base_url": llm.base_url,
                "model": llm.resolve_model("fast"),
                "messages": self.messages,
                "temperature": 0.1,
                "max_tokens": 2048,
            }
        )

    def test_env_float_defaults_and_valid_values(self) -> None:
        for value in ("", " \t", "invalid", "-1", "nan", "inf", "0", "6.5"):
            with (
                self.subTest(value=value),
                patch.dict(
                    os.environ,
                    {
                        "LLM_TIMEOUT_SEC": value,
                        "LLM_MIN_INTERVAL_SEC": value,
                    },
                ),
            ):
                llm = LLMClient()
                self.assertEqual(llm.timeout_sec, 6.5 if value == "6.5" else 180.0)
                self.assertEqual(llm.min_interval_sec, 6.5 if value == "6.5" else 0.0)
        llm = LLMClient()
        self.assertEqual(llm.resolve_model("fast"), "deepseek-chat")
        self.assertEqual(llm.resolve_model("reason"), "deepseek-chat")

    def test_v3_and_legacy_replay_models(self):
        from citeprobe.cli import _configured_llm
        from citeprobe.contracts import load_scholar_config
        from citeprobe.evaluation.release_checker import _ReplayLLM

        cache = SQLiteCache(self._cache().db_path, replay_only=True)
        for name, expected in (("wang_rui_full", "deepseek-reasoner"), ("chen_lu_auto", "deepseek-chat")):
            config = load_scholar_config(REPO_ROOT / "configs" / (name + ".yaml"))
            self.assertEqual(_configured_llm(config, cache).reason_model, expected)
            self.assertEqual(_ReplayLLM(cache, legacy=config.legacy_frozen_replay).reason_model, expected)
            with patch.dict(os.environ, {"LLM_REASON_MODEL": "custom"}):
                self.assertEqual(_configured_llm(config, cache).reason_model, "custom")

    def test_reasoning_without_content_retries_and_is_never_cached(self) -> None:
        cache = self._cache()
        for content in ("", None, " \n"):
            with self.subTest(content=content):
                llm = LLMClient(api_key="test-key", cache=cache)
                self.http.post.reset_mock()
                self.http.post.return_value = self._response(
                    content=content,
                    reasoning_content="internal thought",
                    reasoning="other internal thought",
                )
                with self.assertRaisesRegex(RuntimeError, "LLM returned empty content after retries"):
                    llm.chat(self.messages)
                self.assertEqual(self.http.post.call_count, 3)
                self.assertEqual(llm.calls_used, 3)
                self.assertIsNone(cache.get("llm_chat", self._cache_key(llm)))

    def test_empty_replay_entry_fails_before_http_or_rate_limiter(self) -> None:
        cache = self._cache()
        replay = SQLiteCache(cache.db_path, replay_only=True)
        llm = LLMClient(api_key="test-key", cache=replay)
        key = self._cache_key(llm)
        with patch("citeprobe.infra.cache.RateLimiter.wait") as wait:
            for entry in ({"content": ""}, {"content": None}, None):
                with self.subTest(entry=entry):
                    cache.set("llm_chat", key, entry)
                    with self.assertRaisesRegex(CacheMissInReplayError, "Cached empty LLM response"):
                        llm.chat(self.messages)
        self.http_client.assert_not_called()
        wait.assert_not_called()

    def test_reason_token_floor_is_used_in_payload_and_cache_key(self) -> None:
        cache = self._cache()
        self.http.post.return_value = self._response(content="final answer")
        os.environ["LLM_MIN_INTERVAL_SEC"] = "6.5"
        with patch("citeprobe.infra.cache.RateLimiter.wait") as wait:
            llm = LLMClient(api_key="test-key", cache=cache, max_calls=1)
            self.assertEqual(llm.chat(self.messages, tier="reason", max_tokens=1024), "final answer")
            self.assertEqual(self.http.post.call_args.kwargs["json"]["max_tokens"], 8192)
            self.assertEqual(llm.chat(self.messages, tier="reason", max_tokens=8192), "final answer")
            replay = SQLiteCache(cache.db_path, replay_only=True)
            replay_llm = LLMClient(cache=replay, min_interval_sec=6.5, max_calls=0)
            self.assertEqual(replay_llm.chat(self.messages, tier="reason"), "final answer")
            with self.assertRaises(CacheMissInReplayError):
                replay_llm.chat(self.messages, tier="reason", use_cache=False)
        wait.assert_called_once_with()
        self.http.post.assert_called_once()

    def test_retries_rate_limit_server_and_transport_errors(self) -> None:
        os.environ["LLM_MIN_INTERVAL_SEC"] = "6.5"
        retry_cases = (
            (self._response(429, headers={"Retry-After": "7.5"}), 7.5),
            (self._response(429, headers={"Retry-After": "invalid"}), 6.5),
            (self._response(503), 1.0),
            (httpx.ReadTimeout("test timeout"), 1.0),
            (httpx.ConnectError("test connection error"), 1.0),
        )
        for error, delay in retry_cases:
            with self.subTest(error=error):
                self.http.post.reset_mock()
                self.http.post.side_effect = [error, self._response(content="final answer")]
                with patch("time.sleep") as sleep, patch("citeprobe.infra.cache.RateLimiter.wait") as wait:
                    llm = LLMClient(api_key="test-key", max_calls=1)
                    self.assertEqual(llm.chat(self.messages), "final answer")
                sleep.assert_called_once_with(delay)
                self.assertEqual(wait.call_count, 2)
                self.assertEqual(self.http.post.call_count, 2)
                self.assertEqual(llm.calls_used, 1)

    def test_empty_response_consumes_budget_before_retry(self) -> None:
        llm = LLMClient(api_key="test-key", max_calls=1)
        self.http.post.return_value = self._response(content="")
        with self.assertRaises(BudgetExceededError):
            llm.chat(self.messages)
        self.http.post.assert_called_once()
        self.assertEqual(llm.calls_used, 1)

    def test_http_retries_stop_after_three_attempts(self) -> None:
        llm = LLMClient(api_key="test-key")
        self.http.post.return_value = self._response(502)
        with patch("time.sleep") as sleep, self.assertRaises(httpx.HTTPStatusError):
            llm.chat(self.messages)
        self.assertEqual(self.http.post.call_count, 3)
        self.assertEqual([entry.args for entry in sleep.call_args_list], [(1.0,), (2.0,)])
        self.assertEqual(llm.calls_used, 0)

    def test_proxy_policy_applies_to_ping_and_chat(self) -> None:
        self.http.get.return_value = httpx.Response(
            200,
            request=httpx.Request("GET", f"{self.base_url}/models"),
            json={"data": [{"id": "test-model"}]},
        )
        self.http.post.return_value = self._response(content="final answer")
        cases = (
            (self.base_url, "", False),
            ("https://api.sjtu.edu.cn/v1", "false", False),
            (self.base_url, " YeS ", True),
            ("https://models.sjtu.edu.cn.example.test/v1", "", True),
        )
        for base_url, use_proxy, trust_env in cases:
            with (
                self.subTest(base_url=base_url, use_proxy=use_proxy),
                patch.dict(
                    os.environ,
                    {
                        "LLM_USE_PROXY": use_proxy,
                    },
                ),
            ):
                self.http_client.reset_mock()
                llm = LLMClient(base_url=base_url, api_key="test-key", timeout_sec=17.0)
                self.assertEqual(llm.ping_models(), ["test-model"])
                self.assertEqual(llm.chat(self.messages), "final answer")
                self.assertEqual(self.http_client.call_count, 2)
                for client_call in self.http_client.call_args_list:
                    self.assertEqual(client_call.kwargs, {"timeout": 17.0, "trust_env": trust_env})


if __name__ == "__main__":
    unittest.main()
