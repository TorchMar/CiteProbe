"""Part A Pipeline Entrypoint (Assigned to GPT).

Follow docs/LAB_PART_A_GPT.md Task 4 to wire M1 -> M2 -> M3 and persist all contract JSON/JSONL files.
"""

from __future__ import annotations

from pathlib import Path

from citeprobe.contracts import (
    ScholarConfig,
    write_json_model,
    write_jsonl_models,
)
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient
from citeprobe.part_a._http import http_run
from citeprobe.part_a.citation_collector import run_part_a_m2
from citeprobe.part_a.ecosystem_collector import ecosystem_budget, run_part_a_ecosystem
from citeprobe.part_a.fulltext_slicer import run_part_a_m3
from citeprobe.part_a.scholar_profiler import run_part_a_m1


def run_part_a(
    config: ScholarConfig,
    out_dir: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> dict[str, Path]:
    """Run M1 -> M2 -> M3 and save Part A artifacts into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with http_run(cache, config.api_budget.max_http_requests):
        selection, t1_traces = run_part_a_m1(config=config, cache=cache, llm=llm)
        pool = run_part_a_m2(config=config, selection=selection, cache=cache)
        corpus, t3_traces = run_part_a_m3(config=config, selection=selection, pool=pool, cache=cache)

    # Sanity check: ensure parsed corpus loads cleanly into CorpusStore
    _ = CorpusStore(corpus)

    works_path = write_json_model(out_dir / "representative_works.json", selection)
    pool_path = write_json_model(out_dir / "citing_candidates.json", pool)
    corpus_path = write_json_model(out_dir / "parsed_citations.json", corpus)
    traces_path = write_jsonl_models(out_dir / "part_a_traces.jsonl", [*t1_traces, *t3_traces])

    paths = {
        "representative_works": works_path,
        "citing_candidates": pool_path,
        "parsed_citations": corpus_path,
        "part_a_traces": traces_path,
    }
    if config.ecosystem_targets:
        with http_run(cache, ecosystem_budget(config)):
            ecosystem = run_part_a_ecosystem(config=config, cache=cache)
        paths["ecosystem_impact"] = write_json_model(out_dir / "ecosystem_impact.json", ecosystem)
    return paths
