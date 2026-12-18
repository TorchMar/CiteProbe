"""Coordinate retrieval and persist validated experiment outputs."""

from __future__ import annotations

from pathlib import Path

from citeprobe.contracts import (
    ScholarConfig,
    WorkSelectionResult,
    read_json_model,
    write_json_model,
    write_jsonl_models,
)
from citeprobe.discovery.scholar_profiler import run_part_a_m1
from citeprobe.infra._http import http_run
from citeprobe.infra.cache import SQLiteCache
from citeprobe.infra.corpus_store import CorpusStore
from citeprobe.infra.llm import LLMClient
from citeprobe.retrieval.citation_collector import run_part_a_m2
from citeprobe.retrieval.ecosystem_collector import ecosystem_budget, run_part_a_ecosystem
from citeprobe.retrieval.fulltext_slicer import run_part_a_m3


def run_part_a(
    config: ScholarConfig,
    out_dir: Path,
    cache: SQLiteCache,
    llm: LLMClient,
    selection_from: Path | None = None,
) -> dict[str, Path]:
    """Run M1 -> M2 -> M3 and save Part A artifacts into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with http_run(cache, config.api_budget.max_http_requests):
        selection, t1_traces = run_part_a_m1(config=config, cache=cache, llm=llm)
        if selection_from is not None:
            control = read_json_model(selection_from, WorkSelectionResult)
            if (
                config.pinned_works
                or config.legacy_frozen_replay
                or control.scholar_name_en != config.scholar_name_en
                or control.scholar_name_zh != config.scholar_name_zh
                or len(control.representative_works) != config.max_representative_works
                or not any(
                    set(ids) & set(control.resolved_author_ids.get(source, []))
                    for source, ids in selection.resolved_author_ids.items()
                    if source in {"dblp", "openalex"}
                )
            ):
                raise ValueError("对照选文与已核验的学者身份或配置不符")
            selection = control.model_copy(update={"historical_coauthors": selection.historical_coauthors})
            selection.selection_policy_summary = "固定对照，沿用归档代表作及锚点，在本次合作网络下重新抽样。"
            for event in t1_traces:
                event.action_taken += (
                    "以上消歧记录来自本次自主选文，随后按已核验的身份换入对照组。"
                    + selection.selection_policy_summary
                )
        pool = run_part_a_m2(config=config, selection=selection, cache=cache)
        corpus, t3_traces = run_part_a_m3(config=config, selection=selection, pool=pool, cache=cache)

    # Sanity check: ensure parsed corpus loads cleanly into CorpusStore
    _ = CorpusStore(corpus)

    # Historical pinned exports predate the discovery fields.
    work_exclude = pool_exclude = None
    if config.pinned_works or config.legacy_frozen_replay:
        fields = {"coauthors"}
        if config.legacy_frozen_replay:
            fields.update({"first_author_surname", "contribution_summary"})
        work_exclude = {"historical_coauthors": True, "representative_works": {"__all__": fields}}
        pool_exclude = {"retrieval_notes", "discovered_coauthors"}
    works_path = write_json_model(out_dir / "representative_works.json", selection, exclude=work_exclude)
    pool_path = write_json_model(out_dir / "citing_candidates.json", pool, exclude=pool_exclude)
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
