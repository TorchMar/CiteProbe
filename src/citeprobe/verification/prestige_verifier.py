"""Part B — High-Prestige Author Verification Module.

Implements four-level evidence-grounded prestige verification:

1. ACL directory and static fellows snapshot (with affiliation checks).
2. Active Wikidata structured award & academy verification (via OpenAlex author ID /
   ORCID / institution-verified Wikidata entity P166 & P463 claims).
3. Official academic homepage biography verification (with academic domain guard).
4. High-metric objective fallback: h_index >= 35 or cited_by_count >= 5000 ->
   recorded objectively as "openalex_metric_only", never fabricating a fellowship
   title from LLM memory.

Every non-sole author is locked to ``team_phrasing_required=True`` (restraint R3),
and every accepted notable author emits one ``T4_Prestige_Verification`` trace.
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from weakref import WeakSet

import httpx
from bs4 import BeautifulSoup

from citeprobe.contracts import (
    AuthorRole,
    CitingAuthorRaw,
    CitingCandidate,
    DecisionTraceEvent,
    NotableAuthor,
    TriggerCode,
)
from citeprobe.infra import RateLimiter
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache

_WS_RE = re.compile(r"\s+")
_S2_LIMITER = RateLimiter(1.1)
_OA_LIMITER = RateLimiter(0.2)
_WD_LIMITER = RateLimiter(0.35)
_ACL_URL = "https://www.aclweb.org/aclwiki/ACL_Fellows"
_wd_blocked: WeakSet[SQLiteCache] = WeakSet()
_HOMEPAGE_MAX_BYTES = 2 * 1024 * 1024
_USER_AGENT = (
    "CiteProbe/1.0 (https://www.sjtu.edu.cn/; SJTU CS4314 academic citation verification) python-httpx"
)

_H_INDEX_THRESHOLD = 35
_CITED_BY_THRESHOLD = 5000

_RECOGNIZED_AWARD_PATTERNS = re.compile(
    r"\b(?:"
    r"Turing Award|Nobel Prize|"
    r"(?:ACM|IEEE|ACL|AAAI|ISCA|IAPR|ELLIS|EurAI|CCF|Sloan Research|MacArthur)\s+Fellow(?:ship)?|"
    r"Fellow of the (?:ACM|IEEE|Association for Computational Linguistics|AAAI|Royal Society|"
    r"Royal Society of Edinburgh|British Academy|American Academy)"
    r")\b|(?:中国科学院|中国工程院)院士|图灵奖|诺贝尔",
    re.IGNORECASE,
)
_RECOGNIZED_ACADEMY_PATTERNS = re.compile(
    r"\b(?:"
    r"National Academy of (?:Engineering|Sciences)|"
    r"Chinese Academy of (?:Sciences|Engineering)|"
    r"German (?:National )?Academy of Sciences Leopoldina|"
    r"Royal Society(?: of Edinburgh| of Canada)?|"
    r"American Academy of Arts and Sciences|"
    r"Academia Europaea"
    r")\b|(?:中国科学院|中国工程院|利奥波第那科学院)",
    re.IGNORECASE,
)
_CS_RESEARCH_DESC_RE = re.compile(
    r"\b(?:computer scientist|artificial intelligence|natural language processing|"
    r"machine learning|computational linguistics|information retrieval|data mining|"
    r"researcher|professor)\b",
    re.IGNORECASE,
)
_TRUSTED_RESEARCH_DOMAINS = (
    "cas.cn",
    "cae.cn",
    "ethz.ch",
    "epfl.ch",
    "mpg.de",
    "kit.edu",
    "rwth-aachen.de",
    "tu-darmstadt.de",
    "uni-muenchen.de",
    "lmu.de",
    "tum.de",
    "inria.fr",
    "cnrs.fr",
    "nus.edu.sg",
    "ntu.edu.sg",
    "hku.hk",
    "cuhk.edu.hk",
    "ust.hk",
    "kaist.ac.kr",
    "snu.ac.kr",
)


def _norm(name: str) -> str:
    return _WS_RE.sub(" ", name or "").strip().lower()


def _name_key(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name.casefold())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    parts = normalized.replace("-", "").replace(".", " ").split()
    parts = [p for p in parts if not p.isdecimal()]
    return " ".join(part for i, part in enumerate(parts) if len(part) > 1 or i in (0, len(parts) - 1))


def _name_pattern(name: str) -> str:
    """Match joined/hyphenated names and optional middle initials in prose."""
    parts = [p for p in name.replace("-", "").replace(".", " ").split() if not p.isdecimal()]
    kept = [part for index, part in enumerate(parts) if not (0 < index < len(parts) - 1 and len(part) == 1)]
    if not kept:
        return r"(?!)"
    left = r"(?<![^\W_\u3400-\u9fff])"
    right = r"(?![^\W_\u3400-\u9fff])"
    patterns = []
    for index, part in enumerate(kept):
        patterns.append(r"[-‐‑]?".join(map(re.escape, part)))
        if index < len(kept) - 1:
            patterns.append(r"(?:\.\s*|\s+)" if len(part) == 1 else r"[\s\-‐‑]+")
            if index == len(kept) - 2:
                patterns.append(r"(?:[A-Za-z]\.\s*)*")
        elif len(kept) == len(part) == 1:
            patterns.append(r"\.?")
    return left + "".join(patterns) + right


def _load_snapshot(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _match_scholar(author: CitingAuthorRaw, scholars: list[dict]) -> dict | None:
    """Match an author against the snapshot, applying the anti-homonym affiliation check."""
    author_name = _norm(author.name)
    normalized_name = _name_key(author.name)
    author_affil = _norm(author.affiliation)
    h_index = author.h_index or 0
    for scholar in scholars:
        names = [scholar.get("name", "")] + list(scholar.get("aliases", []))
        if any(
            _norm(name) == author_name
            or (len(normalized_name.split()) >= 2 and _name_key(name) == normalized_name)
            for name in names
        ):
            keywords = [k.strip().lower() for k in scholar.get("affiliation_keywords", [])]
            needs_review = False
            if keywords:
                if author_affil:
                    if not any(k in author_affil for k in keywords):
                        continue
                else:
                    if h_index < _H_INDEX_THRESHOLD:
                        continue
                    needs_review = True
            result = dict(scholar)
            if needs_review:
                result["_needs_affiliation_review"] = True
            return result
    return None


def _resolve_role(author: CitingAuthorRaw, total_authors: int) -> AuthorRole:
    if total_authors <= 1:
        return AuthorRole.sole
    role = author.role_hint
    if role in (AuthorRole.first, AuthorRole.last, AuthorRole.corresponding):
        return role
    if author.author_position == 1:
        return AuthorRole.first
    if author.author_position == total_authors:
        return AuthorRole.last
    return AuthorRole.coauthor


def _make_t4_trace(
    candidate: CitingCandidate,
    author: CitingAuthorRaw,
    role: AuthorRole,
    honor_title: str,
    verification_url: str,
) -> DecisionTraceEvent:
    name_slug = _norm(author.name).replace(" ", "_")
    return DecisionTraceEvent(
        trace_id=f"TR-B4-{candidate.citing_work_id}-{name_slug}",
        target_work_id=candidate.target_work_id,
        citing_work_id=candidate.citing_work_id,
        trigger_code=TriggerCode.T4_Prestige_Verification,
        observed_gap=(
            f"施引论文 {candidate.citing_work_id} 的作者 {author.name}"
            f"（顺位 {author.author_position}）达到高声望核验条件"
            f"（h_index={author.h_index}, cited_by_count={author.cited_by_count}）。"
        ),
        action_taken=(
            f"按作者顺位 {role.value} 核验其学术身份与头衔，"
            "并锁定共同作者克制表述约束（team_phrasing_required）。"
        ),
        action_result=f"核验头衔：{honor_title}；核验来源：{verification_url}。",
        conclusion_delta=(
            f"若缺失此身份核验，报告可能将 {author.name} 误写为个人显性评价，"
            "违反共同作者克制边界（R3），或遗漏该团队给出的正向引用证据。"
        ),
    )


def _openalex_author_url(author: CitingAuthorRaw) -> str:
    raw = (author.openalex_author_id or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw
    if re.match(r"^A\d+$", raw, re.IGNORECASE):
        return f"https://openalex.org/{raw.upper()}"
    if raw:
        return f"https://openalex.org/{raw}"
    search = _norm(author.name).replace(" ", "+")
    return f"https://openalex.org/authors?search={search}"


def _cached_lookup(cache: SQLiteCache, namespace: str, url: str, fetch):
    key = cache.make_key(url)
    try:
        cached = cache.get(namespace, key)
    except CacheMissInReplayError:
        return {}
    # Old Wikidata requests cached blocked requests as {}. Real misses have a
    # search or entities field. Keep historical caches immutable during replay.
    wikidata = namespace.startswith("prestige_wd_")
    if cached is None or (not cached and wikidata and not cache.replay_only):
        if wikidata and cache in _wd_blocked:
            return {}
        try:
            cached = fetch(url)
        except httpx.HTTPStatusError as exc:
            if wikidata and exc.response.status_code in (403, 429):
                _wd_blocked.add(cache)
                logging.getLogger(__name__).warning(
                    "Wikidata HTTP %s，本次调研停止追加查询。", exc.response.status_code
                )
            return {}
        except (httpx.HTTPError, ValueError):
            return {}
        cache.set(namespace, key, cached)
    return cached


def _fetch_oa_author_ids(url: str) -> dict:
    _OA_LIMITER.wait()
    params = {}
    if api_key := os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = api_key
    resp = httpx.get(url, params=params or None, headers={"User-Agent": _USER_AGENT}, timeout=8)
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()
    data = resp.json()
    ids = data.get("ids") if isinstance(data, dict) else {}
    return {"ids": ids if isinstance(ids, dict) else {}}


def _fetch_wikidata_json(url: str) -> dict:
    _WD_LIMITER.wait()
    resp = httpx.get(url, headers={"User-Agent": _USER_AGENT}, timeout=3.5)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or not ("entities" in data or "search" in data):
        raise ValueError("Invalid Wikidata response")
    return data


def _fetch_acl_directory(url: str) -> dict:
    response = httpx.get(url, headers={"User-Agent": _USER_AGENT}, timeout=12)
    response.raise_for_status()
    html = BeautifulSoup(response.content, "html.parser")
    directory = {}
    # Only use entries with an explicit institution. Older name-only lists
    # cannot establish which person a citation belongs to.
    for item in html.select(".mw-parser-output > ul > li"):
        institution = item.select_one("ul > li")
        year = item.find_previous("h2")
        if not institution or not year or not re.fullmatch(r"\d{4} Fellows", year.get_text(strip=True)):
            continue
        name = " ".join(item.find_all(string=True, recursive=False)).strip()
        org = institution.get_text(" ", strip=True)
        if name and org and not org.startswith("For "):
            directory.setdefault(_name_key(name), []).append([name, org, year.get_text(strip=True)[:4]])
    if not directory:
        raise ValueError("No ACL directory entries with affiliations")
    return directory


def load_acl_directory(cache: SQLiteCache) -> dict:
    return _cached_lookup(cache, "acl_fellows", _ACL_URL, _fetch_acl_directory)


_ORG_STOPWORDS = {"of", "at", "the", "and", "in", "for", "on", "de", "la", "du", "des"}


def _affiliation_matches_org(affiliation: str, org: str) -> bool:
    # Ignore prepositions, never drop an identifying token or match a suffix
    # such as "Washington University" inside "George Washington University".
    def tokens(value: str) -> list[str]:
        return [t for t in re.findall(r"[^\W_]+", _norm(value)) if t not in _ORG_STOPWORDS]

    for source in re.split(r"\s+and\s+|[;/]", _norm(org)):
        target = tokens(source)
        if len(target) < 2:
            continue
        for clause in re.split(r"\s+and\s+|[;,/|]", _norm(affiliation)):
            actual = tokens(clause)
            if actual == target or (
                actual[: len(target)] == target and actual[len(target)] in {"usa", "uk", "china"}
            ):
                return True
    return False


def _match_acl_directory(author: CitingAuthorRaw, directory: dict) -> dict | None:
    entries = directory.get(_name_key(author.name), [])
    if len(entries) != 1 or not author.affiliation:
        return None
    name, org, year = entries[0]
    if len(_name_key(name).split()) < 2 or not _affiliation_matches_org(author.affiliation, org):
        return None
    return {
        "honor_title": "ACL Fellow",
        "verification_source_type": "acl_directory",
        "official_verification_url": f"{_ACL_URL}#{year}_Fellows",
        "verification_note": f"{year} ACL Fellows · {name} · {org}",
    }


def _extract_qid(value: str | None) -> str:
    if not value or not isinstance(value, str):
        return ""
    m = re.search(r"\b(Q\d+)\b", value.strip(), re.IGNORECASE)
    return m.group(1).upper() if m else ""


def _extract_orcid_digits(value: str | None) -> str:
    if not value or not isinstance(value, str):
        return ""
    m = re.search(r"((?:\d{4}-){3}\d{3}[\dX])", value, re.IGNORECASE)
    return m.group(1).upper() if m else ""


def _claim_entity_ids(claims: dict, prop: str) -> list[str]:
    qids: list[str] = []
    for statement in claims.get(prop) or []:
        mainsnak = statement.get("mainsnak") or {}
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("id"), str):
            qids.append(val["id"])
    return list(dict.fromkeys(qids))


def _claim_string_values(claims: dict, prop: str) -> list[str]:
    values: list[str] = []
    for statement in claims.get(prop) or []:
        mainsnak = statement.get("mainsnak") or {}
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, str) and val.strip():
            values.append(val.strip())
    return values


def _verify_wikidata_prestige(
    author: CitingAuthorRaw,
    cache: SQLiteCache,
) -> tuple[str, str, str] | None:
    """Actively verify academic fellowships, Turing/Nobel awards, or academy memberships via Wikidata."""
    if len(_name_key(author.name).split()) < 2:
        return None
    qid = ""
    orcid = ""
    raw_oa = (author.openalex_author_id or "").strip()
    oa_short = raw_oa.rsplit("/", 1)[-1].upper() if raw_oa else ""
    if re.fullmatch(r"A\d+", oa_short):
        oa_url = f"https://api.openalex.org/authors/{oa_short}?select=id,ids"
        oa_ids = _cached_lookup(cache, "prestige_oa_ids", oa_url, _fetch_oa_author_ids).get("ids") or {}
        qid = _extract_qid(oa_ids.get("wikidata"))
        orcid = _extract_orcid_digits(oa_ids.get("orcid"))

    candidate_qids: list[str] = [qid] if qid else []
    linked_from_oa = bool(qid)
    if not candidate_qids:
        search_url = (
            "https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en&limit=4&search="
            + quote(author.name.strip(), safe="")
        )
        search_data = _cached_lookup(cache, "prestige_wd_search", search_url, _fetch_wikidata_json)
        for item in (search_data.get("search") or [])[:4]:
            cand_id = _extract_qid(item.get("id"))
            if cand_id:
                candidate_qids.append(cand_id)

    if not candidate_qids:
        return None

    ent_url = (
        "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=labels|descriptions|claims"
        "&languages=en|zh&ids=" + "|".join(candidate_qids[:4])
    )
    entities = (
        _cached_lookup(cache, "prestige_wd_entities", ent_url, _fetch_wikidata_json).get("entities") or {}
    )
    author_affil_tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{4,}", _norm(author.affiliation))
        if tok not in {"university", "institute", "department", "school", "college", "laboratory", "center"}
    }

    verified_qid = ""
    award_qids: list[str] = []
    academy_qids: list[str] = []
    for cid in candidate_qids[:4]:
        entity = entities.get(cid) or {}
        claims = entity.get("claims") or {}
        if not claims:
            continue
        # Must be an instance of human (Q5)
        if "Q5" not in _claim_entity_ids(claims, "P31"):
            continue
        label_en = ((entity.get("labels") or {}).get("en") or {}).get("value", "")
        if label_en and _name_key(label_en) != _name_key(author.name) and not linked_from_oa:
            continue
        wd_orcids = {_extract_orcid_digits(v) for v in _claim_string_values(claims, "P496")}
        wd_orcids.discard("")
        if orcid and wd_orcids and orcid not in wd_orcids:
            continue
        if not linked_from_oa and not (orcid and orcid in wd_orcids):
            desc_en = ((entity.get("descriptions") or {}).get("en") or {}).get("value", "")
            if not _CS_RESEARCH_DESC_RE.search(desc_en):
                continue
            if not author_affil_tokens:
                continue
            if author_affil_tokens:
                # Cross-check employer/affiliation labels or description if affiliation is known
                emp_qids = (_claim_entity_ids(claims, "P108") + _claim_entity_ids(claims, "P1416"))[:6]
                emp_text = desc_en.lower()
                if emp_qids:
                    emp_url = (
                        "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=labels"
                        "&languages=en&ids=" + "|".join(emp_qids)
                    )
                    emp_ents = (
                        _cached_lookup(cache, "prestige_wd_labels", emp_url, _fetch_wikidata_json).get(
                            "entities"
                        )
                        or {}
                    )
                    emp_text += " " + " ".join(
                        (((e.get("labels") or {}).get("en") or {}).get("value", "")).lower()
                        for e in emp_ents.values()
                    )
                if not any(re.search(rf"\b{re.escape(tok)}\b", emp_text) for tok in author_affil_tokens):
                    continue

        p166 = _claim_entity_ids(claims, "P166")
        p463 = _claim_entity_ids(claims, "P463")
        if not p166 and not p463:
            continue
        verified_qid = cid
        award_qids = p166[:15]
        academy_qids = p463[:10]
        break

    if not verified_qid:
        return None

    lookup_ids = list(dict.fromkeys([*award_qids, *academy_qids]))[:20]
    if not lookup_ids:
        return None
    lbl_url = (
        "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=labels"
        "&languages=en|zh&ids=" + "|".join(lookup_ids)
    )
    lbl_entities = (
        _cached_lookup(cache, "prestige_wd_labels", lbl_url, _fetch_wikidata_json).get("entities") or {}
    )

    honors: list[str] = []
    for aid in award_qids:
        labels = (lbl_entities.get(aid) or {}).get("labels") or {}
        en_val = (labels.get("en") or {}).get("value", "")
        zh_val = (labels.get("zh") or {}).get("value", "")
        candidate_label = en_val or zh_val
        if candidate_label and _RECOGNIZED_AWARD_PATTERNS.search(f"{en_val} {zh_val}"):
            honors.append(candidate_label)
    for mid in academy_qids:
        labels = (lbl_entities.get(mid) or {}).get("labels") or {}
        en_val = (labels.get("en") or {}).get("value", "")
        zh_val = (labels.get("zh") or {}).get("value", "")
        if _RECOGNIZED_ACADEMY_PATTERNS.search(f"{en_val} {zh_val}"):
            if "中国科学院" in zh_val or "chinese academy of sciences" in en_val.lower():
                honors.append("中国科学院院士")
            elif "中国工程院" in zh_val or "chinese academy of engineering" in en_val.lower():
                honors.append("中国工程院院士")
            else:
                honors.append(f"Member of {en_val}" if en_val else zh_val)

    honors = list(dict.fromkeys(honors))
    if not honors:
        return None
    honor_str = " / ".join(honors[:3])
    wd_url = f"https://www.wikidata.org/wiki/{verified_qid}"
    snippet = f"Wikidata 实体 {verified_qid} 的奖项与学术组织成员记录为 {honor_str}"
    return wd_url, honor_str, snippet


def _s2_homepage(url: str) -> dict:
    _S2_LIMITER.wait()
    headers = {"x-api-key": key} if (key := os.environ.get("S2_API_KEY")) else {}
    response = httpx.get(url, headers=headers, timeout=10, follow_redirects=False)
    if response.status_code == 404:
        return {}
    if response.status_code != 200:
        response.raise_for_status()
        return {}
    profile = response.json()
    homepage = profile.get("homepage") if isinstance(profile, dict) else None
    return {"homepage": homepage} if isinstance(homepage, str) and homepage else {}


def _academic_host(url: str) -> str:
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
            return ""
        host = (parsed.hostname or "").lower()
    except ValueError:
        return ""
    if (
        host.endswith((".edu", ".org"))
        or re.search(r"\.(?:edu|ac)\.[a-z]{2}$", host)
        or any(host == domain or host.endswith("." + domain) for domain in _TRUSTED_RESEARCH_DOMAINS)
    ):
        return host
    return ""


def _fetch_homepage(url: str) -> dict:
    start_host = _academic_host(url)
    for _ in range(4):
        if not start_host or _academic_host(url) != start_host:
            return {}
        response = httpx.get(url, timeout=10, follow_redirects=False)
        if response.has_redirect_location:
            url = urljoin(url, response.headers["location"])
            continue
        if response.status_code == 404:
            return {}
        if response.status_code != 200:
            response.raise_for_status()
            return {}
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            return {}
        length = response.headers.get("content-length", "").strip()
        if length.isascii() and length.isdecimal() and int(length) > _HOMEPAGE_MAX_BYTES:
            return {}
        if len(response.content) > _HOMEPAGE_MAX_BYTES:
            return {}
        soup = BeautifulSoup(response.text, "html.parser")
        return {"url": url, "text": soup.get_text(" ", strip=True)}
    return {}


def _s2_author_profile(url: str) -> dict:
    _S2_LIMITER.wait()
    headers = {"x-api-key": key} if (key := os.environ.get("S2_API_KEY")) else {}
    response = httpx.get(url, headers=headers, timeout=10, follow_redirects=False)
    if response.status_code == 404:
        return {}
    if response.status_code != 200:
        response.raise_for_status()
        return {}
    data = response.json()
    return data if isinstance(data, dict) else {}


def _resolve_abbreviated_variants(
    author: CitingAuthorRaw,
    cache: SQLiteCache,
    byline: tuple[str, ...] = (),
) -> tuple[list[str], str, bool]:
    """Expand initialed author names (e.g., 'A. Waibel') via S2/DBLP author records and paper affiliation context."""
    parts = _name_key(author.name).split()
    has_initial_first = len(parts) >= 2 and len(parts[0]) == 1
    affil = author.affiliation.strip()
    byline_match = False

    expanded_names: list[str] = []
    if has_initial_first and author.s2_author_id:
        endpoint = (
            "https://api.semanticscholar.org/graph/v1/author/"
            + quote(author.s2_author_id, safe="")
            + "?fields=name,affiliations,externalIds"
        )
        profile = _cached_lookup(cache, "s2_author_profile", endpoint, _s2_author_profile)
        raw_candidates: list[str] = []
        if isinstance(profile.get("name"), str):
            raw_candidates.append(profile["name"])
        dblp_names = (profile.get("externalIds") or {}).get("DBLP") or []
        if isinstance(dblp_names, list):
            raw_candidates.extend(n for n in dblp_names if isinstance(n, str))
        first_initial, last_token = parts[0][0], parts[-1]
        seen_raw: set[str] = set()
        for raw_cand in raw_candidates:
            cleaned = re.sub(r"\s+", " ", re.sub(r"\s+\d{3,4}$", "", raw_cand.strip())).strip()
            ckey = _name_key(cleaned)
            cparts = ckey.split()
            raw_fold = cleaned.casefold()
            if (
                len(cparts) >= 2
                and len(cparts[0]) > 1
                and cparts[0][0] == first_initial
                and cparts[-1] == last_token
                and raw_fold not in seen_raw
            ):
                seen_raw.add(raw_fold)
                expanded_names.append(cleaned)
        if not affil and isinstance(profile.get("affiliations"), list):
            affil = ", ".join(str(a).strip() for a in profile["affiliations"] if str(a).strip())

    if not affil:
        # Require a dedicated byline for the named author. A team majority
        # cannot establish an individual's employer.
        for line in byline:
            for full_name in [*expanded_names, author.name]:
                match = re.match(_name_pattern(full_name) + r"\s+([^,;@\d]{4,90})", line, re.IGNORECASE)
                if not match:
                    continue
                institution = re.match(
                    r"((?:[\w.ÖÄÜöäüß'-]+ ){1,6}(?:University|Institute of Technology|Research Center))\b",
                    match[1],
                    re.IGNORECASE,
                )
                if institution:
                    affil = institution[1]
                    byline_match = True
                    break
            if byline_match:
                break

    # Prefer full formal given names without middle initials first (e.g., 'Alexander Waibel'
    # before 'Alexander H. Waibel' before 'Alex Waibel') so Wikidata search matches cleanly.
    def _variant_rank(name: str) -> tuple[int, int, int]:
        tokens = name.replace(".", " ").split()
        has_middle_initial = any(len(tok) == 1 for tok in tokens[1:-1])
        return (-len(tokens[0]), int(has_middle_initial), -len(name))

    expanded_names.sort(key=_variant_rank)
    return expanded_names, affil, byline_match


def _format_multi_fellow_title(raw_title: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw_title).strip().rstrip(",;/")
    cleaned = re.sub(r"\s*,\s*", ", ", cleaned)
    cleaned = re.sub(r"\s*/\s*", " / ", cleaned)
    return cleaned


def _verify_official_homepage(
    author: CitingAuthorRaw,
    cache: SQLiteCache,
    *,
    legacy_frozen: bool = False,
) -> tuple[str, str, str] | None:
    """Read an academic URL supplied by the source or by a known S2 author profile."""
    min_h = 45 if legacy_frozen else _H_INDEX_THRESHOLD
    min_cite = 8000 if legacy_frozen else _CITED_BY_THRESHOLD
    if (author.h_index or 0) < min_h and (author.cited_by_count or 0) < min_cite:
        return None
    match = re.search(r"https://[^\s,;)]+", author.affiliation)
    url = match.group().rstrip(".") if match else ""
    if not url and author.s2_author_id:
        endpoint = (
            "https://api.semanticscholar.org/graph/v1/author/"
            + quote(author.s2_author_id, safe="")
            + "?fields=homepage"
        )
        url = _cached_lookup(cache, "s2_author_homepage", endpoint, _s2_homepage).get("homepage", "")
    if not _academic_host(url):
        return None
    cached = _cached_lookup(cache, "official_homepage", url, _fetch_homepage)
    text = cached.get("text", "")
    if not text:
        return None
    author_pattern = _name_pattern(author.name)
    title = (
        r"(?P<title>\b(?:ACL|IEEE|ACM|AAAI|ISCA)\s+Fellow\b|"
        r"\bFellow of (?:the )?(?:ACL|IEEE|ACM|AAAI|ISCA)\b|"
        r"(?:中国科学院|中国工程院)院士)"
    )
    relationship = (
        r"(?:\s*(?:[,，:：–—]|是|为)\s*|"
        r"\s+(?:(?:is|was|became)\s+|(?:has been|was) (?:elected|named)\s+))"
    )
    attribution = re.search(
        author_pattern + relationship + r"(?:an?\s+)?" + title,
        text,
        re.IGNORECASE,
    )
    if attribution:
        return cached.get("url", url), attribution.group("title"), attribution.group()

    if not legacy_frozen and re.search(author_pattern, text, re.IGNORECASE):
        multi_title = (
            r"(?P<title>\b(?:ACL|IEEE|ACM|AAAI|ISCA)\s+Fellow\b|"
            r"\bFellow of (?:the )?(?:ACL|IEEE|ACM|AAAI|ISCA)"
            r"(?:\s*(?:,|/|and)\s*(?:the\s+)?(?:ACL|IEEE|ACM|AAAI|ISCA)\b)*|"
            r"(?:中国科学院|中国工程院)院士)"
        )
        parts = [p for p in author.name.replace(".", " ").split() if not p.isdecimal()]
        last_name = parts[-1] if parts else ""
        surname_mentions = re.findall(rf"\b[A-Z][\w-]+(?:\s+[A-Z]\.)?\s+{re.escape(last_name)}\b", text)
        ambiguous = any(not re.fullmatch(author_pattern, n, re.IGNORECASE) for n in surname_mentions)
        if len(last_name) >= 2 and not ambiguous and re.match(r"\s*" + author_pattern, text, re.IGNORECASE):
            honorific_bio = re.search(
                rf"\b(?:Dr\.?|Prof\.?|Professor)\s+{re.escape(last_name)}\b"
                + relationship
                + r"(?:an?\s+)?"
                + multi_title,
                text[:500],
                re.IGNORECASE,
            )
            if honorific_bio:
                return (
                    cached.get("url", url),
                    _format_multi_fellow_title(honorific_bio.group("title")),
                    re.sub(r"\s+", " ", honorific_bio.group()).strip(),
                )
        header_bio = re.search(
            author_pattern + r"(?:\s+[A-Z][A-Za-z.-]*){0,6}\s+(?:Professor|Chair)\s+" + multi_title,
            text,
        )
        if header_bio:
            return (
                cached.get("url", url),
                _format_multi_fellow_title(header_bio.group("title")),
                re.sub(r"\s+", " ", header_bio.group()).strip(),
            )
    return None


def verify_notable_authors(
    candidate: CitingCandidate,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    *,
    legacy_frozen: bool = False,
    watchlist_scholars: list[str] | None = None,
    acl_directory: dict | None = None,
    byline: tuple[str, ...] = (),
) -> tuple[list[NotableAuthor], list[DecisionTraceEvent]]:
    """Verify high-prestige authors via static snapshot, Wikidata, official homepage, and metric triggers."""
    snapshot = _load_snapshot(fellows_snapshot_path)
    scholars: list[dict] = snapshot.get("scholars", [])
    total_authors = len(candidate.authors)
    watchlist_keys = {_name_key(n) for n in (watchlist_scholars or []) if _name_key(n)}

    notable: list[NotableAuthor] = []
    traces: list[DecisionTraceEvent] = []

    for author in candidate.authors:
        role = _resolve_role(author, total_authors)
        team_phrasing = role != AuthorRole.sole

        matched = _match_acl_directory(author, acl_directory or {}) or _match_scholar(author, scholars)
        if matched is not None:
            honor = matched.get("honor_title", "领域会士")
            url = matched.get("official_verification_url", "")
            if not url.startswith(("http://", "https://")):
                url = "https://www.aclweb.org/aclwiki/ACL_Fellows"
            snippet = matched.get("verification_note", "Listed in the official fellows directory.")
            if matched.get("_needs_affiliation_review"):
                snippet += "（作者机构字段为空，机构待复核。）"
            notable.append(
                NotableAuthor(
                    name=author.name,
                    author_role=role,
                    affiliation=author.affiliation,
                    honor_title=honor,
                    verification_source_type=matched.get(
                        "verification_source_type", "static_fellow_snapshot"
                    ),
                    verification_url=url,
                    verification_snippet=snippet,
                    team_phrasing_required=team_phrasing,
                )
            )
            traces.append(_make_t4_trace(candidate, author, role, honor, url))
            continue

        high_h = author.h_index is not None and author.h_index >= _H_INDEX_THRESHOLD
        high_cite = author.cited_by_count is not None and author.cited_by_count >= _CITED_BY_THRESHOLD
        in_watchlist = _name_key(author.name) in watchlist_keys
        if high_h or high_cite or in_watchlist:
            probe_authors = [author]
            byline_match = False
            if not legacy_frozen:
                name_parts = _name_key(author.name).split()
                if (len(name_parts) >= 2 and len(name_parts[0]) == 1) or not author.affiliation.strip():
                    expanded_names, resolved_affil, byline_match = _resolve_abbreviated_variants(
                        author, cache, byline
                    )
                    if expanded_names:
                        probe_authors = [
                            author.model_copy(
                                update={
                                    "name": full_name,
                                    "affiliation": resolved_affil or author.affiliation,
                                }
                            )
                            for full_name in expanded_names
                        ]
                        # Check ACL directory and static snapshot again once abbreviated name is expanded
                        for probe in probe_authors:
                            matched_exp = _match_acl_directory(probe, acl_directory or {}) or _match_scholar(
                                probe, scholars
                            )
                            if matched_exp is not None and not matched_exp.get("_needs_affiliation_review"):
                                honor = matched_exp.get("honor_title", "领域会士")
                                url = matched_exp.get("official_verification_url", "")
                                if not url.startswith(("http://", "https://")):
                                    url = "https://www.aclweb.org/aclwiki/ACL_Fellows"
                                snippet = matched_exp.get(
                                    "verification_note", "Listed in the official fellows directory."
                                )
                                snippet += f"（缩写署名 {author.name} 对应作者档案 {probe.name}）"
                                if byline_match:
                                    snippet += "（机构由本人署名行佐证。）"
                                notable.append(
                                    NotableAuthor(
                                        name=author.name,
                                        author_role=role,
                                        affiliation=author.affiliation,
                                        honor_title=honor,
                                        verification_source_type=matched_exp.get(
                                            "verification_source_type", "static_fellow_snapshot"
                                        ),
                                        verification_url=url,
                                        verification_snippet=snippet,
                                        team_phrasing_required=team_phrasing,
                                    )
                                )
                                traces.append(_make_t4_trace(candidate, author, role, honor, url))
                                break
                        else:
                            matched_exp = None
                        if matched_exp is not None:
                            continue
                    elif resolved_affil and not author.affiliation.strip():
                        probe_authors = [author.model_copy(update={"affiliation": resolved_affil})]

                wikidata = None
                resolved_wd_name = ""
                for probe in probe_authors:
                    wikidata = _verify_wikidata_prestige(probe, cache)
                    if wikidata:
                        resolved_wd_name = probe.name
                        break
                if wikidata:
                    url, honor, snippet = wikidata
                    if resolved_wd_name and resolved_wd_name != author.name:
                        snippet += f"（缩写署名 {author.name} 对应作者档案 {resolved_wd_name}）"
                    if byline_match:
                        snippet += "（机构由本人署名行佐证）"
                    notable.append(
                        NotableAuthor(
                            name=author.name,
                            author_role=role,
                            affiliation=author.affiliation,
                            honor_title=honor,
                            verification_source_type="wikidata_verified",
                            verification_url=url,
                            verification_snippet=snippet,
                            team_phrasing_required=team_phrasing,
                        )
                    )
                    traces.append(_make_t4_trace(candidate, author, role, honor, url))
                    continue

            homepage = None
            for probe in probe_authors:
                homepage = _verify_official_homepage(probe, cache, legacy_frozen=legacy_frozen)
                if homepage:
                    break
            if homepage:
                url, honor, snippet = homepage
                notable.append(
                    NotableAuthor(
                        name=author.name,
                        author_role=role,
                        affiliation=author.affiliation,
                        honor_title=honor,
                        verification_source_type="official_homepage",
                        verification_url=url,
                        verification_snippet=snippet,
                        team_phrasing_required=team_phrasing,
                    )
                )
                traces.append(_make_t4_trace(candidate, author, role, honor, url))
                continue

            if not (high_h or high_cite):
                continue

            honor = "高指标活跃学者（未命中本地会士快照）"
            if not author.openalex_author_id and author.s2_author_id:
                url = "https://www.semanticscholar.org/author/" + quote(author.s2_author_id, safe="")
                source_label = "Semantic Scholar "
            else:
                url = _openalex_author_url(author)
                source_label = "OpenAlex " if author.openalex_author_id else ""
            notable.append(
                NotableAuthor(
                    name=author.name,
                    author_role=role,
                    affiliation=author.affiliation,
                    honor_title=honor,
                    verification_source_type="openalex_metric_only",
                    verification_url=url,
                    verification_snippet=(
                        f"{source_label}h_index={author.h_index}, cited_by_count={author.cited_by_count}"
                    ),
                    team_phrasing_required=team_phrasing,
                )
            )
            traces.append(_make_t4_trace(candidate, author, role, honor, url))

    return notable, traces
