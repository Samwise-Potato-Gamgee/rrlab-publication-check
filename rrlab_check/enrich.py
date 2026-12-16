"""Fetch topics and arXiv metadata separately and save raw answers."""
import csv
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

from . import config, database, fetch


def selected_work_ids(conn):
    """Return matched lab works plus extra works in the full rule set."""
    ids = set()
    for row in conn.execute(
        "SELECT DISTINCT work_id FROM matches WHERE rule_set = 'full' AND is_main = 1"
    ):
        ids.add(row["work_id"])
    for row in conn.execute(
        "SELECT DISTINCT work_id FROM findings WHERE rule_set = 'full' AND problem = 'extra'"
    ):
        if row["work_id"]:
            ids.add(row["work_id"])
    return sorted(ids)


def fetch_topics(conn):
    """Download topic fields for selected works in saved batches."""
    out_dir = config.RAW_DIR / "topics"
    out_dir.mkdir(parents=True, exist_ok=True)
    works = selected_work_ids(conn)
    batch_size = 50
    batches = [works[index:index + batch_size] for index in range(0, len(works), batch_size)]
    session = requests.Session()
    headers = fetch.api_key_headers()
    fetch.OPENALEX_COST = 0.0
    for number, batch in enumerate(batches, start=1):
        path = out_dir / f"topics_batch_{number}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            short_ids = [database.short_id(work_id) for work_id in batch]
            params = {
                "filter": "openalex_id:" + "|".join(short_ids),
                "select": "id,topics",
                "per-page": 100,
            }
            data = fetch.request_json(session, f"{config.OPENALEX_BASE}/works", params, headers)
            path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        fetch.add_cost(data)
        time.sleep(0.1)
    print(f"OpenAlex topics cost: {fetch.OPENALEX_COST:.4f} USD")
    return load_topics_map()


def load_topics_map():
    """Return a mapping from OpenAlex work ID to its topic list."""
    out_dir = config.RAW_DIR / "topics"
    mapping = {}
    if not out_dir.exists():
        return mapping
    for path in sorted(out_dir.glob("topics_batch_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data.get("results") or []:
            mapping[item.get("id") or ""] = item.get("topics") or []
    return mapping


def arxiv_ids(conn):
    """Return arXiv identifiers found in OpenAlex DOIs."""
    ids = set()
    for row in conn.execute("SELECT DISTINCT doi FROM openalex_works WHERE doi IS NOT NULL"):
        doi = str(row["doi"]).lower()
        match_obj = re.match(r"^https?://doi\.org/10\.48550/arxiv\.(.+)$", doi)
        if not match_obj:
            match_obj = re.match(r"^10\.48550/arxiv\.(.+)$", doi)
        if match_obj:
            ids.add(match_obj.group(1))
    return sorted(ids)


def parse_arxiv_entry(entry):
    """Turn one Atom entry into a small dictionary."""
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    raw_id = (entry.findtext("atom:id", default="", namespaces=namespace) or "").rstrip("/")
    short_id = raw_id.split("/abs/")[-1]
    title = " ".join((entry.findtext("atom:title", default="", namespaces=namespace) or "").split())
    authors = []
    for author in entry.findall("atom:author", namespace):
        name = (author.findtext("atom:name", default="", namespaces=namespace) or "").strip()
        if name:
            authors.append(name)
    published = entry.findtext("atom:published", default="", namespaces=namespace) or ""
    updated = entry.findtext("atom:updated", default="", namespaces=namespace) or ""
    return {
        "arxiv_id": short_id,
        "url": raw_id,
        "title": title,
        "authors": "; ".join(authors),
        "published_year": int(published[:4]) if published[:4].isdigit() else None,
        "updated_year": int(updated[:4]) if updated[:4].isdigit() else None,
    }


def fetch_arxiv():
    """Download arXiv entries for all arXiv DOIs and save raw XML and parsed JSON."""
    out_dir = config.RAW_DIR / "arxiv"
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = database.connect()
    ids = arxiv_ids(conn)
    conn.close()
    xml_path = out_dir / "response.xml"
    entries_path = out_dir / "entries.json"
    if xml_path.exists() and entries_path.exists():
        return json.loads(entries_path.read_text(encoding="utf-8"))
    if ids:
        url = "https://export.arxiv.org/api/query"
        headers = {"User-Agent": "rrlab-publication-check/1.0"}
        wait = 2.0
        response = None
        for attempt in range(config.MAX_RETRIES):
            response = requests.get(
                url,
                params={"id_list": ",".join(ids), "max_results": 100},
                headers=headers,
                timeout=config.REQUEST_TIMEOUT,
            )
            if response.status_code == 200:
                break
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < config.MAX_RETRIES - 1:
                    time.sleep(wait)
                    wait *= 2
                    continue
            response.raise_for_status()
        xml_path.write_text(response.text, encoding="utf-8")
    else:
        xml_path.write_text("<feed></feed>", encoding="utf-8")
    root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    entries = {}
    for entry in root.findall("atom:entry", namespace):
        parsed = parse_arxiv_entry(entry)
        base_id = re.sub(r"v\d+$", "", parsed["arxiv_id"])
        entries[base_id] = parsed
        entries[parsed["arxiv_id"]] = parsed
    entries_path.write_text(json.dumps(entries, indent=1), encoding="utf-8")
    return entries


def load_arxiv_entries():
    """Return saved arXiv entries keyed by identifier."""
    path = config.RAW_DIR / "arxiv" / "entries.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def ensure_audit_log():
    """Write the fixed audit record file if it does not exist."""
    path = config.DATA_DIR / "audit_log.csv"
    rows = [
        ("2026-12-16", "Scope fixed: the lab list, 2023-2025.", "Define the reference set.", "Bharath"),
        ("2026-12-16", "Reference list read from the lab page with AI help, then checked row by row.", "Build the reference list.", "Bharath"),
        ("2026-12-16", "Matching rules written on 2023-2024, then 2025 run once.", "Keep 2025 as a held-out check.", "Bharath, AI coding agent"),
        ("2026-12-16", "First simple version found 0 of 51, because lab titles end with a full stop. Replaced by a fair basic import, after the first 2025 run.", "Make the before and after comparison fair.", "Bharath, AI coding agent"),
        ("2026-12-16", "Counting changed, so that one paper is no longer counted several times.", "Remove duplicate counting.", "Bharath, AI coding agent"),
        ("2026-12-16", "Reasons for missing papers and Crossref years from title searches corrected, after the cases were checked one by one.", "Correct the findings after case review.", "Bharath, AI coding agent"),
        ("2026-12-16", "43 reference answers drafted with AI help, then all checked by hand.", "Reference answers are needed to measure the agent.", "Bharath"),
        ("2026-12-16", "Agent changed after 8 practice cases, before any real case was run: evidence by number, harder traps, more practice cases.", "Improve the agent before the main run.", "Bharath, AI coding agent"),
        ("2026-12-16", "First agent run: 25 of 63 right, 6 wrong, 32 passed on.", "first measurement.", "Bharath, AI coding agent"),
        ("2026-12-16", "A missing request timeout was added during that run, 55 failed requests were repeated, the rules stayed the same.", "technical fault.", "coding agent"),
        ("2026-12-16", "More than the planned 3 practice rounds were used before that run.", "the evidence format needed more tries.", "coding agent"),
        ("2026-12-16", "Agent changed after the first result was known: all lookups are now done by code, and a second model was added. The second runs are no longer a blind test.", "the agent judged without looking up the lab list.", "Bharath, AI coding agent"),
        ("2026-12-16", "Name check, one publisher entry and text encoding corrected after a review of the page.", "one paper had the wrong grade.", "Bharath, AI coding agent"),
        ("2026-12-16", "One extra paper was missing on the page, because the name check did not accept 'K. Berns'. Corrected, and the evidence check was applied again to the saved answers.", "The number of papers did not add up.", "Bharath, AI coding agent"),
        ("2026-12-16", "Simple comparison on the page corrected: one fixed answer per problem type for all 63 cases, 35 right instead of 47.", "The page and the README showed different numbers.", "Bharath, AI coding agent"),
    ]
    if path.exists():
        return path
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "what", "why", "who"])
        writer.writerows(rows)
    return path
