"""Normalization used for matching public bibliographic records."""

import re
import unicodedata
from urllib.parse import unquote, urlsplit

BENCHMARKS = (
    "Spider",
    "WikiSQL",
    "CoSQL",
    "SParC",
    "SQuAD",
    "SQuAD 2.0",
    "GLUE",
    "SuperGLUE",
    "MultiWOZ",
    "MMLU",
    "GSM8K",
    "HumanEval",
    "MultiNLI",
    "SNLI",
    "RACE",
    "CNN/DailyMail",
    "XSum",
    "WMT14",
    "WMT22",
)

_DOI = re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE)
_ARXIV = r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v\d+)?"


def normalized_text(value: str) -> str:
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    return " ".join(words)


def name_key(name: str) -> str:
    return " ".join(sorted(word for word in normalized_text(name).split() if not word.isdecimal()))


def citation_surname(name: str) -> str:
    # Keep compound names intact without changing historical title/author deduplication.
    parts = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", unicodedata.normalize("NFKC", name.split(",")[0]))
    return parts[-1].casefold() if parts else ""


def specific_resource(value: str) -> bool:
    return (
        len(value.strip()) >= 4
        and (len(value.split()) >= 2 or bool(re.search(r"[A-Z0-9]", value)))
        and (
            normalized_text(value)
            not in {
                "dataset",
                "datasets",
                "benchmark",
                "codebase",
                "corpus",
                "test set",
                "training data",
                "test data",
                "evaluation data",
                "source code",
            }
        )
    )


def surname(name: str) -> str:
    # DBLP disambiguation suffixes, e.g. "Rui Wang 0015", are not part of a name.
    parts = normalized_text(name.split(",", 1)[0]).split()
    return next((part for part in reversed(parts) if not part.isdecimal()), "")


def doi_id(value: str | None) -> str:
    if not isinstance(value, str) or not value:
        return ""
    value = unquote(value).strip()
    if value.startswith(("https://", "http://")):
        try:
            value = urlsplit(value).path.lstrip("/")
        except ValueError:
            return ""
    match = _DOI.search(value)
    return match.group().rstrip(".,;").lower() if match else ""


def arxiv_id(value: str | None, *, versioned: bool = False) -> str:
    if not isinstance(value, str) or not value:
        return ""
    value = unquote(value).strip().lower()
    if value.startswith(("https://", "http://")):
        try:
            parsed = urlsplit(value)
        except ValueError:
            return ""
        if parsed.hostname not in {
            "arxiv.org",
            "export.arxiv.org",
            "www.arxiv.org",
            "ar5iv.labs.arxiv.org",
            "ar5iv.org",
            "doi.org",
        }:
            return ""
        value = re.sub(r"^/(?:abs|pdf|html)/", "", parsed.path).removesuffix(".pdf")
        value = value.removeprefix("/10.48550/arxiv.")
    value = value.removeprefix("arxiv:").removeprefix("10.48550/arxiv.")
    if not re.fullmatch(_ARXIV, value):
        return ""
    return value if versioned else re.sub(r"v\d+$", "", value)


def is_preprint_location(location: dict) -> bool:
    if arxiv_id(location.get("landing_page_url")) or arxiv_id(location.get("pdf_url")):
        return True
    version = location.get("version")
    return version in {"acceptedVersion", "submittedVersion"} or (
        version != "publishedVersion" and (location.get("source") or {}).get("type") == "repository"
    )


def token_overlap(left: str, right: str) -> float:
    a, b = set(normalized_text(left).split()), set(normalized_text(right).split())
    return len(a & b) / len(a | b) if a and b else 0.0


def short_oa(value: str | None, kind: str) -> str:
    value = (value or "").rstrip("/").rsplit("/", 1)[-1].upper()
    return value if re.fullmatch(f"{kind}[0-9]+", value) else ""
