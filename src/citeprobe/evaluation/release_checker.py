"""Read-only release validation.

Run python -B -m citeprobe.evaluation.release_checker --out-dir <report-dir>
for the frozen baseline. Add --final --verify-replay --smoke-run-dir <run>
for the integrated reports. Pass --smoke-cache-db if the
scholars have separate snapshots. No environment file is loaded here.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import tomllib
from collections import Counter
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pydantic import TypeAdapter

from citeprobe.contracts import (
    AblationBenchmarkResult,
    AuditReport,
    AuthorRole,
    CandidatePoolResult,
    CoverageStats,
    DecisionTraceEvent,
    EcosystemImpactResult,
    EvidenceRecord,
    HumanAuditDiffResult,
    ParsedCorpusResult,
    ReleaseCheckItem,
    ReleaseCheckResult,
    ScholarConfig,
    TriggerCode,
    VerificationStatus,
    WorkSelectionResult,
    load_scholar_config,
    read_json_model,
    read_jsonl_models,
    write_json_model,
)
from citeprobe.contracts import CitationCategory as C
from citeprobe.discovery._identity import arxiv_id, doi_id, normalized_text
from citeprobe.infra import CacheMissInReplayError, LLMClient, SQLiteCache
from citeprobe.retrieval.pipeline import run_part_a

_REQUIRED = (
    "part_a/representative_works.json",
    "part_a/citing_candidates.json",
    "part_a/parsed_citations.json",
    "part_a/part_a_traces.jsonl",
    "evidence_table.json",
    "evidence_table.csv",
    "decision_trace.jsonl",
    "coverage_stats.json",
    "audit_report.json",
    "survey_report.md",
    "survey_report.html",
)
_EXTENSIONS = {
    "ecosystem_impact.json": EcosystemImpactResult,
    "human_audit_diff.json": HumanAuditDiffResult,
    "ablation_metrics.json": AblationBenchmarkResult,
}
_COUNTS = {
    C.Method_Adoption: "method_adoption_count",
    C.Method_Extension: "method_extension_count",
    C.Positive_Evaluation: "positive_eval_only_count",
    C.Resource_Reuse_Only: "resource_reuse_only_count",
    C.Background_Mention: "background_filtered_count",
    C.Negative_Or_Limitation: "negative_filtered_count",
    C.Unknown_No_FullText: "unknown_no_fulltext_count",
}
_LABELS = {
    "security": "安全脱敏",
    "conservation": "统计与引句守恒",
    "deliverable": "交付物齐备性",
    "reproducibility": "离线复现",
}
_SECRET = re.compile(
    r"(?<![A-Za-z0-9])(sk-|ghp_|github_pat_|hf_)[A-Za-z0-9_-]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)
_PRIVATE = re.compile(
    r"(?:[A-Za-z]:|(?<![\w./-]))[/\\]+(?:Users|home)[/\\]+[^/\\\s]+[/\\]"
    r"|[A-Za-z]:(?:\\+|/(?!/))[^\s\"'<>\x60]*[\u4e00-\u9fff][^\s\"'<>\x60]*[/\\]",
    re.IGNORECASE,
)
_JSON_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})|\\/")
_TEXT = {
    ".lock",
    ".py",
    ".yaml",
    ".yml",
    ".md",
    ".html",
    ".json",
    ".jsonl",
    ".csv",
    ".toml",
    ".txt",
    ".js",
    ".css",
}


class _Failure(Exception):
    """Only fixed, non-sensitive diagnostics may be passed to the report."""


def _require(condition, detail: str) -> None:
    if not condition:
        raise _Failure(detail)


def _label(path: Path, root: Path) -> str:
    name = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
    return re.sub(r"[^\w./-]", "_", _SECRET.sub("已脱敏", name))


def _link(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _regular(path: Path) -> bool:
    return not _link(path) and path.is_file() and path.stat().st_nlink == 1


_SOURCE_DIRS = ("src", "configs", "docs", "tests", "data", "experiments", ".github")


def _inventory(root: Path, runs: list[Path]) -> dict[str, set[str]]:
    issues = {f"SEC-0{i}": set() for i in range(1, 5)}
    trees = [root / d for d in _SOURCE_DIRS] + runs
    stack = trees + [
        root / name for name in ("README.md", "pyproject.toml", ".env.example", "requirements.txt", "uv.lock")
    ]
    while stack:
        path = stack.pop()
        name = _label(path, root)
        try:
            if _link(path):
                issues["SEC-01"].add(name)
                continue
            if not path.exists():
                continue
            if path.name.lower().startswith(".env") and path != root / ".env.example":
                issues["SEC-01"].add(name)
                continue
            if path.name in {"__pycache__", ".pytest_cache"} or path.suffix in {".pyc", ".pyo"}:
                issues["SEC-04"].add(name)
                continue
            if path.is_dir():
                stack.extend(path.iterdir())
                continue
            if not _regular(path):
                issues["SEC-01"].add(name)
                continue
            if path.suffix.lower() not in _TEXT and path != root / ".env.example":
                continue
            content = path.read_text(encoding="utf-8-sig")
            if path.suffix.lower() in {".json", ".jsonl"}:
                # Scan JSON-escaped path separators and Unicode even in malformed records.
                content = _JSON_ESCAPE.sub(lambda m: chr(int(m[1], 16)) if m[1] else "/", content)
            if hit := _SECRET.search(content):
                issues["SEC-02"].add(f"{name} {hit.group(1) or '私钥'}***")
            if _PRIVATE.search(content):
                issues["SEC-03"].add(name)
        except (OSError, UnicodeError):
            issues["SEC-01"].add(name)
    return issues


def _ignore_rules(root: Path) -> None:
    ignore = root / ".gitignore"
    _require(_regular(ignore), "缺少忽略规则文件")
    rules = [s.strip().lstrip("/") for s in ignore.read_text(encoding="utf-8-sig").splitlines()]
    for item in (".env", ".cache", "runs", "__pycache__"):
        options = {item, item + "/", item + "/*", item + "/**"} if item != ".env" else {item}
        _require(
            any(rule in options for rule in rules)
            and not any(rule.startswith("!") and rule[1:].lstrip("/") in options for rule in rules),
            f"缺少有效忽略规则 {item}",
        )
    if (root / ".git").exists():
        result = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "ls-files",
                "--cached",
                "--",
                ".env",
                ":(glob)**/.env",
            ],
            cwd=root,
            capture_output=True,
            timeout=10,
        )
        _require(result.returncode == 0 and not result.stdout, "未能确认环境文件未被跟踪")


def _security(root: Path, runs: list[Path]) -> list[ReleaseCheckItem]:
    issues = _inventory(root, runs)
    try:
        _ignore_rules(root)
    except _Failure as error:
        issues["SEC-01"].add(str(error))
    except (OSError, UnicodeError, subprocess.SubprocessError):
        issues["SEC-01"].add("无法核验忽略规则")
    labels = ("环境隔离与忽略规则", "明文令牌与私钥", "私有绝对路径", "字节码与临时目录")
    checks = []
    for (key, paths), title in zip(issues.items(), labels):
        detail = title + ("检查通过" if not paths else "检查失败，涉及 " + "、".join(sorted(paths)[:8]))
        checks.append(
            ReleaseCheckItem(
                check_id=key,
                category="security",
                passed=not paths,
                detail=detail,
                checked_paths=sorted(paths),
            )
        )
    return checks


def _file(folder: Path, name: str) -> Path:
    path = folder / name
    _require(
        not _link(folder) and not _link(path.parent) and _regular(path) and path.stat().st_size,
        f"缺少非空普通文件 {name}",
    )
    return path


def _evidence(run: Path) -> list[EvidenceRecord]:
    return TypeAdapter(list[EvidenceRecord]).validate_json(_file(run, "evidence_table.json").read_bytes())


def _conservation(run: Path, config: ScholarConfig | None, evidence) -> str:
    coverage = read_json_model(_file(run, "coverage_stats.json"), CoverageStats)
    pool = read_json_model(_file(run, "part_a/citing_candidates.json"), CandidatePoolResult)
    selection = read_json_model(_file(run, "part_a/representative_works.json"), WorkSelectionResult)
    records = evidence(run)
    _require(
        coverage.scholar_name_en == selection.scholar_name_en
        and (config is None or config.scholar_name_en == selection.scholar_name_en),
        "目标学者不一致",
    )
    funnels = {f.target_work_id: f for f in pool.funnels}
    ids = list(funnels)
    _require(
        len(ids) == len(pool.funnels)
        and sorted(ids)
        == sorted(w.target_work_id for w in coverage.per_work)
        == sorted(w.work_id for w in selection.representative_works),
        "代表作编号重复或不一致",
    )
    if config and config.pinned_works:
        pins = config.pinned_works[: config.max_representative_works]
        _require(
            len(pins) == len(ids)
            and all(
                pin.work_id == work.work_id
                and pin.year == work.year
                and normalized_text(pin.title) == normalized_text(work.title)
                and (not pin.doi or doi_id(pin.doi) == doi_id(work.doi))
                and (not pin.arxiv_id or arxiv_id(pin.arxiv_id) == arxiv_id(work.arxiv_id))
                for pin, work in zip(pins, selection.representative_works)
            ),
            "代表作与指定配置不一致",
        )
    years = {w.work_id: w.year for w in selection.representative_works}
    candidates = {c.citing_work_id: c for c in pool.candidates}
    _require(
        len(records)
        == len(pool.candidates)
        == len(candidates)
        == len({r.evidence_id for r in records})
        == sum(w.selected_for_fulltext for w in coverage.per_work)
        and candidates.keys() == {r.citing_work_id for r in records},
        "候选与证据未一一对应",
    )
    for row in records:
        c = candidates[row.citing_work_id]
        _require(
            c.target_work_id == row.target_work_id
            and c.target_work_year == years.get(row.target_work_id)
            and c.canonical_title == row.citing_title
            and c.year == row.citing_year
            and c.doi == row.doi
            and c.arxiv_id == row.arxiv_id
            and c.merged_versions == row.merged_versions,
            "施引论文或所引代表作与证据不一致",
        )
    for work in coverage.per_work:
        work.validate_conservation()
        funnel = funnels[work.target_work_id]
        _require(
            all(getattr(work, field) == value for field, value in funnel.model_dump().items()),
            "检索漏斗与覆盖统计不一致",
        )
        rows = [r for r in records if r.target_work_id == work.target_work_id]
        counts = Counter(r.citation_category for r in rows)
        _require(
            len(rows) == work.selected_for_fulltext
            and all(counts[k] == getattr(work, field) for k, field in _COUNTS.items())
            and sum(r.included_in_positive_impact for r in rows) == work.positive_impact_count,
            "分篇引用类别或正向计数不一致",
        )
    return f"核对代表作 {len(ids)} 篇，证据 {len(records)} 条"


def _quotes(run: Path, evidence) -> str:
    corpus = read_json_model(_file(run, "part_a/parsed_citations.json"), ParsedCorpusResult)
    docs = {d.citing_work_id: d for d in corpus.documents}
    rows = evidence(run)
    _require(
        len(docs) == len(corpus.documents) == len(rows) and set(docs) == {r.citing_work_id for r in rows},
        "解析文档与证据编号不一致",
    )
    count = stopped = 0
    budget_traces = None
    for row in rows:
        doc = docs[row.citing_work_id]
        verified = row.verification_status == VerificationStatus.Verified_FullText
        _require(
            doc.target_work_id == row.target_work_id
            and doc.version_read == row.version_read
            and doc.has_fulltext == (doc.version_read.source_tier != "L4_none")
            and doc.has_fulltext == (doc.version_read.parser_engine != "none")
            and (doc.has_fulltext or not verified),
            "全文状态或所读版本不一致",
        )
        if not verified:
            _require(
                not row.mentions
                and not row.included_in_positive_impact
                and not row.secondary_positive_evaluation
                and row.citation_category == C.Unknown_No_FullText,
                "未核查记录存在越界判断",
            )
            if doc.has_fulltext:
                # Both missing text and a spent budget use T6. The gap is shared,
                # only the action result identifies the reason for stopping.
                if budget_traces is None:
                    budget_traces = {
                        (t.trace_id, t.target_work_id, t.citing_work_id)
                        for t in read_jsonl_models(_file(run, "decision_trace.jsonl"), DecisionTraceEvent)
                        if t.trigger_code == TriggerCode.T6_Stop_Unknown_Or_Budget
                        and t.action_result.strip() == "LLM 调用预算耗尽，停止继续核查。"
                    }
                _require(
                    any(
                        (link, row.target_work_id, row.citing_work_id) in budget_traces
                        for link in row.linked_trace_ids
                    ),
                    "已取得全文却未核查，缺少对应的预算止损轨迹",
                )
                stopped += 1
        elif row.citation_category != C.Background_Mention:
            _require(row.mentions, "缺少实质判断的原文短引")
        paragraphs = {p.para_idx: " ".join(p.text.split()) for p in doc.paragraphs}
        _require(len(paragraphs) == len(doc.paragraphs), "段落编号重复，无法唯一定位")
        for mention in row.mentions:
            quote = " ".join(mention.verbatim_quote.split())
            texts = (
                paragraphs.values() if mention.para_idx is None else [paragraphs.get(mention.para_idx, "")]
            )
            _require(quote and any(quote in text for text in texts), "原文短引无法回查")
            count += 1
        for author in row.notable_authors:
            url = urlsplit(author.verification_url)
            _require(
                url.scheme in {"http", "https"}
                and url.hostname
                and not re.search(r"\s", url.netloc)
                and (author.author_role == AuthorRole.sole or author.team_phrasing_required),
                "作者来源或合著归因不合规",
            )
    return (
        f"逐段回查短引 {count} 条，均可定位，取得全文 {sum(d.has_fulltext for d in docs.values())} 篇，"
        f"其中预算止损 {stopped} 篇"
    )


def _audit(run: Path, config: ScholarConfig | None) -> str:
    audit = read_json_model(_file(run, "audit_report.json"), AuditReport)
    _require(audit.passed and not any(v.severity == "error" for v in audit.violations), "克制审计未通过")
    for prefix in ("", "part_a/"):
        for name, model in _EXTENSIONS.items():
            path = run / (prefix + name)
            if path.exists() or _link(path):
                result = read_json_model(_file(run, prefix + name), model)
                if config and isinstance(result, EcosystemImpactResult):
                    _require(result.scholar_name_en == config.scholar_name_en, "生态指标所用学者不一致")
    return "克制审计及已有扩展评测通过"


def _deliverables(run: Path) -> str:
    files = {name: _file(run, name) for name in _REQUIRED}
    for name, path in files.items():
        with path.open("rb") as stream:
            _require(
                any(chunk.strip() for chunk in iter(lambda: stream.read(8192), b"")), f"文件内容为空 {name}"
            )
    for name in ("decision_trace.jsonl", "part_a/part_a_traces.jsonl"):
        events = read_jsonl_models(files[name], DecisionTraceEvent)
        _require(
            events
            and len(events) == len({e.trace_id for e in events})
            and all(
                all(
                    field.strip()
                    for field in (
                        e.trace_id,
                        e.observed_gap,
                        e.action_taken,
                        e.action_result,
                        e.conclusion_delta,
                    )
                )
                for e in events
            ),
            "决策轨迹编号重复或缺少必要信息",
        )
    return "十一项产物齐备，决策轨迹完整"


def _dashboard(run: Path, root: Path) -> str:
    html = _file(run, "survey_report.html").read_text(encoding="utf-8")
    page = BeautifulSoup(html, "html.parser")
    # Navigation to evidence is fine. Rendering the dashboard must work offline.
    _require(html.strip(), "看板内容为空")
    for tag, attr in (
        ("[src]", "src"),
        ("[poster]", "poster"),
        ("object[data]", "data"),
        ('link[rel~="stylesheet" i][href], image[href], use[href]', "href"),
    ):
        for node in page.select(tag):
            _require(node[attr].strip().lower().startswith(("data:", "#")), "看板依赖外部资源")
    styles = [s.get_text() for s in page.find_all("style")] + [s["style"] for s in page.select("[style]")]
    for css in styles:
        _require(
            not re.search(r"@import|url\((?!\s*['\"]?(?:data:|#))", css, re.IGNORECASE),
            "看板样式依赖外部资源",
        )
    for name in ("wang_rui_mvp", "wang_rui_full", "chen_lu_smoke"):
        load_scholar_config(_file(root, f"configs/{name}.yaml"))
    data = json.loads(_file(root, "data/fellows_snapshot_seed.json").read_bytes())
    _require(
        isinstance(data.get("scholars"), list)
        and data["scholars"]
        and all(isinstance(row, dict) and row for row in data["scholars"]),
        "会士快照缺失或为空",
    )
    return "看板自包含，学者配置和会士快照可读"


_CSV_HEADER = [
    "evidence_id",
    "target_work_id",
    "citing_work_id",
    "citing_title",
    "citing_year",
    "citing_venue",
    "verification_status",
    "citation_category",
    "secondary_positive_evaluation",
    "included_in_positive_impact",
    "version_read_label",
    "version_read_url",
    "notable_authors",
    "verbatim_quotes",
    "decision_rationale",
    "linked_trace_ids",
    "version_read_tier",
    "source_independence",
    "overlapping_coauthors",
    "notable_author_verifications",
]


def _scope(root, config, smoke_config, smoke_run_dir, verify_replay):
    _require(verify_replay, "最终交付要求启用离线重放")
    _require(
        smoke_run_dir is not None and smoke_run_dir.is_dir() and smoke_config is not None,
        "缺少陈露端到端运行或配置",
    )
    for cfg, candidates in (
        (config, ("wang_rui_full", "wang_rui_auto")),
        (smoke_config, ("chen_lu_smoke", "chen_lu_auto")),
    ):
        allowed = [
            load_scholar_config(root / f"configs/{file}.yaml")
            for file in candidates
            if _regular(root / f"configs/{file}.yaml")
        ]
        _require(
            allowed and any(cfg == exp for exp in allowed), "最终交付必须使用已核准的王瑞与陈露跨学者配置"
        )
    return "已指定王瑞与陈露两套跨学者运行及离线重放"


def _read_extension(run, name, model):
    items = []
    for prefix in ("", "part_a/"):
        path = run / (prefix + name)
        if path.exists() or _link(path):
            items.append(read_json_model(_file(run, prefix + name), model))
    _require(len(items) < 2 or items[0] == items[1], "同名扩展文件内容不一致")
    return items[0] if items else None


def _report_inputs(run):
    from citeprobe.infra.corpus_store import CorpusStore

    md = _file(run, "survey_report.md").read_text(encoding="utf-8-sig")
    # Audit the narrative only. The tables and appendices must not count as disclosures.
    parts = md.split("\n\n", 2)
    _require(len(parts) == 3, "报告缺少正文")
    body, marker, _ = parts[2].partition("\n\n## 覆盖漏斗统计\n")
    _require(marker and body.strip(), "报告缺少正文或覆盖漏斗")
    pool = read_json_model(_file(run, "part_a/citing_candidates.json"), CandidatePoolResult)
    corpus = CorpusStore.from_json(_file(run, "part_a/parsed_citations.json"))
    extensions = tuple(_read_extension(run, n, model) for n, model in _EXTENSIONS.items())
    return md, body, pool, corpus, extensions


def _current_audit(run, cfg, evidence, inputs):
    from citeprobe.reporting.auditor_and_reporter import RestraintAuditor

    _require(cfg is not None, "缺少待审计的学者配置")
    _require(hasattr(RestraintAuditor, "_audit_independence"), "缺少合著披露审计接口")
    _, body, pool, corpus, extensions = inputs(run)
    violations = RestraintAuditor(corpus).audit(body, evidence(run), *extensions, config=cfg, pool=pool)
    missing = sorted(
        {
            v.location
            for v in violations
            if v.rule_id == "AUD-INDEPENDENCE" and re.fullmatch(r"W\d+-E\d+", v.location)
        }
    )
    _require(not missing, "缺少合著披露 " + "、".join(missing))
    _require(not violations, f"现行规则复审发现 {len(violations)} 项违规")
    _require(
        not read_json_model(_file(run, "audit_report.json"), AuditReport).violations,
        "存档审计与现行零违规结果不一致",
    )
    return "已按现行规则独立重审报告正文与合著披露，零违规"


def _csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream, strict=True))


def _dashboard_structure(html, cases):
    page = BeautifulSoup(html, "html.parser")
    state = page.select_one("script#citeprobe-state")
    _require(
        state and cases and json.loads(state.get_text()).get("defense_cases") == cases,
        "看板内嵌答辩案例与对账包不符",
    )
    _require(
        page.select_one("#paper") and page.select_one('a[href="#defense-case"]'), "缺少答辩入口或打印容器"
    )
    style = "\n".join(tag.get_text() for tag in page.find_all("style"))
    script = "\n".join(tag.get_text() for tag in page.find_all("script") if not tag.get("type"))
    questions = ("判断依据所在", "原文支撑理由", "下一步动作的决策依据", "缺少该材料时结论如何调整")
    _require(all(question in script for question in questions), "答辩四问结构不完整")
    _require(
        re.search(r"@page\s*\{[^}]*size\s*:\s*A4\b", style, re.IGNORECASE)
        and re.search(r"@media\s+print\b", style)
        and all(
            re.search(rf"addEventListener\(['\"]{event}['\"]", script)
            for event in ("beforeprint", "afterprint")
        ),
        "缺少打印样式或打印状态恢复",
    )


def _delivery(run, cfg, evidence, inputs):
    rows = _csv_rows(_file(run, "evidence_table.csv"))
    _require(rows and rows[0] == _CSV_HEADER, "证据表的二十列表头与导出格式不符")
    ledger = json.loads(_file(run, "defense_and_report_pack.json").read_bytes())
    _require(cfg is not None, "缺少交付配置")
    try:
        from citeprobe.reporting.auditor_and_reporter import _render_html, _render_markdown
        from citeprobe.reporting.dashboard import build_report_reconciliation_pack, select_defense_cases
        from citeprobe.verification.pipeline import write_evidence_csv
    except ImportError:
        raise _Failure("缺少报告与对账接口") from None

    md, body, pool, corpus, extensions = inputs(run)
    records = evidence(run)
    selection = read_json_model(_file(run, "part_a/representative_works.json"), WorkSelectionResult)
    stats = read_json_model(_file(run, "coverage_stats.json"), CoverageStats)
    audit = read_json_model(_file(run, "audit_report.json"), AuditReport)
    traces = read_jsonl_models(_file(run, "decision_trace.jsonl"), DecisionTraceEvent)
    indexed = {event.trace_id: event for event in traces}
    prior = read_jsonl_models(_file(run, "part_a/part_a_traces.jsonl"), DecisionTraceEvent)
    _require(all(indexed.get(t.trace_id) == t for t in prior), "检索轨迹未原样纳入总轨迹")
    for record in records:
        for link in record.linked_trace_ids:
            event = indexed.get(link)
            _require(
                event
                and event.target_work_id == record.target_work_id
                and event.citing_work_id == record.citing_work_id,
                "证据引用了无关或缺失的决策轨迹",
            )
    cases = select_defense_cases(records, traces, cfg, pool)
    expected = build_report_reconciliation_pack(
        cfg, selection, pool, stats, records, traces, audit, cases, corpus, *extensions
    )
    checks = expected["conservation_checks"]
    per_work = checks["per_work_funnel_checks"]
    _require(
        all(
            checks[key] is True
            for key in ("all_funnels_conserved", "all_quotes_grounded_in_corpus", "audit_passed_zero_errors")
        )
        and set(per_work) == {work.work_id for work in selection.representative_works}
        and all(
            row.get("conserved") is True and all(v is True for v in row.values()) for row in per_work.values()
        )
        and json.dumps(ledger, sort_keys=True) == json.dumps(expected, sort_keys=True),
        "对账包与学者、证据、漏斗、轨迹或答辩案例不符",
    )
    # Reuse the integrated serializers. Only write the comparison CSV to scratch.
    with tempfile.TemporaryDirectory() as scratch:
        path = write_evidence_csv(Path(scratch) / "expected.csv", records, config=cfg, pool=pool)
        _require(rows == _csv_rows(path), "证据表与核查记录或合著关系不符")
    _require(
        md == _render_markdown(cfg, body, stats, records, pool, *extensions, all_traces=traces),
        "报告统计或证据表不符",
    )
    html = _file(run, "survey_report.html").read_text(encoding="utf-8-sig")
    _dashboard_structure(html, cases)
    rendered = _render_html(cfg, body, stats, records, traces, selection, pool, corpus, *extensions, audit)
    _require(html == rendered, "看板正文、答辩四问或内嵌证据与当前报告不符")
    return "二十列证据表、对账包、答辩四问、报告与打印结构核对一致"


def _open_cache(db: Path) -> sqlite3.Connection:
    _require(
        not db.name.lower().startswith(".env") and _regular(db) and db.stat().st_size, "缓存不存在或为空"
    )
    for suffix in ("-wal", "-journal"):
        journal = db.with_name(db.name + suffix)
        _require(not journal.exists() or not journal.stat().st_size, "缓存有未合并日志，请提供静态快照")
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def _health(root: Path, db: Path) -> str:
    with closing(_open_cache(db)) as conn:
        count = conn.execute("SELECT count(*) FROM kv_cache").fetchone()[0]
        _require(count > 0, "缓存无记录")
    project = tomllib.loads(_file(root, "pyproject.toml").read_text(encoding="utf-8"))
    env = _file(root, ".env.example").read_text(encoding="utf-8")
    _require(
        project.get("project", {}).get("name") and re.search(r"(?m)^LLM_API_KEY\s*=", env),
        "项目声明或环境模板不完整",
    )
    return f"只读核验缓存 {count} 条，项目声明与环境模板可读"


class _ReplayLLM(LLMClient):
    """Use the shared chat cache key and decoder without invoking the dotenv-loading constructor."""

    def __init__(self, cache: SQLiteCache, *, legacy: bool):
        if not cache.replay_only:
            raise ValueError("仅支持只读重放")
        self.cache = cache
        self.base_url = os.getenv("LLM_BASE_URL", "https://models.sjtu.edu.cn/api/v1").rstrip("/")
        self.fast_model = os.getenv("LLM_FAST_MODEL", "deepseek-chat")
        self.reason_model = os.getenv("LLM_REASON_MODEL", "deepseek-reasoner" if legacy else "deepseek-chat")
        self.max_calls = self.calls_used = 0
        self.api_key = ""


def _replay(run: Path, config: ScholarConfig, db: Path, selection_from: Path | None = None) -> str:
    # Snapshot a consistent view even when the source database is live.
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        copy = tmp / "snapshot.sqlite3"
        with closing(_open_cache(db)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        cache = SQLiteCache(copy, replay_only=True)
        llm = _ReplayLLM(cache, legacy=config.legacy_frozen_replay)
        paths = run_part_a(
            config=config, out_dir=tmp / "part_a", cache=cache, llm=llm, selection_from=selection_from
        )
        expected = read_json_model(_file(run, "part_a/representative_works.json"), WorkSelectionResult)
        observed = read_json_model(paths["representative_works"], WorkSelectionResult)
        _require(
            expected.scholar_name_en == observed.scholar_name_en == config.scholar_name_en
            and len(expected.representative_works) == len(observed.representative_works),
            "重放学者或代表作数量不一致",
        )
        for old, new in zip(expected.representative_works, observed.representative_works):
            # Older frozen selections lack optional surname/coauthors.
            exclude = set()
            if not old.first_author_surname:
                exclude.add("first_author_surname")
            if "coauthors" not in old.model_fields_set:
                exclude.add("coauthors")
            _require(
                old.model_dump(exclude=exclude) == new.model_dump(exclude=exclude),
                "重放代表作内容或顺序不一致",
            )
        before = read_json_model(_file(run, "part_a/citing_candidates.json"), CandidatePoolResult)
        after = read_json_model(paths["citing_candidates"], CandidatePoolResult)
        if not config.pinned_works and not config.legacy_frozen_replay:
            _require(expected.historical_coauthors == observed.historical_coauthors, "重放历史合作者不一致")
            _require(before.discovered_coauthors == after.discovered_coauthors, "重放合作网络不一致")
            _require(before.retrieval_notes == after.retrieval_notes, "重放检索来源或截断状态不一致")
        _require(before.funnels == after.funnels, "重放漏斗不一致")
        _require(before.candidates == after.candidates, "重放施引候选或顺序不一致")
        original = read_json_model(_file(run, "part_a/parsed_citations.json"), ParsedCorpusResult)
        replayed = read_json_model(paths["parsed_citations"], ParsedCorpusResult)
        _require(original == replayed, "重放正文、切片或版本不一致")
        if after.retrieval_notes or config.legacy_frozen_replay:
            from citeprobe.verification.pipeline import run_part_b

            if not config.legacy_frozen_replay:
                _require(expected == observed, "重放选文或消歧信息不一致")
            run_part_b(
                config,
                tmp / "part_a",
                tmp,
                Path(__file__).resolve().parents[3] / "data/fellows_snapshot_seed.json",
                cache,
                llm,
            )
            _require(
                _file(run, "evidence_table.json").read_bytes() == (tmp / "evidence_table.json").read_bytes(),
                "重放分类、引句或身份核验不一致",
            )
            if config.legacy_frozen_replay:
                return "冻结基线已离线重放至报告生成，证据表逐字节一致"
            mode = "固定选文对照" if selection_from else "自主调研"
            return f"{mode}的代表作、合作网络、检索切片与分类证据表均重放一致"
    return "离线重放的代表作、漏斗、候选和正文切片一致"


def _check(key: str, category: str, path: str, fn, *args) -> ReleaseCheckItem:
    # Never echo third-party response bodies, validation inputs, or database paths.
    passed = False
    try:
        detail = fn(*args)
        passed = True
    except _Failure as error:
        detail = str(error)
    except CacheMissInReplayError as error:
        match = re.search(r"namespace=['\"]?([a-zA-Z0-9_-]+)", str(error))
        namespace = match[1] if match else ("llm_chat" if "LLM" in str(error) else "未知")
        detail = "离线重放缺少缓存，命名空间为 " + _SECRET.sub("已脱敏", namespace)
    except (ValueError, TypeError, AttributeError, KeyError):
        detail = "数据格式、契约或计数校验失败"
    except (OSError, sqlite3.Error):
        detail = "无法读取输入文件或缓存数据库"
    except Exception:
        detail = "自检未能完成，请检查输入与运行环境"
    return ReleaseCheckItem(
        check_id=key, category=category, passed=passed, detail=detail, checked_paths=[path] if path else []
    )


def _markdown(report: ReleaseCheckResult) -> str:
    lines = ["# 封版自检摘要", "", report.summary, "", "## 被检运行目录", ""]
    lines.extend(f"- `{name}`" for name in report.target_runs)
    lines.extend(["", "## 检查汇总", "", "| 维度 | 通过 | 未通过 | 跳过 |", "|---|---:|---:|---:|"])
    for category, title in _LABELS.items():
        group = [item for item in report.checks if item.category == category]
        skipped = sum(item.detail.startswith("跳过") for item in group)
        failures = sum(not item.passed for item in group)
        lines.append(f"| {title} | {len(group) - skipped - failures} | {failures} | {skipped} |")
    lines.extend(["", "## 逐项明细", ""])
    for item in report.checks:
        status = "跳过" if item.detail.startswith("跳过") else "通过" if item.passed else "未通过"
        detail = re.sub(r"[A-Za-z0-9_.*/-]*[a-zA-Z_][A-Za-z0-9_.*/-]*", r"`\g<0>`", item.detail)
        lines.append(f"- `{item.check_id}`　{status}。{detail.removeprefix('跳过，')}。")
    return "\n".join(lines) + "\n"


def run_release_check(
    repo_root: Path,
    config: ScholarConfig,
    run_dir: Path,
    out_dir: Path,
    cache: SQLiteCache | Path,
    smoke_config: ScholarConfig | None = None,
    smoke_run_dir: Path | None = None,
    verify_replay: bool = False,
    *,
    final_delivery: bool = False,
    smoke_cache_db: Path | None = None,
    selection_from: Path | None = None,
    smoke_selection_from: Path | None = None,
) -> dict[str, Path]:
    if (selection_from or smoke_selection_from) and not verify_replay:
        raise ValueError("指定选文文件需要 --verify-replay")
    if smoke_selection_from and (smoke_run_dir is None or smoke_config is None):
        raise ValueError("第二组选文文件需要配套的运行目录和配置")
    root, output = repo_root.resolve(), out_dir.resolve()
    db = Path(cache.db_path if isinstance(cache, SQLiteCache) else cache)
    smoke_db = Path(smoke_cache_db) if smoke_cache_db is not None else db
    runs = [(run_dir, config)]
    if smoke_run_dir is not None:
        runs.append((smoke_run_dir, smoke_config))
    protected = [path.resolve() for path, _ in runs]
    protected += [root / "runs" / name for name in ("final_raw", "mvp_stage1_raw", "stage3_preview_raw")]
    protected += [root / name for name in (*_SOURCE_DIRS, ".git", ".cache")]
    paths = {
        "release_check_report": output / "release_check_report.json",
        "release_check_summary": output / "release_check_summary.md",
    }
    if output == root or _link(out_dir) or any(output.is_relative_to(p) for p in protected):
        raise ValueError("自检输出目录不得覆盖输入或受保护目录")
    protected_files = {
        p.resolve() for p in (db, smoke_db, selection_from, smoke_selection_from) if p is not None
    }
    for path in paths.values():
        if _link(path) or path.resolve() in protected_files or (path.exists() and not _regular(path)):
            raise ValueError("自检报告路径与受保护文件冲突")

    targets = [_label(run.resolve(), root) for run, _ in runs]
    checks = _security(root, [r for r, _ in runs])
    checks.append(_check("REP-01", "reproducibility", "", _health, root, db))
    if final_delivery:
        checks.append(
            _check(
                "DEL-04", "deliverable", "", _scope, root, config, smoke_config, smoke_run_dir, verify_replay
            )
        )
    evidence = lru_cache(maxsize=1)(_evidence)  # Share only within this check, never across runs.
    inputs = lru_cache(maxsize=1)(_report_inputs)
    for index, (run, cfg) in enumerate(runs):
        name = targets[index]
        suffix = "-SMOKE" if index else ""
        checks.extend(
            [
                _check("CON-01" + suffix, "conservation", name, _conservation, run, cfg, evidence),
                _check("CON-02" + suffix, "conservation", name, _quotes, run, evidence),
                _check("CON-03" + suffix, "conservation", name, _audit, run, cfg),
                _check("DEL-01" + suffix, "deliverable", name, _deliverables, run),
                _check("DEL-02" + suffix, "deliverable", name, _dashboard, run, root),
            ]
        )
        if final_delivery:
            checks.extend(
                [
                    _check(
                        "CON-04" + suffix, "conservation", name, _current_audit, run, cfg, evidence, inputs
                    ),
                    _check("DEL-03" + suffix, "deliverable", name, _delivery, run, cfg, evidence, inputs),
                ]
            )
        if verify_replay and cfg:
            checks.append(
                _check(
                    "REP-02" + suffix,
                    "reproducibility",
                    name,
                    _replay,
                    run,
                    cfg,
                    smoke_db if index else db,
                    smoke_selection_from if index else selection_from,
                )
            )
        else:
            reason = "未启用离线重放" if not verify_replay else "未提供冒烟配置"
            checks.append(
                ReleaseCheckItem(
                    check_id="REP-02" + suffix,
                    category="reproducibility",
                    passed=True,
                    detail="跳过，" + reason,
                    checked_paths=[name],
                )
            )
    failures = [f"{c.check_id}: {c.detail}" for c in checks if not c.passed]
    scope = "最终交付检查" if final_delivery else "基础检查"
    if not final_delivery and config.legacy_frozen_replay:
        scope = "冻结基线基础检查"
    result = f"未通过，共有 {len(failures)} 项阻断问题" if failures else "通过"
    replay = "已启用检索与切片重放" if verify_replay else "未启用离线重放"
    smoke = (
        "包含跨学者检查"
        if smoke_config and smoke_run_dir and smoke_run_dir.is_dir()
        else "未包含完整的跨学者检查"
    )
    summary = f"{scope}{result}。{replay}，{smoke}。逐组重放范围见 REP-02 明细。"
    if any((run / "part_a").is_dir() and not (run / "evidence_table.json").is_file() for run, _ in runs):
        summary += "存在仅提供检索产物的运行，未完成端到端验收。"
    report = ReleaseCheckResult(
        passed=not failures, target_runs=targets, checks=checks, blocking_failures=failures, summary=summary
    )
    write_json_model(paths["release_check_report"], report)
    paths["release_check_summary"].write_text(_markdown(report), encoding="utf-8")
    return paths


def main(argv=None) -> int:
    """Direct entry for release checks with an unopened database path."""
    from citeprobe.cli import add_release_arguments, cmd_check_release

    parser = argparse.ArgumentParser(description="基础检查或最终交付核对")
    add_release_arguments(parser, require_output=True)
    args = parser.parse_args(argv)
    for path in [args.config, args.smoke_config if args.smoke_run_dir else None]:
        if path and (Path(path).name.lower().startswith(".env") or not _regular(Path(path))):
            parser.error("请提供普通学者配置文件")
    return cmd_check_release(args)


if __name__ == "__main__":
    raise SystemExit(main())
