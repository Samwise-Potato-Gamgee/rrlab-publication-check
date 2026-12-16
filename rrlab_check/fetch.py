"""Download OpenAlex and Crossref answers, saving every raw response to disk."""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests
from dotenv import load_dotenv

from . import config
from .clean import clean_doi, clean_name, clean_ror, clean_title, is_karsten_berns, normalize_work
from .config import (
    AFFILIATION_KEYWORDS,
    ALLOWED_YEARS,
    AUTHOR_SEARCH_TERM,
    CROSSREF_BASE,
    CROSSREF_DELAY,
    FETCH_YEARS,
    MAX_COST_USD,
    MAX_RETRIES,
    NEW_ROR,
    OLD_ROR,
    OPENALEX_BASE,
    REQUEST_TIMEOUT,
    TARGET_YEARS,
)
from .database import (
    affiliation_ok,
    affiliation_text,
    find_lookup_work,
    load_json,
    read_golden_csv,
    read_neighbours_csv,
    short_id,
)
from .match import RULE_SETS, analyze

OPENALEX_COST = 0.0
LAST_CROSSREF_TIME = 0.0


class ApiStatusError(Exception):
    """Error carrying an HTTP status code from an API request."""


def api_key_headers():
    """Return OpenAlex authorization headers without logging the key."""
    load_dotenv(config.ROOT / ".env")
    key = os.getenv("OPENALEX_API_KEY")
    if not key:
        return {}
    return {"Authorization": f"Bearer {key}"}


def request_json(session, url, params, headers, allow_404=False):
    """Perform one GET request with retries on 429 and 5xx responses."""
    wait = 2.0
    for attempt in range(MAX_RETRIES):
        response = session.get(
            url, params=params, headers=headers, timeout=REQUEST_TIMEOUT
        )
        if response.status_code == 200:
            return response.json()
        if response.status_code == 404 and allow_404:
            return {"_not_found": True, "_status": 404}
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < MAX_RETRIES - 1:
                time.sleep(wait)
                wait *= 2
                continue
        raise ApiStatusError(response.status_code, f"request failed: {response.status_code}")
    raise ApiStatusError(0, "request failed after retries")


def add_cost(data):
    """Add OpenAlex meta.cost_usd to the running cost and enforce the limit."""
    global OPENALEX_COST
    meta = data.get("meta") if isinstance(data, dict) else None
    if isinstance(meta, dict) and meta.get("cost_usd") is not None:
        OPENALEX_COST += float(meta["cost_usd"])
        if OPENALEX_COST > MAX_COST_USD:
            raise RuntimeError(
                f"OpenAlex cost {OPENALEX_COST:.4f} USD exceeded limit {MAX_COST_USD:.2f}"
            )


def fetch_pages(session, url, params, headers, out_dir, prefix, refresh=False):
    """Fetch all cursor pages for an endpoint and save raw answers."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if refresh:
        for old in out_dir.glob(f"{prefix}_page*.json"):
            old.unlink()
    cursor = "*"
    page = 1
    results = []
    while True:
        path = out_dir / f"{prefix}_page{page}.json"
        if path.exists() and not refresh:
            data = load_json(path)
        else:
            query = dict(params)
            query["per_page"] = 100
            query["cursor"] = cursor
            data = request_json(session, url, query, headers)
            path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        add_cost(data)
        results.append(data)
        next_cursor = (data.get("meta") or {}).get("next_cursor")
        if not next_cursor:
            break
        cursor = next_cursor
        page += 1
    return results


def kept_author_raws(author_pages):
    """Return author records whose name and affiliation fit the task."""
    kept = []
    for data in author_pages:
        for raw in data.get("results") or []:
            if not is_karsten_berns(raw.get("display_name"), affiliation_text(raw)):
                continue
            if not affiliation_ok(raw):
                continue
            kept.append(raw)
    return kept


def author_pages_to_records(author_pages):
    """Return simple dictionaries for all author search results."""
    records = []
    for data in author_pages:
        for raw in data.get("results") or []:
            records.append(
                {
                    "id": raw.get("id") or "",
                    "display_name": raw.get("display_name") or "",
                    "works_count": raw.get("works_count") or 0,
                }
            )
    return records


def fetch_authors(session, headers, out_dir, refresh):
    """Download the author search pages."""
    url = f"{OPENALEX_BASE}/authors"
    return fetch_pages(
        session, url, {"search": AUTHOR_SEARCH_TERM}, headers, out_dir, "authors", refresh
    )


def fetch_record_works(session, headers, out_dir, kept_records, refresh):
    """Download works pages for each kept author record and check counts."""
    all_works = {}
    works_by_record = {}
    for record in kept_records:
        author_id = record["id"]
        short = short_id(author_id)
        url = f"{OPENALEX_BASE}/works"
        years = "|".join(str(year) for year in FETCH_YEARS)
        params = {"filter": f"author.id:{short},publication_year:{years}"}
        pages = fetch_pages(
            session, url, params, headers, out_dir, f"works_{short}", refresh
        )
        count = pages[0].get("meta", {}).get("count") if pages else 0
        downloaded = sum(len(page.get("results") or []) for page in pages)
        if downloaded != count:
            raise RuntimeError(
                f"author {short}: downloaded {downloaded} works but meta.count is {count}"
            )
        record_ids = set()
        for page in pages:
            for raw in page.get("results") or []:
                work = normalize_work(raw)
                all_works[work["work_id"]] = work
                record_ids.add(work["work_id"])
        works_by_record[author_id] = record_ids
    return all_works, works_by_record


def check_sanity(kept_records, all_works, works_by_record):
    """Check the observed 2023-2025 work counts against the expected sanity values."""
    if not kept_records:
        raise RuntimeError("no kept author records found")
    main = max(
        kept_records,
        key=lambda item: (item.get("works_count") or 0, len(works_by_record.get(item["id"], set())), item["id"]),
    )
    main_ids = works_by_record.get(main["id"], set())
    main_count = sum(
        1
        for wid in main_ids
        if all_works[wid].get("publication_year") in TARGET_YEARS
    )
    all_ids = set()
    for author_id, ids in works_by_record.items():
        all_ids.update(ids)
    all_count = sum(
        1
        for wid in all_ids
        if all_works[wid].get("publication_year") in TARGET_YEARS
    )
    print(f"Sanity check: main={main_count} (seen {config.SANITY_MAIN_COUNT}), all={all_count} (seen {config.SANITY_ALL_COUNT})")
    if abs(main_count - config.SANITY_MAIN_COUNT) > config.SANITY_TOLERANCE:
        raise RuntimeError(
            f"main record has {main_count} works for 2023-2025, expected about {config.SANITY_MAIN_COUNT}"
        )
    if abs(all_count - config.SANITY_ALL_COUNT) > config.SANITY_TOLERANCE:
        raise RuntimeError(
            f"all records have {all_count} works for 2023-2025, expected about {config.SANITY_ALL_COUNT}"
        )


def fetch_lookup(session, headers, out_dir, golden, query_kind, query_value, corpus, refresh):
    """Fetch and save one second-lookup OpenAlex answer for a golden row."""
    gid = golden["golden_id"]
    path = out_dir / f"golden_{gid}_{query_kind}_{corpus}.json"
    if path.exists() and not refresh:
        data = load_json(path)
        if not data.get("_corpus_all_rejected"):
            add_cost(data)
        return data, False
    if query_kind == "doi":
        params = {"filter": f"doi:{query_value}", "per_page": 25}
    else:
        params = {"search": query_value, "per_page": 25}
    if corpus == "all":
        params["corpus"] = "all"
    try:
        data = request_json(session, f"{OPENALEX_BASE}/works", params, headers)
    except ApiStatusError as error:
        status = error.args[0] if error.args else 0
        if corpus == "all" and status in (400, 403, 404):
            data = {"_corpus_all_rejected": True, "_status": status}
        else:
            raise
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    if not data.get("_corpus_all_rejected"):
        add_cost(data)
    return data, bool(data.get("_corpus_all_rejected"))


def fetch_golden_lookups(session, headers, out_dir, golden_rows, unmatched_ids, refresh):
    """Run second lookups by DOI or cleaned title for unmatched golden rows."""
    rejected_all = False
    golden_by_id = {row["golden_id"]: row for row in golden_rows}
    for gid in sorted(unmatched_ids):
        golden = golden_by_id[gid]
        doi = clean_doi(golden.get("doi"))
        if doi:
            query_kind = "doi"
            query_value = doi
        else:
            query_kind = "title"
            query_value = clean_title(golden.get("title"))
        for corpus in ("default", "all"):
            data, rejected = fetch_lookup(
                session, headers, out_dir, golden, query_kind, query_value, corpus, refresh
            )
            if rejected and not rejected_all:
                rejected_all = True
                print(
                    "Notice: OpenAlex rejected corpus=all lookups; those lookups were skipped."
                )
    return rejected_all


def safe_name(value):
    """Return a filename-safe version of a DOI or identifier."""
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")


def crossref_request(session, url, params=None):
    """Perform a rate-limited Crossref GET request with retries."""
    global LAST_CROSSREF_TIME
    wait = 2.0
    for attempt in range(MAX_RETRIES):
        elapsed = time.time() - LAST_CROSSREF_TIME
        if elapsed < CROSSREF_DELAY:
            time.sleep(CROSSREF_DELAY - elapsed)
        response = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
        LAST_CROSSREF_TIME = time.time()
        if response.status_code == 200:
            return response.json()
        if response.status_code == 404:
            return {"_not_found": True, "_status": 404}
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < MAX_RETRIES - 1:
                time.sleep(wait)
                wait *= 2
                continue
        raise ApiStatusError(response.status_code, f"crossref request failed: {response.status_code}")
    raise ApiStatusError(0, "crossref request failed after retries")


def strip_abstract(value):
    """Remove abstract fields recursively from a Crossref answer."""
    if isinstance(value, dict):
        value.pop("abstract", None)
        for item in value.values():
            strip_abstract(item)
    elif isinstance(value, list):
        for item in value:
            strip_abstract(item)
    return value


def fetch_crossref_dois(session, out_dir, dois, refresh):
    """Download Crossref records for a set of bare DOIs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for doi in sorted(dois):
        path = out_dir / f"doi_{safe_name(doi)}.json"
        if path.exists() and not refresh:
            continue
        url = f"{CROSSREF_BASE}/works/{quote(doi, safe='/')}"
        data = crossref_request(session, url)
        if data.get("_not_found"):
            data["_lookup_value"] = doi
        path.write_text(json.dumps(strip_abstract(data), indent=1), encoding="utf-8")


def fetch_crossref_bib(session, out_dir, golden_rows, unmatched_ids, refresh):
    """Download Crossref bibliographic searches for unmatched golden rows without DOI."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        gid = golden["golden_id"]
        if gid not in unmatched_ids:
            continue
        if clean_doi(golden.get("doi")):
            continue
        path = out_dir / f"golden_{gid}_bib.json"
        if path.exists() and not refresh:
            continue
        query = f"{golden.get('title')} {golden.get('first_author')}"
        data = crossref_request(
            session,
            f"{CROSSREF_BASE}/works",
            {"query.bibliographic": query, "rows": 3},
        )
        path.write_text(json.dumps(strip_abstract(data), indent=1), encoding="utf-8")


def fetch(refresh=False):
    """Download all needed OpenAlex and Crossref data and save it to disk."""
    global OPENALEX_COST
    OPENALEX_COST = 0.0
    start = time.time()
    headers = api_key_headers()
    openalex_dir = config.OPENALEX_RAW_DIR
    openalex_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    author_pages = fetch_authors(session, headers, openalex_dir, refresh)
    kept = kept_author_raws(author_pages)
    kept_records = author_pages_to_records(author_pages)
    kept_records = [item for item in kept_records if item["id"] in {k.get("id") for k in kept}]
    all_works, works_by_record = fetch_record_works(
        session, headers, openalex_dir, kept_records, refresh
    )
    check_sanity(kept_records, all_works, works_by_record)
    golden_rows = read_golden_csv(config.GOLDEN_PATH)
    neighbours = read_neighbours_csv(config.NEIGHBOURS_PATH)
    kept_ids = [record["id"] for record in kept_records]
    matches, _ = analyze(
        golden_rows,
        all_works,
        works_by_record,
        kept_ids,
        set(kept_ids),
        neighbours,
        {},
        RULE_SETS["full"],
    )
    matched_ids = {item["work_id"] for item in matches}
    matched_golden = {item["golden_id"] for item in matches if item["is_main"]}
    unmatched_ids = {
        row["golden_id"] for row in golden_rows if row["golden_id"] not in matched_golden
    }
    fetch_golden_lookups(
        session, headers, openalex_dir, golden_rows, unmatched_ids, refresh
    )
    golden_by_id = {row["golden_id"]: row for row in golden_rows}
    lookup_works = {}
    for gid in sorted(unmatched_ids):
        golden = golden_by_id[gid]
        doi = clean_doi(golden.get("doi"))
        query_kind = "doi" if doi else "title"
        query_value = doi if doi else clean_title(golden.get("title"))
        for corpus in ("default", "all"):
            path = openalex_dir / f"golden_{gid}_{query_kind}_{corpus}.json"
            if not path.exists():
                continue
            data = load_json(path)
            if data.get("_corpus_all_rejected"):
                continue
            raw_found = find_lookup_work(golden, query_kind, data.get("results") or [])
            if raw_found:
                lookup_works[gid] = normalize_work(raw_found)
                break
    unresolved_ids = unmatched_ids - set(lookup_works)
    crossref_session = requests.Session()
    dois = set()
    for author_id, work_ids in works_by_record.items():
        for wid in work_ids:
            work = all_works.get(wid)
            if not work:
                continue
            if work.get("publication_year") in TARGET_YEARS:
                doi = clean_doi(work.get("doi"))
                if doi:
                    dois.add(doi)
    for wid in matched_ids:
        work = all_works.get(wid)
        if work:
            doi = clean_doi(work.get("doi"))
            if doi:
                dois.add(doi)
    for work in lookup_works.values():
        doi = clean_doi(work.get("doi"))
        if doi:
            dois.add(doi)
    fetch_crossref_dois(
        crossref_session, config.CROSSREF_RAW_DIR, dois, refresh
    )
    fetch_crossref_bib(
        crossref_session, config.CROSSREF_RAW_DIR, golden_rows, unresolved_ids, refresh
    )
    elapsed = time.time() - start
    print(f"OpenAlex cost: ${OPENALEX_COST:.4f}")
    print(f"Fetch finished in {elapsed:.1f} seconds")
