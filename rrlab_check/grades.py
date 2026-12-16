"""Build confidence grades for papers from the lab list and publisher data."""
import csv
import json
import re
from difflib import SequenceMatcher

from . import config, database, match
from .clean import (
    clean_doi,
    clean_name,
    clean_title,
    decode_entities,
    first_author_matches,
    is_karsten_berns,
    strip_honorifics,
)
from .enrich import load_arxiv_entries


def is_karsten_name(name, affiliation="", other_names=()):
    """Check whether an author name is Karsten Berns under the shared name rule."""
    return is_karsten_berns(name, affiliation=affiliation, other_names=other_names)


def names_karsten(authors_text, affiliation="", affiliations=None):
    """Check whether a semicolon-separated author list contains Karsten Berns."""
    names = [name.strip() for name in str(authors_text or "").split(";") if name.strip()]
    aff_list = affiliations if isinstance(affiliations, list) else []
    for index, name in enumerate(names):
        aff = aff_list[index] if index < len(aff_list) else affiliation
        if is_karsten_name(name, affiliation=aff, other_names=names):
            return True
    return False


def unique_years(*values):
    """Return sorted distinct integer years from the given values."""
    years = sorted({int(value) for value in values if value is not None})
    return years


def crossref_years(row):
    """Return the distinct years in one Crossref row."""
    if not row:
        return []
    return unique_years(row.get("issued_year"), row.get("print_year"), row.get("online_year"))


def crossref_doi_row(conn, doi):
    """Return the saved Crossref DOI row for a DOI, if it exists."""
    cleaned = clean_doi(doi)
    if not cleaned:
        return None
    row = conn.execute(
        "SELECT * FROM crossref_works WHERE lookup_kind = 'doi' AND lookup_value = ?",
        (cleaned,),
    ).fetchone()
    return dict(row) if row else None


def first_crossref_author(authors_text):
    """Return the first author name from a semicolon-separated list."""
    parts = [part.strip() for part in str(authors_text or "").split(";") if part.strip()]
    return parts[0] if parts else ""


def crossref_bib_row(conn, golden):
    """Return a saved bibliographic Crossref candidate matching a golden row."""
    rows = conn.execute(
        "SELECT * FROM crossref_works WHERE lookup_kind = 'bib' AND lookup_value = ?",
        (f"golden_{golden['golden_id']}",),
    ).fetchall()
    golden_title = clean_title(golden.get("title"))
    candidates = []
    for raw in rows:
        row = dict(raw)
        ratio = SequenceMatcher(None, golden_title, clean_title(row.get("title"))).ratio()
        first = first_crossref_author(row.get("authors"))
        if ratio >= 0.85 and first_author_matches(golden.get("first_author"), first):
            candidates.append((ratio, row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: -item[0])
    return candidates[0][1]


def arxiv_id_from_doi(doi):
    """Return the arXiv identifier embedded in a DOI, or an empty string."""
    cleaned = clean_doi(doi)
    match_obj = re.match(r"^10\.48550/arxiv\.(.+)$", cleaned)
    return match_obj.group(1) if match_obj else ""


def arxiv_record(doi, entries):
    """Return the saved arXiv entry for a DOI, if one exists."""
    arxiv_id = arxiv_id_from_doi(doi)
    if not arxiv_id:
        return None
    base_id = re.sub(r"v\d+$", "", arxiv_id)
    return entries.get(arxiv_id) or entries.get(base_id)


def arxiv_title_record(golden, entries):
    """Return an arXiv entry with the same cleaned title and first author."""
    if not golden or not entries:
        return None
    goal = clean_title(golden.get("title"))
    if not goal:
        return None
    candidates = []
    seen = set()
    for key, entry in entries.items():
        base_id = re.sub(r"v\d+$", "", str(entry.get("arxiv_id") or key))
        if base_id in seen:
            continue
        seen.add(base_id)
        if clean_title(entry.get("title")) != goal:
            continue
        first = str(entry.get("authors") or "").split(";")[0].strip()
        if not first_author_matches(golden.get("first_author"), first):
            continue
        candidates.append(entry)
    return candidates[0] if candidates else None


def publisher_data(conn, golden, doi, entries):
    """Return publisher confirmation fields for a paper from Crossref or arXiv."""
    arxiv = arxiv_record(doi, entries)
    if not arxiv and golden and not clean_doi(golden.get("doi")):
        arxiv = arxiv_title_record(golden, entries)
    if arxiv:
        return {
            "found": True,
            "names_karsten": names_karsten(arxiv.get("authors")),
            "title": decode_entities(arxiv.get("title") or ""),
            "authors": decode_entities(arxiv.get("authors") or ""),
            "container": "arXiv",
            "years": unique_years(arxiv.get("published_year"), arxiv.get("updated_year")),
            "source": "arxiv",
            "url": arxiv.get("url") or "",
            "doi": clean_doi(doi),
            "arxiv_id": re.sub(r"v\d+$", "", str(arxiv.get("arxiv_id") or "")),
        }
    row = crossref_doi_row(conn, doi)
    if row is None and golden and not clean_doi(golden.get("doi")):
        row = crossref_bib_row(conn, golden)
    if row and row.get("found"):
        try:
            affiliations = json.loads(row.get("author_affiliations") or "[]")
        except (TypeError, ValueError):
            affiliations = []
        return {
            "found": True,
            "names_karsten": names_karsten(row.get("authors"), affiliations=affiliations),
            "title": decode_entities(row.get("title") or ""),
            "authors": decode_entities(row.get("authors") or ""),
            "container": decode_entities(row.get("container_title") or ""),
            "years": crossref_years(row),
            "source": "crossref",
            "url": f"https://doi.org/{row.get('doi')}" if row.get("doi") else "",
            "doi": row.get("doi") or "",
            "arxiv_id": "",
        }
    return {
        "found": False,
        "names_karsten": False,
        "title": "",
        "authors": "",
        "container": "",
        "years": [],
        "source": "crossref",
        "url": "",
        "doi": clean_doi(doi),
        "arxiv_id": "",
    }


def confidence_grade(has_lab, has_openalex, publisher_found, publisher_names):
    """Return a confidence grade and reason from the two independent sources."""
    if has_lab and publisher_found and publisher_names:
        return "strong", "On the lab list and confirmed by publisher data, which names Karsten Berns."
    if publisher_found and not publisher_names:
        return "open", "Publisher data does not name Karsten Berns as an author."
    if has_lab and not publisher_found:
        return "medium", "On the lab list only; publisher data did not confirm the paper."
    if not has_lab and publisher_found and publisher_names:
        return "medium", "Publisher data confirms the paper and names Karsten Berns; not on the lab list."
    return "open", "Neither the lab list nor publisher data confirms the paper."


def findings_by_key(conn):
    """Return full findings grouped by golden ID and by work ID."""
    by_golden = {}
    by_work = {}
    for raw in conn.execute("SELECT * FROM findings WHERE rule_set = 'full'"):
        row = dict(raw)
        if row.get("golden_id") is not None:
            by_golden.setdefault(row["golden_id"], []).append(row)
        if row.get("work_id"):
            by_work.setdefault(row["work_id"], []).append(row)
    return by_golden, by_work


def stored_main_matches(conn, rule_set):
    """Return main matches for one rule set keyed by golden ID."""
    rows = conn.execute(
        "SELECT * FROM matches WHERE rule_set = ? AND is_main = 1", (rule_set,)
    ).fetchall()
    return {row["golden_id"]: dict(row) for row in rows}


def work_authors(conn, work_id):
    """Return ordered distinct author names for a work."""
    names = []
    seen = set()
    for row in conn.execute(
        "SELECT author_name FROM authorships WHERE work_id = ? ORDER BY position, authorship_id",
        (work_id,),
    ):
        name = row["author_name"] or ""
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def detail_years(detail):
    """Return golden and OpenAlex years from a finding detail string."""
    golden = re.search(r"golden_year=(\d+)", detail or "")
    openalex = re.search(r"openalex_year=(\d+)", detail or "")
    return (
        int(golden.group(1)) if golden else None,
        int(openalex.group(1)) if openalex else None,
    )


def notes_for_paper(golden_findings, work_findings, publisher, missing_reason):
    """Build short note strings for one paper."""
    notes = []
    if missing_reason:
        notes.append(f"Missing reason: {missing_reason}.")
    for finding in golden_findings:
        if finding["problem"] == "wrong_year":
            lab_year, openalex_year = detail_years(finding.get("detail"))
            years = ", ".join(str(year) for year in publisher.get("years") or []) or "none"
            notes.append(
                f"Year differs: lab {lab_year}, OpenAlex {openalex_year}; Crossref years: {years}."
            )
        elif finding["problem"] == "wrong_university":
            notes.append("His author entry has neither accepted ROR ID.")
        elif finding["problem"] == "doubtful":
            notes.append("Doubtful candidate was not matched automatically.")
    for finding in work_findings:
        if finding["problem"] == "old_ror_only" and "Old ROR ID" not in " ".join(notes):
            notes.append("OpenAlex lists only the old ROR ID (TU Kaiserslautern).")
        elif finding["problem"] == "not_a_paper" and "not a paper" not in " ".join(notes):
            notes.append("OpenAlex type is not a paper.")
    return notes


def golden_paper(conn, golden, match_row, simple_match, work, works_by_id, golden_findings, work_findings, entries):
    """Build one graded paper dictionary for a golden lab row."""
    work_id = work["work_id"] if work else ""
    doi = clean_doi((work or {}).get("doi") or golden.get("doi") or "")
    publisher = publisher_data(conn, golden, doi, entries)
    grade, grade_reason = confidence_grade(True, bool(work), publisher["found"], publisher["names_karsten"])
    missing_findings = [
        item["problem"] for item in golden_findings if item["problem"].startswith("missing")
    ]
    missing_reason = missing_findings[0] if missing_findings else ""
    lookup_work = None
    if not work:
        for item in golden_findings:
            if item.get("work_id") and item["work_id"] in works_by_id:
                lookup_work = works_by_id[item["work_id"]]
                break
    notes = notes_for_paper(golden_findings, work_findings, publisher, missing_reason)
    return {
        "paper_id": f"golden:{golden['golden_id']}",
        "golden_id": golden["golden_id"],
        "source": "lab",
        "status": "found" if work else "missing",
        "full_found": bool(work),
        "simple_found": bool(simple_match),
        "confirmed_extra": False,
        "title": decode_entities(golden.get("title") or ""),
        "first_author": golden.get("first_author") or "",
        "year": golden.get("year"),
        "lab_year": golden.get("year"),
        "openalex_year": work.get("publication_year") if work else None,
        "crossref_years": publisher.get("years") or [],
        "venue": decode_entities((work or {}).get("venue") or golden.get("venue") or ""),
        "doi": doi,
        "openalex_url": work_id,
        "lab_link": golden.get("link") or "",
        "rule": (match_row or {}).get("rule") or "",
        "grade": grade,
        "grade_reason": grade_reason,
        "notes": notes,
        "missing_reason": missing_reason,
        "lab": {
            "title": decode_entities(golden.get("title") or ""),
            "year": golden.get("year"),
            "venue": decode_entities(golden.get("venue") or ""),
            "link": golden.get("link") or "",
        },
        "openalex": (
            {
                "title": work.get("title") or "",
                "year": work.get("publication_year"),
                "venue": work.get("venue") or "",
                "url": work_id,
            }
            if work
            else (
                {
                    "title": lookup_work.get("title") or "",
                    "year": lookup_work.get("publication_year"),
                    "venue": lookup_work.get("venue") or "",
                    "url": lookup_work.get("work_id") or "",
                }
                if lookup_work
                else None
            )
        ),
        "publisher": publisher,
        "authors": work_authors(conn, work_id) if work_id else [],
        "findings": [item["problem"] for item in golden_findings + work_findings],
    }


def extra_paper(conn, work, work_findings, entries):
    """Build one graded paper dictionary for an extra OpenAlex work."""
    doi = clean_doi(work.get("doi") or "")
    publisher = publisher_data(conn, None, doi, entries)
    grade, grade_reason = confidence_grade(False, True, publisher["found"], publisher["names_karsten"])
    notes = notes_for_paper([], work_findings, publisher, "")
    notes.append("Extra paper confirmed by publisher data." if publisher["found"] and publisher["names_karsten"] else "Extra paper not confirmed by publisher data.")
    authors = work_authors(conn, work["work_id"])
    return {
        "paper_id": f"extra:{work['work_id']}",
        "golden_id": None,
        "source": "extra",
        "status": "extra",
        "full_found": False,
        "simple_found": False,
        "confirmed_extra": bool(publisher["found"] and publisher["names_karsten"]),
        "title": decode_entities(work.get("title") or ""),
        "first_author": authors[0] if authors else "",
        "year": work.get("publication_year"),
        "lab_year": None,
        "openalex_year": work.get("publication_year"),
        "crossref_years": publisher.get("years") or [],
        "venue": decode_entities(work.get("venue") or ""),
        "doi": doi,
        "openalex_url": work.get("work_id") or "",
        "lab_link": "",
        "rule": "",
        "grade": grade,
        "grade_reason": grade_reason,
        "notes": notes,
        "missing_reason": "",
        "lab": None,
        "openalex": {
            "title": decode_entities(work.get("title") or ""),
            "year": work.get("publication_year"),
            "venue": decode_entities(work.get("venue") or ""),
            "url": work.get("work_id") or "",
        },
        "publisher": publisher,
        "authors": authors,
        "findings": [item["problem"] for item in work_findings],
    }


def build_papers(conn):
    """Return graded paper rows for lab rows plus all extra works."""
    golden_rows = database.load_golden_rows(conn)
    works = database.load_works(conn)
    full_matches = stored_main_matches(conn, "full")
    simple_matches = stored_main_matches(conn, "simple")
    by_golden, by_work = findings_by_key(conn)
    entries = load_arxiv_entries()
    papers = []
    for golden in golden_rows:
        gid = golden["golden_id"]
        match_row = full_matches.get(gid)
        work_id = match_row["work_id"] if match_row else ""
        work = works.get(work_id)
        golden_findings = by_golden.get(gid, [])
        work_findings = by_work.get(work_id, []) if work_id else []
        if not work and not work_id:
            for item in golden_findings:
                if item.get("work_id"):
                    work_findings = by_work.get(item["work_id"], [])
                    break
        papers.append(
            golden_paper(
                conn,
                golden,
                match_row,
                simple_matches.get(gid),
                work,
                works,
                golden_findings,
                work_findings,
                entries,
            )
        )
    extras = [item for item in by_work.items() if any(f["problem"] == "extra" for f in item[1])]
    for work_id, work_findings in sorted(extras):
        work = works.get(work_id)
        if not work:
            continue
        paper = extra_paper(conn, work, work_findings, entries)
        papers.append(paper)
    return papers


def work_author_entries(conn, work_id):
    """Return one ordered author entry per position for an OpenAlex work."""
    entries = []
    seen = set()
    for row in conn.execute(
        "SELECT position, author_name, raw_author_name, author_id FROM authorships "
        "WHERE work_id = ? ORDER BY position, authorship_id",
        (work_id,),
    ):
        if row["position"] in seen:
            continue
        seen.add(row["position"])
        entries.append(
            {
                "position": row["position"],
                "linked_name": row["author_name"] or "",
                "raw_name": row["raw_author_name"] or row["author_name"] or "",
                "author_id": row["author_id"] or "",
            }
        )
    return entries


def first_name_token(name):
    """Return a full first-name token or an empty string for initials and short forms."""
    tokens = strip_honorifics(name).split()
    if len(tokens) < 2:
        return ""
    first = tokens[0]
    if len(first) < 2:
        return ""
    return first


def names_to_check(conn, papers=None):
    """Return possible wrong author links where publisher and linked OpenAlex first names differ."""
    if papers is None:
        papers = build_papers(conn)
    rows = []
    for paper in papers:
        if not paper.get("full_found") and paper.get("source") != "extra":
            continue
        work_id = paper.get("openalex_url") or ""
        publisher = paper.get("publisher") or {}
        if not work_id or not publisher.get("found"):
            continue
        publisher_names = [item.strip() for item in str(publisher.get("authors") or "").split(";") if item.strip()]
        authors = work_author_entries(conn, work_id)
        if not publisher_names or len(publisher_names) != len(authors):
            continue
        for index, (publisher_name, author) in enumerate(zip(publisher_names, authors)):
            p_first = first_name_token(publisher_name)
            o_first = first_name_token(author["linked_name"])
            if not p_first or not o_first or p_first == o_first:
                continue
            rows.append(
                {
                    "paper": paper.get("title") or "",
                    "publisher_name": publisher_name,
                    "openalex_raw_name": author["raw_name"],
                    "linked_author_name": author["linked_name"],
                    "position": index + 1,
                    "doi": paper.get("doi") or "",
                    "openalex_url": work_id,
                }
            )
    return rows


def save_names_to_check(conn, path=None):
    """Write the possible wrong author links to results/names_to_check.csv."""
    target = path or (config.RESULTS_DIR / "names_to_check.csv")
    rows = names_to_check(conn)
    target.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "paper", "publisher_name", "openalex_raw_name", "linked_author_name",
        "position", "doi", "openalex_url",
    ]
    with open(target, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def paper_counts(papers):
    """Return the short-result counts computed from paper rows."""
    lab_papers = [paper for paper in papers if paper["source"] == "lab"]
    return {
        "lab_papers": len(lab_papers),
        "found_simple": sum(1 for paper in lab_papers if paper["simple_found"]),
        "found_full": sum(1 for paper in lab_papers if paper["full_found"]),
        "missing": sum(1 for paper in lab_papers if not paper["full_found"]),
        "extra_confirmed": sum(1 for paper in papers if paper["confirmed_extra"]),
        "extra_papers": sum(1 for paper in papers if paper["source"] == "extra"),
    }


def grade_counts(papers):
    """Count papers per confidence grade."""
    counts = {"strong": 0, "medium": 0, "open": 0}
    for paper in papers:
        counts[paper["grade"]] = counts.get(paper["grade"], 0) + 1
    return counts
