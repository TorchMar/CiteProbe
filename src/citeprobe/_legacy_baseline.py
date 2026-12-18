"""Isolated historical compatibility profile for Stage 1/2 frozen baseline cache replay.

Active ONLY when ``ScholarConfig.legacy_frozen_replay`` is explicitly set to True
(i.e. reproducing ``runs/final_raw/`` or ``runs/mvp_stage1_raw/`` from the frozen
SQLite cache). All autonomous and standard runs leave ``legacy_frozen_replay=False``
and never consult these archival tables.
"""

from __future__ import annotations

import re

FROZEN_STAGE2_ANCHORS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "10.18653/v1/d17-1155": (
        (
            "instance weighting",
            "sentence weighting",
            "domain weighting",
            "dynamic weight learning for NMT domain adaptation",
        ),
        ("IWSLT domain adaptation benchmark",),
    ),
    "10.1109/tpami.2020.3046683": (
        (
            "SG-Net",
            "Syntax-Guided Transformer",
            "Syntactic Dependency of Interest",
            "SDOI self-attention",
        ),
        ("SQuAD 2.0", "RACE", "MultiNLI", "GLUE"),
    ),
    "10.18653/v1/2023.acl-long.482": (
        (
            "SumCoT",
            "four-element extraction (entity, date, event, result)",
            "element-aware chain-of-thought prompting",
        ),
        (
            "expert-aligned element-aware test sets",
            "CNN/DailyMail expert annotations",
            "XSum expert annotations",
        ),
    ),
    "10.1162/tacl_a_00642": (
        (
            "MAPS",
            "Multi-Aspect Prompting and Selection",
            "human-like translation strategy",
            "knowledge mining and candidate selection",
        ),
        ("WMT22 translation test set", "MAPS-mt code repository"),
    ),
}

FROZEN_ARXIV_TO_DOI: dict[str, str] = {
    "2012.13915": "10.1109/tpami.2020.3046683",
    "2305.13412": "10.18653/v1/2023.acl-long.482",
    "2305.04118": "10.1162/tacl_a_00642",
}

FROZEN_FIRST_SURNAMES: dict[str, str] = {
    "10.18653/v1/d17-1155": "wang",
    "10.1109/tpami.2020.3046683": "zhang",
    "10.18653/v1/2023.acl-long.482": "wang",
    "10.1162/tacl_a_00642": "he",
}

FROZEN_RESOURCE_PATTERN = re.compile(
    r"\b(?:data\s*sets?|benchmarks?|test sets?|annotations?|xsum|cnn/daily\s*mail)\b",
    re.IGNORECASE,
)

FROZEN_PID_REDIRECTS: dict[str, tuple[str, str]] = {
    "162/0530-15": ("w/RuiWang15", "0000-0001-8007-2503"),
}


def resolve_frozen_anchors(doi: str, arxiv: str) -> tuple[list[str], list[str]] | None:
    """Return Stage-2 frozen method/resource anchors only when explicitly replaying frozen baseline."""
    key = (doi or "").strip().lower()
    if key not in FROZEN_STAGE2_ANCHORS:
        key = FROZEN_ARXIV_TO_DOI.get((arxiv or "").strip().lower(), "")
    if key in FROZEN_STAGE2_ANCHORS:
        methods, resources = FROZEN_STAGE2_ANCHORS[key]
        return list(methods), list(resources)
    return None
