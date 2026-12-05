"""Unit tests validating frozen contracts, shared infra, and golden mvp_mock fixtures."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from citeprobe.contracts import (
    AuthorRole,
    CandidatePoolResult,
    CitationCategory,
    CitingAuthorRaw,
    CitingCandidate,
    DecisionTraceEvent,
    EvidenceRecord,
    NotableAuthor,
    ParsedCorpusResult,
    VerificationStatus,
    VersionReadInfo,
    VersionRef,
    WorkCoverageBreakdown,
    WorkFunnelInit,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
)
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import extract_json_object

REPO_ROOT = Path(__file__).resolve().parents[1]
MOCK_DIR = REPO_ROOT / "tests" / "fixtures" / "mvp_mock"


class TestContractsAndInfra(unittest.TestCase):
    def test_configs_and_fellows_seed_load(self) -> None:
        mvp_cfg = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_mvp.yaml")
        full_cfg = load_scholar_config(REPO_ROOT / "configs" / "wang_rui_full.yaml")
        self.assertEqual(mvp_cfg.scholar_name_zh, "王瑞")
        self.assertEqual(mvp_cfg.max_representative_works, 1)
        self.assertEqual(mvp_cfg.max_citing_per_work, 8)
        self.assertEqual(full_cfg.max_representative_works, 4)
        self.assertEqual(len(full_cfg.pinned_works), 4)

        fellows = json.loads((REPO_ROOT / "data" / "fellows_snapshot_seed.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(fellows["scholars"]), 20)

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
        base_kwargs = dict(
            evidence_id="W1-E01",
            target_work_id="W1",
            citing_work_id="W1-C03",
            citing_title="Sample",
            citing_year=2024,
            merged_versions=[VersionRef(source="acl")],
            version_read=VersionReadInfo(
                source_tier="L2_acl_pdf",
                parser_engine="pymupdf",
                read_url="https://aclanthology.org/sample.pdf",
                version_label="ACL PDF",
            ),
            decision_rationale="仅复用测试集，未采用原方法。",
        )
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


if __name__ == "__main__":
    unittest.main()
