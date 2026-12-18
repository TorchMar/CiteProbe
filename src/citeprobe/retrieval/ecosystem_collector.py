"""Collect public repository signals independently of the citation funnel."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from citeprobe.contracts import (
    EcosystemArtifactRecord,
    EcosystemImpactResult,
    EcosystemTargetHint,
    ScholarConfig,
)
from citeprobe.infra import SQLiteCache
from citeprobe.infra._http import FetchError, PublicHTTP, http_for, nonpublic_repository, safe_source_url

_GITHUB = "https://github.com"
_HF = "https://huggingface.co"
_REPO_ID = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_MODEL_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")
_MODEL_LIMIT = 100


def ecosystem_budget(config: ScholarConfig) -> int:
    return max(30, 4 * len(config.ecosystem_targets))


def _repo_id(value: str) -> bool:
    return bool(_REPO_ID.fullmatch(value) and not {".", ".."}.intersection(value.split("/")))


def _number(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _text(*values) -> str:
    return next((value.strip() for value in values if isinstance(value, str) and value.strip()), "")


def _failure(record: EcosystemArtifactRecord, stage: str, exc: FetchError) -> EcosystemArtifactRecord:
    if exc.status:
        detail = {401: "鉴权失败", 403: "访问受限", 404: "未找到公开记录", 429: "请求限流"}.get(
            exc.status,
            "接口未返回可用数据",
        )
        reason = f"HTTP {exc.status}，{detail}"
    elif exc.status == 0:
        reason = "连接失败或接口返回不可用"
    else:
        reason = str(exc)
    return record.model_copy(update={"fetch_status": "unavailable", "note": f"{stage}失败。{reason}。"})


def _github(http: PublicHTTP, record: EcosystemArtifactRecord) -> EcosystemArtifactRecord:
    data = http.json("github", f"https://api.github.com/repos/{record.repo_id}")
    if nonpublic_repository(data):
        raise FetchError("项目未公开")
    url = safe_source_url(_text(data.get("html_url")), reject_signed=True)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or parsed.query
        or not _repo_id(parsed.path.strip("/"))
    ):
        url = record.url
    license_data = data.get("license")
    watchers = _number(data.get("subscribers_count"))
    return EcosystemArtifactRecord.model_validate(
        {
            **record.model_dump(),
            "url": url,
            "stars": _number(data.get("stargazers_count")),
            "forks": _number(data.get("forks_count")),
            "open_issues": _number(data.get("open_issues_count")),
            "watchers": watchers if watchers is not None else _number(data.get("watchers_count")),
            "primary_language_or_task": _text(data.get("language")),
            "license_name": _text(license_data.get("spdx_id")) if isinstance(license_data, dict) else "",
            "last_updated": _text(data.get("pushed_at"), data.get("updated_at")),
            "description": _text(data.get("description")),
        }
    )


def _tag(tags: list[str], prefix: str) -> str:
    return next((tag.removeprefix(prefix) for tag in tags if tag.startswith(prefix)), "")


def _huggingface(http: PublicHTTP, record: EcosystemArtifactRecord) -> EcosystemArtifactRecord:
    dataset = record.platform == "huggingface_dataset"
    endpoint = "datasets" if dataset else "models"
    data = http.json("huggingface", f"{_HF}/api/{endpoint}/{record.repo_id}")
    if nonpublic_repository(data):
        raise FetchError("项目未公开")
    tags = (
        [tag for tag in data.get("tags") or [] if isinstance(tag, str)]
        if isinstance(data.get("tags"), list)
        else []
    )
    card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}
    tasks = card.get("task_categories") or card.get("task_ids")
    if isinstance(tasks, list):
        tasks = "、".join(task for task in tasks if isinstance(task, str))
    license_data = card.get("license")
    if isinstance(license_data, list):
        license_data = "、".join(item for item in license_data if isinstance(item, str))
    record = EcosystemArtifactRecord.model_validate(
        {
            **record.model_dump(),
            "downloads_30d": _number(data.get("downloads")),
            "likes": _number(data.get("likes")),
            "last_updated": _text(data.get("lastModified")),
            "primary_language_or_task": _text(
                data.get("pipeline_tag"),
                card.get("pipeline_tag"),
                tasks,
                _tag(tags, "task_categories:"),
                _tag(tags, "task_ids:"),
            ),
            "license_name": _text(license_data, _tag(tags, "license:")),
            "description": _text(data.get("description"), card.get("description")),
        }
    )
    if not dataset:
        return record
    try:
        models = http.json_list(
            "huggingface",
            f"{_HF}/api/models",
            {
                "filter": f"dataset:{record.repo_id}",
                "sort": "downloads",
                "direction": "-1",
                "limit": _MODEL_LIMIT,
            },
        )
    except FetchError as exc:
        return _failure(record, "衍生模型查询", exc)
    by_name: dict[str, int] = {}
    for model in models[:_MODEL_LIMIT]:
        if isinstance(model, dict) and not nonpublic_repository(model):
            name = _text(model.get("id"), model.get("modelId"))
            if _repo_id(name) or (_MODEL_ID.fullmatch(name) and name not in {".", ".."}):
                by_name[name] = max(by_name.get(name, 0), _number(model.get("downloads")) or 0)
    ranked = sorted(by_name, key=lambda name: (-by_name[name], name.casefold(), name))
    return EcosystemArtifactRecord.model_validate(
        {
            **record.model_dump(),
            "downstream_model_count": len(ranked),
            "downstream_examples": ranked[:3],
            "note": (
                f"衍生数量达到单页查询上限 {_MODEL_LIMIT}，仅代表公开衍生模型下界。"
                if len(models) >= _MODEL_LIMIT
                else ""
            ),
        }
    )


def _collect(http: PublicHTTP, target: EcosystemTargetHint) -> EcosystemArtifactRecord:
    host = _GITHUB if target.platform == "github" else _HF
    path = "/datasets" if target.platform == "huggingface_dataset" else ""
    valid = _repo_id(target.repo_id)
    record = EcosystemArtifactRecord(
        **target.model_dump(), url=f"{host}{path}/{target.repo_id}" if valid else host
    )
    if not valid:
        return _failure(record, "公开仓库查询", FetchError("仓库标识格式无效"))
    try:
        return _github(http, record) if target.platform == "github" else _huggingface(http, record)
    except FetchError as exc:
        return _failure(record, "公开仓库查询", exc)


def run_part_a_ecosystem(config: ScholarConfig, cache: SQLiteCache) -> EcosystemImpactResult:
    artifacts = []
    if config.ecosystem_targets:
        http = http_for(cache, ecosystem_budget(config))
        artifacts = [_collect(http, target) for target in config.ecosystem_targets]
    return EcosystemImpactResult(
        scholar_name_zh=config.scholar_name_zh, scholar_name_en=config.scholar_name_en, artifacts=artifacts
    )
