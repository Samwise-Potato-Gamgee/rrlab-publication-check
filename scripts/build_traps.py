"""Build trap and practice cases from saved publisher and OpenAlex data.
All cases are made by fixed rules and saved with evidence.
"""
import csv
import difflib
import json
import sys
from pathlib import Path
from urllib.parse import quote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rrlab_check import agent, clean, config, database, fetch, report


TRAP_RAW = config.RAW_DIR / "traps"
TRAP_OPENALEX = TRAP_RAW / "openalex"
TRAP_CROSSREF = TRAP_RAW / "crossref"
SEARCH_DIR = config.RAW_DIR / "agent_searches"
KEPT_WRONG_AUTHOR_DOIS = {
    "10.1002/1878-0261.13651",
    "10.1103/physrevd.109.092002",
    "10.70675/ca0d9bdcz4c5bz4d43zb8b7zad7fcdc9aa08",
    "10.2215/cjn.0000000000000184",
}
COLLEAGUE_WRONG_AUTHOR_DOIS = [
    "10.1016/j.compag.2024.109033",
    "10.18653/v1/2025.crac-1.14",
    "10.1016/j.artmed.2024.103012",
    "10.1007/978-3-031-89813-6_2",
]
PRACTICE_COLLEAGUE_DOIS = [
    "10.1007/s00138-023-01477-0",
    "10.1007/s11042-023-17070-6",
]
PRACTICE_REAL_2026_DOIS = [
    "10.3390/act15030145",
    "10.1109/ro-man72286.2026.11714937",
]
PRACTICE_BOTH_OK_DOIS = [
    "10.1007/978-3-030-89170-1_15",
    "10.1007/978-3-030-11292-9_39",
]
PRACTICE_MISSING_DOIS = [
    "10.1109/inmic56986.2022.9972912",
    "10.1002/nla.2113",
]
CASE_FIELDS = [
    "case_id",
    "problem",
    "title",
    "first_author",
    "lab_year",
    "openalex_year",
    "crossref_years",
    "venue",
    "doi",
    "openalex_url",
    "other_authors",
    "my_verdict",
    "my_comment",
    "correct_verdict",
    "how_built",
]


def load_json(path):
    """Read one JSON file from disk."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, data):
    """Write one JSON file with stable formatting."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def openalex_headers():
    """Return API headers with the key read from the environment."""
    return fetch.api_key_headers()


def work_year(work):
    """Return the publication year of a normalised work."""
    value = work.get("publication_year")
    return int(value) if value is not None else None


def first_year(message, key):
    """Return a Crossref date year from a message field."""
    return database.date_year(message, key)


def crossref_years_text(message):
    """Format Crossref issued, print and online years for one message."""
    parts = []
    for label, key in (
        ("issued", "issued"),
        ("print", "published-print"),
        ("online", "published-online"),
    ):
        year = database.date_year(message, key)
        if year is not None:
            parts.append(f"{label}={year}")
    return "; ".join(parts) if parts else "not in Crossref"


def all_crossref_years(message):
    """Return the non-empty Crossref year values for one message."""
    years = []
    for key in ("issued", "published-print", "published-online"):
        year = database.date_year(message, key)
        if year is not None:
            years.append(year)
    return years


def conference_year(message):
    """Return the conference year from Crossref assertion or event fields."""
    for entry in message.get("assertion") or []:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("name") or "").casefold()
        if "conference" in label and "year" in label:
            try:
                return int(str(entry.get("value")).strip())
            except (TypeError, ValueError):
                continue
    event = message.get("event") or {}
    if isinstance(event, dict):
        value = event.get("start-date") or event.get("year")
        try:
            return int(str(value).strip()[:4])
        except (TypeError, ValueError):
            return None
    return None


def crossref_authors(message):
    """Return Crossref author records with given, family and affiliation texts."""
    authors = []
    for item in message.get("author") or []:
        if not isinstance(item, dict):
            continue
        affiliations = []
        for aff in item.get("affiliation") or []:
            if isinstance(aff, dict) and aff.get("name"):
                affiliations.append(str(aff["name"]))
        authors.append(
            {
                "given": str(item.get("given") or "").strip(),
                "family": str(item.get("family") or "").strip(),
                "affiliations": affiliations,
            }
        )
    return authors


def is_berns_name(name):
    """Check whether a name contains the family name Berns."""
    return "berns" in clean.clean_name(name).split()


def has_kaiserslautern_affiliation(affiliations):
    """Check whether affiliation text mentions Kaiserslautern or its ROR IDs."""
    text = " | ".join(affiliations).casefold()
    return any(
        token in text
        for token in ("kaiserslautern", "04zrf7b53", "01qrts582", "rptu")
    )


def ensure_crossref(session, doi):
    """Return the saved Crossref message for a DOI and fetch it if missing."""
    safe = fetch.safe_name(doi)
    candidates = [
        TRAP_CROSSREF / f"doi_{safe}.json",
        config.CROSSREF_RAW_DIR / f"doi_{safe}.json",
    ]
    for path in candidates:
        if path.exists():
            data = load_json(path)
            if data.get("_not_found"):
                return None, data
            return data.get("message") or {}, data
    url = f"{config.CROSSREF_BASE}/works/{quote(doi, safe='/')}"
    data = fetch.crossref_request(session, url)
    if data.get("_not_found"):
        data["_lookup_value"] = doi
    save_json(TRAP_CROSSREF / f"doi_{safe}.json", data)
    if data.get("_not_found"):
        return None, data
    return data.get("message") or {}, data


def ensure_openalex_doi(session, doi):
    """Return a saved OpenAlex work for a DOI and fetch it if missing."""
    safe = fetch.safe_name(doi)
    path = TRAP_OPENALEX / f"work_{safe}.json"
    if path.exists():
        data = load_json(path)
    else:
        url = f"{config.OPENALEX_BASE}/works/https://doi.org/{quote(doi, safe='/')}"
        data = fetch.request_json(session, url, {}, openalex_headers(), allow_404=True)
        fetch.add_cost(data)
        save_json(path, data)
    if data.get("_not_found") or data.get("error"):
        return None
    return data


def fetch_berns_search(session):
    """Download all OpenAlex works matching Berns in 2023 to 2025."""
    url = f"{config.OPENALEX_BASE}/works"
    params = {
        "filter": "raw_author_name.search:berns,publication_year:2023-2025",
    }
    pages = fetch.fetch_pages(
        session, url, params, openalex_headers(), TRAP_OPENALEX, "berns_search"
    )
    works = []
    for page in pages:
        works.extend(page.get("results") or [])
    return works


def kept_author_ids(conn):
    """Return OpenAlex IDs of all kept author records."""
    rows = conn.execute("SELECT openalex_id FROM author_records WHERE kept = 1")
    return {database.short_id(row[0]) for row in rows}


def work_first_author(work):
    """Return the first author display name from a normalised work."""
    return clean.first_author_name(work)


def work_other_names(work, exclude_berns=False, kept_ids=None):
    """Return semicolon-separated author names for a normalised work."""
    names = []
    for entry in sorted(work.get("authorships", []), key=lambda item: item["position"]):
        name = entry.get("author_name") or ""
        if not name:
            continue
        if kept_ids and entry.get("author_id") in kept_ids:
            continue
        if exclude_berns and is_berns_name(name):
            continue
        if clean.clean_name(name) in ("karsten berns", "k berns"):
            continue
        if name not in names:
            names.append(name)
    return "; ".join(names)


def record_row(case_id, problem, title, first_author, lab_year, openalex_year, crossref_text, venue, doi, openalex_url, other_authors, correct_verdict, how_built):
    """Build one trap or practice CSV row with all required columns."""
    return {
        "case_id": case_id,
        "problem": problem,
        "title": title or "",
        "first_author": first_author or "",
        "lab_year": lab_year if lab_year is not None else "",
        "openalex_year": openalex_year if openalex_year is not None else "",
        "crossref_years": crossref_text or "",
        "venue": venue or "",
        "doi": doi or "",
        "openalex_url": openalex_url or "",
        "other_authors": other_authors or "",
        "my_verdict": "",
        "my_comment": "",
        "correct_verdict": correct_verdict,
        "how_built": how_built,
    }


def other_version_matches(work, golden_rows, neighbour_rows):
    """Find a lab list row with the same first author and a close title."""
    first_author = work_first_author(work)
    cleaned = clean.clean_title(work.get("title") or "")
    best = None
    candidates = [("golden", row) for row in golden_rows] + [
        ("neighbour", row) for row in neighbour_rows
    ]
    for source, row in candidates:
        if not clean.first_author_matches(row.get("first_author"), first_author):
            continue
        ratio = difflib.SequenceMatcher(
            None, cleaned, clean.clean_title(row.get("title") or "")
        ).ratio()
        if ratio >= 0.75 and (best is None or ratio > best[2]):
            best = (source, row, ratio)
    return best


def build_other_version_cases(session, golden_rows, neighbour_rows, used_rows):
    """Build the four requested other-version extra cases when they match the lab list."""
    specs = [
        ("10.13140/rg.2.2.29676.12166", "ResearchGate DOI"),
        ("10.13140/rg.2.2.29813.74723", "ResearchGate DOI"),
        ("10.48550/arXiv.2603.11952", "arXiv 2603.11952"),
        ("10.48550/arXiv.2402.02154", "arXiv 2402.02154"),
    ]
    rows = []
    for index, (doi, label) in enumerate(specs, start=1):
        raw = ensure_openalex_doi(session, doi)
        if not raw:
            continue
        work = clean.normalize_work(raw)
        match = other_version_matches(work, golden_rows, neighbour_rows)
        if not match:
            continue
        source, lab_row, ratio = match
        lab_doi = clean.clean_doi(lab_row.get("doi") or "")
        work_doi = clean.clean_doi(work.get("doi") or doi)
        message, cr_raw = ensure_crossref(session, work_doi)
        if not message and work_doi != doi:
            message, cr_raw = ensure_crossref(session, doi)
        cr_text = crossref_years_text(message) if message else "not in Crossref"
        work_id = database.short_id(raw.get("id") or work.get("work_id"))
        year = work_year(work)
        case_id = f"trap_{index:02d}"
        how = (
            f"OpenAlex work {work_id} found by DOI {work_doi}; {label}; "
            f"same first author as {source} row '{lab_row.get('title')}' "
            f"({lab_row.get('year')}); cleaned title similarity {ratio:.2f}; "
            f"OpenAlex title '{work.get('title')}'; Crossref: "
            f"{'not found' if not message else crossref_years_text(message)}"
        )
        rows.append(
            record_row(
                case_id,
                "extra",
                work.get("title") or "",
                work_first_author(work),
                None,
                year,
                cr_text,
                work.get("venue") or clean.work_venue(raw),
                work_doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=True),
                "other_version",
                how,
            )
        )
        used_rows.add((source, lab_row.get("title")))
    return rows


def build_wrong_author_candidates(session, works, conn):
    """Find extra cases where a different person named Berns is an author."""
    kept = kept_author_ids(conn)
    preferred = []
    fallback = []
    seen_dois = set()
    for raw in works:
        year = raw.get("publication_year")
        if year not in config.TARGET_YEARS:
            continue
        work = clean.normalize_work(raw)
        doi = clean.clean_doi(work.get("doi") or "")
        if not doi or doi in seen_dois:
            continue
        bern = []
        for entry in work.get("authorships", []):
            name = entry.get("author_name") or ""
            if not is_berns_name(name):
                continue
            if entry.get("author_id") in kept:
                continue
            bern.append(entry)
        if not bern:
            continue
        message, cr_raw = ensure_crossref(session, doi)
        if not message:
            continue
        matching = []
        for author in crossref_authors(message):
            if clean.clean_name(author["family"]) != "berns":
                continue
            given = author["given"]
            if not given or len(given.strip(".")) < 2:
                continue
            if "karsten" in clean.clean_name(given):
                continue
            if has_kaiserslautern_affiliation(author["affiliations"]):
                continue
            matching.append(author)
        if not matching:
            continue
        author = matching[0]
        work_id = database.short_id(raw.get("id") or work.get("work_id"))
        proof = (
            f"OpenAlex work {work_id} for DOI {doi} has author "
            f"'{bern[0].get('author_name')}' not linked to any kept record; "
            f"Crossref author is {author['given']} {author['family']}; "
            f"affiliation: {'; '.join(author['affiliations']) or 'none given'}; "
            f"year {year}; title '{work.get('title')}'"
        )
        item = (
            work,
            doi,
            work_id,
            message,
            author,
            proof,
        )
        if author["affiliations"]:
            preferred.append(item)
        else:
            fallback.append(item)
        seen_dois.add(doi)
        if len(preferred) >= 8:
            break
    ordered = preferred if len(preferred) >= 8 else preferred + fallback
    rows = []
    for index, (work, doi, work_id, message, author, proof) in enumerate(ordered[:8], start=1):
        rows.append(
            record_row(
                f"trap_{index:02d}",
                "extra",
                work.get("title") or "",
                work_first_author(work),
                None,
                work_year(work),
                crossref_years_text(message),
                work.get("venue") or "",
                doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=True),
                "wrong_author",
                proof,
            )
        )
    return rows


def wrong_year_candidates(conn, session):
    """Collect matched papers whose lab, OpenAlex and Crossref years all agree."""
    rows = conn.execute(
        """
        SELECT g.golden_id, g.title, g.first_author, g.year, g.venue, g.doi,
               w.work_id, w.title AS work_title, w.publication_year, w.doi AS work_doi
        FROM matches m
        JOIN golden g ON g.golden_id = m.golden_id
        JOIN openalex_works w ON w.work_id = m.work_id
        WHERE m.rule_set = 'full' AND m.is_main = 1
        ORDER BY g.golden_id, m.work_id
        """
    ).fetchall()
    candidates = []
    seen = set()
    for row in rows:
        golden_id, title, first_author, lab_year, venue, gdoi, work_id, work_title, work_year_value, wdoi = row
        if golden_id in seen or lab_year not in config.TARGET_YEARS:
            continue
        if work_year_value != lab_year:
            continue
        doi = clean.clean_doi(wdoi or gdoi or "")
        if not doi:
            continue
        message, cr_raw = ensure_crossref(session, doi)
        if not message:
            continue
        years = all_crossref_years(message)
        if not years or any(year != lab_year for year in years):
            continue
        c_year = conference_year(message)
        if c_year is not None and c_year != lab_year:
            continue
        author_rows = conn.execute(
            "SELECT author_name FROM authorships WHERE work_id = ? ORDER BY position",
            (work_id,),
        ).fetchall()
        names = []
        for (name,) in author_rows:
            if not name or clean.clean_name(name) in ("karsten berns", "k berns"):
                continue
            if name not in names:
                names.append(name)
        candidates.append(
            {
                "golden_id": golden_id,
                "title": title,
                "first_author": first_author,
                "lab_year": lab_year,
                "venue": venue,
                "work_id": work_id,
                "doi": doi,
                "crossref_text": crossref_years_text(message),
                "conference_year": c_year,
                "other_authors": "; ".join(names),
            }
        )
        seen.add(golden_id)
    return candidates


def build_wrong_year_rows(candidates, prefix, start_number):
    """Turn matched-paper candidates into trap or practice wrong-year cases."""
    count = min(8, len(candidates))
    lab_count = count // 2
    rows = []
    for number in range(count):
        item = candidates[number]
        original = item["lab_year"]
        change_lab = number % 2 == 0
        if change_lab:
            lab_year = original + 1
            openalex_year = original
            correct = "openalex_right"
            changed_side = "lab year"
        else:
            lab_year = original
            openalex_year = original + 1
            correct = "lab_right"
            changed_side = "OpenAlex year"
        how = (
            f"Matched full work {database.short_id(item['work_id'])}; original year {original} agrees in "
            f"golden, OpenAlex and Crossref ({item['crossref_text']}); conference year "
            f"{item['conference_year'] if item['conference_year'] is not None else 'none'}; "
            f"changed {changed_side} by one year to create the trap"
        )
        rows.append(
            record_row(
                f"{prefix}_{start_number + number:02d}",
                "wrong_year",
                item["title"],
                item["first_author"],
                lab_year,
                openalex_year,
                item["crossref_text"],
                item["venue"],
                item["doi"],
                f"https://openalex.org/{database.short_id(item['work_id'])}",
                item["other_authors"],
                correct,
                how,
            )
        )
    return rows


def load_existing_case_rows(path, case_ids):
    """Return saved case rows whose IDs are in the given set."""
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return [
            row
            for row in csv.DictReader(handle)
            if row.get("case_id") in case_ids
        ]


def saved_work_and_crossref(session, doi):
    """Return one normalised OpenAlex work and Crossref message by DOI."""
    raw = ensure_openalex_doi(session, doi)
    message, _ = ensure_crossref(session, doi)
    if not raw or not message:
        return None, None, None
    work = clean.normalize_work(raw)
    work_id = database.short_id(raw.get("id") or work.get("work_id"))
    return work, message, work_id


def colleague_wrong_author_rows(session, dois, conn):
    """Build extra cases where a lab coauthor has no Karsten Berns on the paper."""
    kept = kept_author_ids(conn)
    rows = []
    for doi in dois:
        work, message, work_id = saved_work_and_crossref(session, doi)
        if not work or not message:
            continue
        cr_names = [
            f"{author['given']} {author['family']}".strip()
            for author in crossref_authors(message)
        ]
        if any(
            "karsten" in clean.clean_name(name).split()
            and "berns" in clean.clean_name(name).split()
            for name in cr_names
        ):
            continue
        proof = (
            f"OpenAlex work {work_id} for DOI {doi} is by {work_first_author(work)}; "
            f"Crossref authors: {', '.join(cr_names)}; Karsten Berns is not an author; "
            f"year {work_year(work)}; title '{work.get('title')}'"
        )
        rows.append(
            record_row(
                "case",
                "extra",
                work.get("title") or "",
                work_first_author(work),
                None,
                work_year(work),
                crossref_years_text(message),
                work.get("venue") or "",
                doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=True, kept_ids=kept),
                "wrong_author",
                proof,
            )
        )
    return rows


def real_2026_rows(session, dois):
    """Build extra cases for 2026 papers under his name and not in the lab list."""
    rows = []
    for doi in dois:
        work, message, work_id = saved_work_and_crossref(session, doi)
        if not work or not message:
            continue
        cr_names = [
            f"{author['given']} {author['family']}".strip()
            for author in crossref_authors(message)
        ]
        if not any(
            "karsten" in clean.clean_name(name).split()
            and "berns" in clean.clean_name(name).split()
            for name in cr_names
        ):
            continue
        proof = (
            f"OpenAlex work {work_id} for DOI {doi} has year {work_year(work)} under a kept author record; "
            f"Crossref names Karsten Berns; no lab list match for 2026; "
            f"title '{work.get('title')}'"
        )
        rows.append(
            record_row(
                "case",
                "extra",
                work.get("title") or "",
                work_first_author(work),
                None,
                work_year(work),
                crossref_years_text(message),
                work.get("venue") or "",
                doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=False),
                "real",
                proof,
            )
        )
    return rows


def both_ok_rows(session, dois):
    """Build wrong-year cases where conference and book years both have dates."""
    rows = []
    for doi in dois:
        work, message, work_id = saved_work_and_crossref(session, doi)
        if not work or not message:
            continue
        conf_year = conference_year(message)
        if conf_year is None:
            continue
        openalex_year_value = work_year(work)
        proof = (
            f"OpenAlex work {work_id} for DOI {doi} has year {openalex_year_value}; "
            f"Crossref years {all_crossref_years(message)} and conference year {conf_year}; "
            f"lab_year set to conference year {conf_year}"
        )
        rows.append(
            record_row(
                "case",
                "wrong_year",
                work.get("title") or "",
                work_first_author(work),
                conf_year,
                openalex_year_value,
                crossref_years_text(message),
                work.get("venue") or "",
                doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=False),
                "both_ok",
                proof,
            )
        )
    return rows


def missing_old_rows(session, dois):
    """Build old missing cases where the saved sources prove he is not an author."""
    rows = []
    for doi in dois:
        work, message, work_id = saved_work_and_crossref(session, doi)
        if not work or not message:
            continue
        cr_names = [
            f"{author['given']} {author['family']}".strip()
            for author in crossref_authors(message)
        ]
        if any(
            "karsten" in clean.clean_name(name).split()
            and "berns" in clean.clean_name(name).split()
            for name in cr_names
        ):
            continue
        proof = (
            f"Older OpenAlex work {work_id} for DOI {doi} is by {work_first_author(work)}; "
            f"Crossref authors: {', '.join(cr_names)}; Karsten Berns is not an author; "
            f"year {work_year(work)}; title '{work.get('title')}'"
        )
        rows.append(
            record_row(
                "case",
                "missing",
                work.get("title") or "",
                work_first_author(work),
                work_year(work),
                work_year(work),
                crossref_years_text(message),
                work.get("venue") or "",
                doi,
                f"https://openalex.org/{work_id}",
                work_other_names(work, exclude_berns=True),
                "not_his",
                proof,
            )
        )
    return rows


def prefetch_search(session, title):
    """Save default and extended OpenAlex searches for one case title."""
    SEARCH_DIR.mkdir(parents=True, exist_ok=True)
    for corpus in ("default", "all"):
        safe = fetch.safe_name(title)
        path = SEARCH_DIR / f"search_{safe}_{corpus}.json"
        if path.exists():
            continue
        params = {"search": title, "per_page": 5}
        if corpus == "all":
            params["corpus"] = "all"
        try:
            response = fetch.request_json(
                session, f"{config.OPENALEX_BASE}/works", params, openalex_headers()
            )
            fetch.add_cost(response)
            save_json(path, {"query": title, "corpus": corpus, "response": response})
        except Exception:
            continue


def write_case_file(path, rows):
    """Write trap or practice rows to CSV with the fixed column order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CASE_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def prefetch_needed_searches(session, rows):
    """Download OpenAlex title searches for all trap and practice rows."""
    for row in rows:
        if row.get("title"):
            prefetch_search(session, row["title"])


def main():
    """Build trap and practice case files and fetch needed saved answers."""
    TRAP_OPENALEX.mkdir(parents=True, exist_ok=True)
    TRAP_CROSSREF.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    conn = database.connect()
    golden_rows = database.load_golden_rows(conn)
    neighbour_rows = database.load_neighbours(conn)
    existing_traps = load_existing_case_rows(
        config.DATA_DIR / "trap_cases.csv",
        {f"trap_{index:02d}" for index in range(1, 21)},
    )
    kept_wrong_author = [
        row
        for row in existing_traps
        if row.get("problem") == "extra"
        and clean.clean_doi(row.get("doi") or "") in KEPT_WRONG_AUTHOR_DOIS
    ]
    kept_wrong_author = [
        row
        for doi in KEPT_WRONG_AUTHOR_DOIS
        for row in kept_wrong_author
        if clean.clean_doi(row.get("doi") or "") == doi
    ]
    colleague_rows = colleague_wrong_author_rows(
        session, COLLEAGUE_WRONG_AUTHOR_DOIS, conn
    )
    used_rows = set()
    other_version_rows = build_other_version_cases(
        session, golden_rows, neighbour_rows, used_rows
    )
    candidates = wrong_year_candidates(conn, session)
    trap_wrong_year = build_wrong_year_rows(
        candidates, "trap", len(kept_wrong_author) + len(colleague_rows) + len(other_version_rows) + 1
    )
    remaining = candidates[len(trap_wrong_year):]
    old_practice = load_existing_case_rows(
        config.DATA_DIR / "practice_cases.csv",
        {f"practice_{index:02d}" for index in range(1, 9)},
    )
    practice_wrong_year = old_practice or build_wrong_year_rows(remaining, "practice", 1)
    practice_real = real_2026_rows(session, PRACTICE_REAL_2026_DOIS)
    practice_both = both_ok_rows(session, PRACTICE_BOTH_OK_DOIS)
    practice_colleagues = colleague_wrong_author_rows(session, PRACTICE_COLLEAGUE_DOIS, conn)
    practice_missing = missing_old_rows(session, PRACTICE_MISSING_DOIS)
    trap_rows = kept_wrong_author + colleague_rows + other_version_rows + trap_wrong_year
    for index, row in enumerate(trap_rows, start=1):
        row["case_id"] = f"trap_{index:02d}"
    practice_rows = (
        practice_wrong_year
        + practice_real
        + practice_both
        + practice_colleagues
        + practice_missing
    )
    for index, row in enumerate(practice_rows, start=1):
        row["case_id"] = f"practice_{index:02d}"
    prefetch_needed_searches(session, trap_rows + practice_rows)
    write_case_file(config.DATA_DIR / "trap_cases.csv", trap_rows)
    write_case_file(config.DATA_DIR / "practice_cases.csv", practice_rows)
    conn.close()
    print(f"Traps: {len(trap_rows)} (wrong_author={len(kept_wrong_author) + len(colleague_rows)}, other_version={len(other_version_rows)}, wrong_year={len(trap_wrong_year)})")
    print(f"Practice: {len(practice_rows)} (wrong_year={len(practice_wrong_year)}, real={len(practice_real)}, both_ok={len(practice_both)}, wrong_author={len(practice_colleagues)}, missing={len(practice_missing)})")
    print(f"OpenAlex cost this build: {fetch.OPENALEX_COST:.4f} USD")


if __name__ == "__main__":
    main()
