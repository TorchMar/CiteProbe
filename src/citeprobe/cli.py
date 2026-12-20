"""Unified CLI entrypoint for CiteProbe."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

from citeprobe.contracts import (
    AblationBenchmarkResult,
    ApiBudget,
    CandidatePoolResult,
    CitingCandidate,
    DecisionTraceEvent,
    DisambiguationIds,
    EcosystemImpactResult,
    EvidenceRecord,
    HumanAuditDiffResult,
    ParsedCorpusResult,
    ReleaseCheckResult,
    ScholarConfig,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient, load_dotenv_if_exists
from citeprobe.retrieval.pipeline import run_part_a


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def cmd_check_env(_args: argparse.Namespace) -> int:
    print("=== CiteProbe Environment Check ===")
    deps = ["pydantic", "yaml", "httpx", "bs4", "fitz", "jinja2", "markupsafe"]
    all_ok = True
    for mod in deps:
        try:
            __import__(mod)
            print(f"[OK] Python package: {mod}")
        except ImportError:
            print(f"[MISSING] Python package: {mod}")
            all_ok = False

    load_dotenv_if_exists()
    cache = SQLiteCache()
    cache.set("env_check", "ping", {"ok": True})
    assert cache.get("env_check", "ping") == {"ok": True}
    print(f"[OK] SQLite cache writable: {cache.db_path}")

    llm = LLMClient(cache=cache)
    print(f"[INFO] LLM_BASE_URL     = {llm.base_url}")
    print(f"[INFO] LLM_FAST_MODEL   = {llm.fast_model}")
    print(f"[INFO] LLM_REASON_MODEL = {llm.reason_model}")
    if not llm.api_key or llm.api_key == "your_zhiyuan_api_key_here":
        print("[WARN] LLM_API_KEY 未配置，请先复制 .env.example 为 .env 并填入致远一号密钥。")
        return 1

    try:
        models = llm.ping_models()
        print(f"[OK] Connected to LLM endpoint. Available models ({len(models)}):")
        for mid in models[:20]:
            print(f"     - {mid}")
        if llm.fast_model not in models:
            print(f"[WARN] LLM_FAST_MODEL={llm.fast_model!r} 不在上述列表中，请在 .env 中核对模型 ID。")
        if llm.reason_model not in models:
            print(f"[WARN] LLM_REASON_MODEL={llm.reason_model!r} 不在上述列表中，请在 .env 中核对模型 ID。")
    except Exception as exc:
        print(f"[FAIL] 无法连接大模型接口（致远一号需连接校园网或 SJTU VPN）：{exc}")
        return 1

    return 0 if all_ok else 1


def cmd_verify_fixtures(args: argparse.Namespace) -> int:
    root = _repo_root()
    print("=== CiteProbe Contract & Fixture Verification ===")
    for cfg_name in (
        "wang_rui_mvp.yaml",
        "wang_rui_full.yaml",
        "chen_lu_smoke.yaml",
        "wang_rui_auto.yaml",
        "chen_lu_auto.yaml",
    ):
        cfg_path = root / "configs" / cfg_name
        if not cfg_path.is_file():
            print(f"[ERROR] Missing config: {cfg_path}", file=sys.stderr)
            return 1
        cfg = load_scholar_config(cfg_path)
        mode_tag = "pinned" if cfg.pinned_works else "autonomous"
        print(
            f"[OK] Config {cfg_name}: {cfg.scholar_name_zh} ({cfg.mode}/{mode_tag}), "
            f"works={cfg.max_representative_works}, citing_per_work={cfg.max_citing_per_work}"
        )

    fellows_path = root / "data" / "fellows_snapshot_seed.json"
    fellows_data = json.loads(fellows_path.read_text(encoding="utf-8"))
    scholars = fellows_data.get("scholars", [])
    assert len(scholars) >= 20, f"Expected >= 20 seed fellows, got {len(scholars)}"
    print(f"[OK] Fellows snapshot seed: {len(scholars)} entries")

    mock_dir = root / "tests" / "fixtures" / "mvp_mock"
    works = read_json_model(mock_dir / "representative_works.json", WorkSelectionResult)
    pool = read_json_model(mock_dir / "citing_candidates.json", CandidatePoolResult)
    corpus = read_json_model(mock_dir / "parsed_citations.json", ParsedCorpusResult)
    traces = read_jsonl_models(mock_dir / "part_a_traces.jsonl", DecisionTraceEvent)
    ecosystem = read_json_model(mock_dir / "ecosystem_impact.json", EcosystemImpactResult)
    store = CorpusStore(corpus)
    expanded = store.expand_context("W1-C02", para_idx=1, window=2)
    assert len(expanded) >= 3, "Expected expanded context paragraphs for W1-C02"
    print(
        f"[OK] Golden mvp_mock verified: works={len(works.representative_works)}, "
        f"candidates={len(pool.candidates)}, parsed_docs={len(corpus.documents)}, "
        f"part_a_traces={len(traces)}, ecosystem_artifacts={len(ecosystem.artifacts)}, "
        f"expand_context_sample={len(expanded)} paras"
    )

    audit_seed_path = root / "data" / "final_raw_audit_sample_40.json"
    audit_seed = json.loads(audit_seed_path.read_text(encoding="utf-8"))
    samples = audit_seed.get("samples", [])
    assert audit_seed.get("sampled_count") == 40 and len(samples) == 40, (
        f"Expected 40 stratified audit samples, got {len(samples)}"
    )
    for sample in samples:
        EvidenceRecord.model_validate(sample["evidence_record"])
        CitingCandidate.model_validate(sample["citing_candidate"])
    print(f"[OK] Frozen audit seed verified: {len(samples)} samples across W1-W4")
    if args.show_prompt:
        from citeprobe.verification.verification_agent import _build_classify_messages, _slices_text

        doc = store.get_doc("W1-C01")
        work = next(w for w in works.representative_works if w.work_id == doc.target_work_id)
        candidate = next(c for c in pool.candidates if c.citing_work_id == doc.citing_work_id)
        messages = _build_classify_messages(work, candidate, _slices_text(doc.initial_slices))
        print(json.dumps(messages, ensure_ascii=False))
    return 0


def _ensure_writable_run_dir(target_dir: Path, root: Path) -> None:
    if target_dir.is_symlink() or any(
        target_dir.resolve().is_relative_to((root / "runs" / baseline).resolve())
        for baseline in ("final_raw", "mvp_stage1_raw")
    ):
        raise ValueError(f"Refusing to overwrite frozen baseline directory or symlink: {target_dir}")


def _copy_ablation_results(source: Path, run_dir: Path, scholar_name_en: str) -> None:
    pending = {}
    for filename, model in (
        ("human_audit_diff.json", HumanAuditDiffResult),
        ("ablation_metrics.json", AblationBenchmarkResult),
    ):
        path, target = source / filename, run_dir / filename
        if target.is_symlink() or path.is_symlink():
            raise ValueError(f"Refusing symlink for ablation artifact: {filename}")
        if target.exists() or not path.is_file():
            continue
        content = path.read_bytes()
        raw = json.loads(content)
        model.model_validate(raw)
        if raw.get("scholar_name_en") != scholar_name_en:
            raise ValueError(f"Missing or mismatched scholar_name_en in {path}")
        pending[target] = content
    if pending:
        run_dir.mkdir(parents=True, exist_ok=True)
        for target, content in pending.items():
            with target.open("xb") as output:
                output.write(content)


def _configured_llm(config: ScholarConfig, cache: SQLiteCache) -> LLMClient:
    legacy = cache.replay_only and config.legacy_frozen_replay
    return LLMClient(
        cache=cache,
        max_calls=config.api_budget.max_llm_calls,
        reason_model=os.getenv("LLM_REASON_MODEL", "deepseek-reasoner") if legacy else None,
    )


def _execute_pipeline(
    config: ScholarConfig,
    args: argparse.Namespace,
    run_dir: Path,
) -> int:
    load_dotenv_if_exists()
    cache = SQLiteCache(db_path=args.cache_db, replay_only=args.replay_from_cache)
    llm = _configured_llm(config, cache)
    fellows_path = Path(args.fellows_snapshot)

    if args.part in ("all", "a"):
        part_a_dir = run_dir / "part_a"
        part_a_paths = run_part_a(
            config=config,
            out_dir=part_a_dir,
            cache=cache,
            llm=llm,
            selection_from=getattr(args, "selection_from", None),
        )
        print(f"[OK] Part A completed -> {part_a_dir}")
        for name, p in part_a_paths.items():
            print(f"     - {name}: {p}")
    else:
        part_a_dir = Path(args.from_dir)

    if args.part in ("all", "b"):
        from citeprobe.verification.pipeline import run_part_b

        part_b_paths = run_part_b(
            config=config,
            part_a_dir=part_a_dir,
            out_dir=run_dir,
            fellows_snapshot_path=fellows_path,
            cache=cache,
            llm=llm,
        )
        print(f"[OK] Part B completed -> {run_dir}")
        for name, p in part_b_paths.items():
            print(f"     - {name}: {p}")
    return 0


def _parse_year_span(raw: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{4})\s*[-:,/]\s*(\d{4})\s*", raw or "")
    if not match:
        raise ValueError(f"Invalid --years format {raw!r}; expected START-END such as 2018-2026.")
    start, end = int(match.group(1)), int(match.group(2))
    if start > end:
        raise ValueError(f"Invalid --years range: start {start} > end {end}.")
    return (start, end)


def build_scholar_config_from_survey_args(args: argparse.Namespace) -> ScholarConfig:
    affiliations = [
        item.strip()
        for entry in (args.affiliation or [])
        for item in re.split(r"[;；]", entry)
        if item.strip()
    ]
    coauthors = [
        item.strip()
        for entry in (args.coauthor or [])
        for item in re.split(r"[,;，；]", entry)
        if item.strip()
    ]
    year_range = _parse_year_span(args.years)
    works = int(args.works)
    citing = int(args.citing_per_work)
    max_llm = int(args.max_llm_calls) if args.max_llm_calls else max(60, works * citing * 4 + 24)
    max_http = int(args.max_http_requests) if args.max_http_requests else max(180, works * citing * 16 + 100)
    name_en = args.name_en.strip()
    name_zh = (args.name_zh or "").strip() or name_en
    return ScholarConfig(
        mode="full" if works > 1 else "mvp",
        scholar_name_zh=name_zh,
        scholar_name_en=name_en,
        affiliation_history=affiliations,
        disambiguation_ids=DisambiguationIds(
            dblp_pid=(args.dblp_pid or "").strip(),
            orcid=(args.orcid or "").strip(),
            google_scholar_id=(args.gscholar_id or "").strip(),
            homepage_url=(args.homepage or "").strip(),
        ),
        core_coauthors=coauthors,
        year_range=year_range,
        max_representative_works=works,
        max_citing_per_work=citing,
        api_budget=ApiBudget(max_llm_calls=max_llm, max_http_requests=max_http),
        focus_questions=[q.strip() for q in (args.focus or []) if q.strip()],
        watchlist_scholars=[w.strip() for w in (args.watchlist or []) if w.strip()],
        pinned_works=[],
        ecosystem_targets=[],
        legacy_frozen_replay=False,
    )


def cmd_run(args: argparse.Namespace) -> int:
    run_id = args.run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.out_root) / f"{run_id}_raw"
    _ensure_writable_run_dir(run_dir, _repo_root())
    if args.part in ("all", "a"):
        _ensure_writable_run_dir(run_dir / "part_a", _repo_root())
    elif not args.from_dir:
        print("[ERROR] --part b requires --from-dir pointing to Part A outputs or tests/fixtures/mvp_mock.")
        return 2
    config = load_scholar_config(args.config)
    if args.part in ("all", "b") and args.ablation_dir:
        _copy_ablation_results(Path(args.ablation_dir), run_dir, config.scholar_name_en)
    return _execute_pipeline(config, args, run_dir)


def cmd_survey(args: argparse.Namespace) -> int:
    config = build_scholar_config_from_survey_args(args)
    slug = re.sub(r"[^a-z0-9]+", "_", config.scholar_name_en.lower()).strip("_") or "scholar"
    run_id = args.run_id or f"auto_{slug}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    run_dir = Path(args.out_root) / f"{run_id}_raw"
    _ensure_writable_run_dir(run_dir, _repo_root())
    if args.part in ("all", "a"):
        _ensure_writable_run_dir(run_dir / "part_a", _repo_root())
    elif not args.from_dir:
        print("[ERROR] --part b requires --from-dir pointing to Part A outputs.")
        return 2
    run_dir.mkdir(parents=True, exist_ok=True)
    cfg_payload = config.model_dump(mode="json")
    cfg_payload["year_range"] = list(config.year_range)
    (run_dir / "survey_input_config.yaml").write_text(
        yaml.safe_dump(cfg_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return _execute_pipeline(config, args, run_dir)


def cmd_audit_ablation(args: argparse.Namespace) -> int:
    try:
        from citeprobe.evaluation.ablation_benchmark import run_audit_and_ablation
    except ImportError as exc:
        print(f"[ERROR] Unable to load the audit and ablation module: {exc}")
        return 2

    load_dotenv_if_exists()
    config = load_scholar_config(args.config)
    cache = SQLiteCache(db_path=args.cache_db, replay_only=args.replay_from_cache)
    llm = _configured_llm(config, cache)
    out_dir = Path(args.out_dir)
    paths = run_audit_and_ablation(
        config=config,
        sample_seed_path=Path(args.sample_seed),
        frozen_run_dir=Path(args.frozen_run_dir),
        out_dir=out_dir,
        cache=cache,
        llm=llm,
    )
    print(f"[OK] Audit & ablation completed -> {out_dir}")
    for name, p in paths.items():
        print(f"     - {name}: {p}")
    return 0


def cmd_check_release(args: argparse.Namespace) -> int:
    root = _repo_root()
    out_dir = Path(args.out_dir)
    _ensure_writable_run_dir(out_dir, root)
    from citeprobe.evaluation.release_checker import run_release_check

    cfg = load_scholar_config(args.config)
    smoke_run_dir = Path(args.smoke_run_dir) if args.smoke_run_dir else None
    smoke_cfg = load_scholar_config(args.smoke_config) if smoke_run_dir and args.smoke_config else None
    paths = run_release_check(
        repo_root=root,
        config=cfg,
        run_dir=Path(args.run_dir),
        out_dir=out_dir,
        cache=Path(args.cache_db),
        final_delivery=args.final,
        smoke_cache_db=args.smoke_cache_db,
        selection_from=args.selection_from,
        smoke_selection_from=args.smoke_selection_from,
        smoke_config=smoke_cfg,
        smoke_run_dir=smoke_run_dir,
        verify_replay=bool(args.verify_replay),
    )
    print(f"Release check -> {out_dir}")
    for name, p in paths.items():
        print(f"     - {name}: {p}")
    report = read_json_model(paths["release_check_report"], ReleaseCheckResult)
    print(report.summary)
    return 0 if report.passed else 1


def add_release_arguments(p_release: argparse.ArgumentParser, *, require_output: bool = False) -> None:
    root = _repo_root()
    p_release.add_argument(
        "--config",
        default=str(root / "configs" / "wang_rui_full.yaml"),
        help="Path to primary scholar YAML config (default: configs/wang_rui_full.yaml).",
    )
    p_release.add_argument(
        "--run-dir",
        default=str(root / "runs" / "final_raw"),
        help="Read-only path to primary frozen run outputs (default: runs/final_raw).",
    )
    p_release.add_argument(
        "--smoke-config",
        default=str(root / "configs" / "chen_lu_smoke.yaml"),
        help="Path to cross-scholar smoke test YAML config (default: configs/chen_lu_smoke.yaml).",
    )
    p_release.add_argument(
        "--smoke-run-dir",
        default="",
        help="Optional read-only path to cross-scholar smoke run outputs.",
    )
    p_release.add_argument(
        "--out-dir",
        required=require_output,
        default=str(root / "runs" / "stage4_release_check_raw"),
        help="Output directory for release_check_report.json and release_check_summary.md.",
    )
    p_release.add_argument(
        "--cache-db",
        default=str(root / ".cache" / "citeprobe_cache.sqlite3"),
        help="SQLite cache path.",
    )
    p_release.add_argument(
        "--verify-replay",
        action="store_true",
        help="Also verify zero-network offline replay consistency against SQLite cache.",
    )
    p_release.add_argument(
        "--final", action="store_true", help="Require both runs and offline replay for final delivery."
    )
    p_release.add_argument(
        "--selection-from", type=Path, help="Archived selection for the main fixed-work replay."
    )
    p_release.add_argument(
        "--smoke-selection-from", type=Path, help="Archived selection for the second fixed-work replay."
    )
    p_release.add_argument("--smoke-cache-db", type=Path, help="Optional separate cache for the smoke run.")


def build_parser() -> argparse.ArgumentParser:
    root = _repo_root()
    parser = argparse.ArgumentParser(
        prog="citeprobe",
        description="CiteProbe: Evidence-driven scholar citation impact verification agent.",
    )
    from citeprobe.reproduction import register

    sub = parser.add_subparsers(dest="command", required=True)
    register(sub)

    p_env = sub.add_parser(
        "check-env", help="Verify Python deps, SQLite cache, and Zhiyuan-1 LLM connectivity."
    )
    p_env.set_defaults(func=cmd_check_env)

    p_fix = sub.add_parser(
        "verify-fixtures", help="Validate YAML configs, fellows seed, and golden mvp_mock."
    )
    p_fix.add_argument(
        "--show-prompt",
        action="store_true",
        help="Print the current first-pass classifier messages for mock W1-C01 as JSON on the last line.",
    )
    p_fix.set_defaults(func=cmd_verify_fixtures)

    p_run = sub.add_parser("run", help="Run Part A, Part B, or the full end-to-end CiteProbe pipeline.")
    p_run.add_argument(
        "--config", required=True, help="Path to scholar YAML config (e.g., configs/wang_rui_mvp.yaml)."
    )
    p_run.add_argument(
        "--part", choices=["all", "a", "b"], default="all", help="Which pipeline stage to execute."
    )
    p_run.add_argument(
        "--from-dir", default="", help="Input directory for --part b (e.g., tests/fixtures/mvp_mock)."
    )
    p_run.add_argument(
        "--ablation-dir", default="", help="Optional audit-ablation results for --part b or all."
    )
    p_run.add_argument("--run-id", default="", help="Optional run identifier for runs/<run_id>_raw.")
    p_run.add_argument(
        "--out-root", default=str(root / "runs"), help="Root directory for frozen raw run outputs."
    )
    p_run.add_argument(
        "--selection-from",
        type=Path,
        help="Fixed-work control: reuse archived representative_works.json with autonomous sampling.",
    )
    p_run.add_argument(
        "--cache-db", default=str(root / ".cache" / "citeprobe_cache.sqlite3"), help="SQLite cache path."
    )
    p_run.add_argument(
        "--fellows-snapshot",
        default=str(root / "data" / "fellows_snapshot_seed.json"),
        help="Path to static high-prestige scholar snapshot JSON.",
    )
    p_run.add_argument(
        "--replay-from-cache",
        action="store_true",
        help="Offline replay mode: serve all HTTP/LLM calls strictly from local SQLite cache.",
    )
    p_run.set_defaults(func=cmd_run)

    p_survey = sub.add_parser(
        "survey",
        help="Run an autonomous zero-pinned-works scholar impact survey directly from scholar clues and scope.",
    )
    p_survey.add_argument("--name-en", required=True, help="Scholar English name (e.g., 'Lu Chen').")
    p_survey.add_argument(
        "--name-zh", default="", help="Optional scholar Chinese name (defaults to --name-en)."
    )
    p_survey.add_argument(
        "--affiliation",
        action="append",
        required=True,
        help="Institution or lab clue (repeatable or semicolon-separated).",
    )
    p_survey.add_argument("--orcid", default="", help="Optional ORCID clue (e.g., 0000-0001-8687-4806).")
    p_survey.add_argument("--homepage", default="", help="Optional scholar or lab homepage URL.")
    p_survey.add_argument("--dblp-pid", default="", help="Optional DBLP PID (auto-discovered if omitted).")
    p_survey.add_argument("--gscholar-id", default="", help="Optional Google Scholar ID.")
    p_survey.add_argument(
        "--coauthor", action="append", default=[], help="Optional core co-author clue (repeatable)."
    )
    p_survey.add_argument(
        "--years", default="2016-2026", help="Survey year range START-END (default: 2016-2026)."
    )
    p_survey.add_argument(
        "--works", type=int, default=3, help="Max representative works to auto-select (default: 3)."
    )
    p_survey.add_argument(
        "--citing-per-work",
        type=int,
        default=6,
        help="Average citing budget per work. Autonomous allocation caps each work at 1.5 times this budget (default: 6).",
    )
    p_survey.add_argument(
        "--focus", action="append", default=[], help="Optional survey focus question (repeatable)."
    )
    p_survey.add_argument(
        "--watchlist", action="append", default=[], help="Optional watchlist scholar (repeatable)."
    )
    p_survey.add_argument("--max-llm-calls", type=int, default=0, help="Optional LLM call budget override.")
    p_survey.add_argument(
        "--max-http-requests", type=int, default=0, help="Optional HTTP request budget override."
    )
    p_survey.add_argument(
        "--part", choices=["all", "a", "b"], default="all", help="Pipeline stage to execute."
    )
    p_survey.add_argument("--from-dir", default="", help="Input directory when --part b is used.")
    p_survey.add_argument("--run-id", default="", help="Optional run identifier for runs/<run_id>_raw.")
    p_survey.add_argument("--out-root", default=str(root / "runs"), help="Root directory for run outputs.")
    p_survey.add_argument(
        "--cache-db", default=str(root / ".cache" / "citeprobe_cache.sqlite3"), help="SQLite cache path."
    )
    p_survey.add_argument(
        "--fellows-snapshot",
        default=str(root / "data" / "fellows_snapshot_seed.json"),
        help="Path to static high-prestige scholar snapshot JSON.",
    )
    p_survey.add_argument(
        "--replay-from-cache", action="store_true", help="Strict offline cache replay mode."
    )
    p_survey.set_defaults(func=cmd_survey)

    p_ablation = sub.add_parser(
        "audit-ablation",
        help="Audit the 40-record baseline and compare verification methods.",
    )
    p_ablation.add_argument(
        "--config",
        default=str(root / "configs" / "wang_rui_full.yaml"),
        help="Path to scholar YAML config (default: configs/wang_rui_full.yaml).",
    )
    p_ablation.add_argument(
        "--sample-seed",
        default=str(root / "data" / "final_raw_audit_sample_40.json"),
        help="Path to 40-record stratified frozen audit seed JSON.",
    )
    p_ablation.add_argument(
        "--frozen-run-dir",
        default=str(root / "runs" / "final_raw"),
        help="Read-only path to frozen full run outputs.",
    )
    p_ablation.add_argument(
        "--out-dir",
        default=str(root / "runs" / "stage3_ablation_raw"),
        help="Output directory for human_audit_diff.json, ablation_metrics.json, and summary.",
    )
    p_ablation.add_argument(
        "--cache-db",
        default=str(root / ".cache" / "citeprobe_cache.sqlite3"),
        help="SQLite cache path.",
    )
    p_ablation.add_argument(
        "--replay-from-cache",
        action="store_true",
        help="Offline replay mode: serve all LLM/HTTP calls strictly from local SQLite cache.",
    )
    p_ablation.set_defaults(func=cmd_audit_ablation)

    p_release = sub.add_parser(
        "check-release",
        help="Check redaction, evidence counts, deliverables, and offline replay without modifying inputs.",
    )
    add_release_arguments(p_release)
    p_release.set_defaults(func=cmd_check_release)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
