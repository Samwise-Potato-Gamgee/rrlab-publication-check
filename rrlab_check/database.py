"""Loading saved raw answers into SQLite and reading data back for analysis."""
import csv
import json
import re
import sqlite3
from pathlib import Path

from . import config
from .clean import (
    clean_doi,
    clean_name,
    clean_ror,
    clean_title,
    decode_entities,
    is_karsten_berns,
    normalize_work,
)
from .config import AFFILIATION_KEYWORDS, NEW_ROR, OLD_ROR

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def connect(db_path=None):
    """Open a SQLite connection with foreign keys enabled."""
    path = str(db_path or config.DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def short_id(openalex_id):
    """Return the short OpenAlex ID used in raw file names."""
    if not openalex_id:
        return ""
    return str(openalex_id).rstrip("/").split("/")[-1]


def load_json(path):
    """Read a JSON file from disk."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def page_files(directory, prefix):
    """Return JSON page files for a prefix ordered by page number."""
    if not directory.exists():
        return []
    items = []
    for path in directory.glob(f"{prefix}_page*.json"):
        match = re.search(r"_page(\d+)\.json$", path.name)
        if match:
            items.append((int(match.group(1)), path))
    return [path for _, path in sorted(items)]


def affiliation_ok(author_raw):
    """Check whether an author record has a Kaiserslautern, KIT or FZI affiliation."""
    entries = list(author_raw.get("affiliations") or [])
    entries.extend(author_raw.get("last_known_institutions") or [])
    for entry in entries:
        inst = entry.get("institution") if isinstance(entry, dict) and "institution" in entry else entry
        if not isinstance(inst, dict):
            continue
        ror = clean_ror(inst.get("ror") or inst.get("id"))
        name = (inst.get("display_name") or "").lower()
        if ror in (clean_ror(OLD_ROR), clean_ror(NEW_ROR)):
            return True
        if any(keyword in name for keyword in AFFILIATION_KEYWORDS):
            return True
    return False


def read_golden_csv(path):
    """Read the read-only golden CSV rows with stable numeric IDs."""
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        for index, row in enumerate(csv.DictReader(handle), start=1):
            rows.append(
                {
                    "golden_id": index,
                    "title": row.get("title") or "",
                    "first_author": row.get("first_author") or "",
                    "year": int(row["year"]),
                    "venue": row.get("venue") or "",
                    "doi": row.get("doi") or "",
                    "type": row.get("type") or "",
                    "link": row.get("link") or "",
                    "note": row.get("note") or "",
                }
            )
    return rows


def read_neighbours_csv(path):
    """Read the lab neighbour CSV rows."""
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows.append(
                {
                    "title": row.get("title") or "",
                    "first_author": row.get("first_author") or "",
                    "year": int(row["year"]),
                }
            )
    return rows


def affiliation_text(raw):
    """Return affiliation names and ROR IDs from one author record as text."""
    parts = []
    entries = list(raw.get("affiliations") or [])
    entries.extend(raw.get("last_known_institutions") or [])
    for entry in entries:
        inst = entry.get("institution") if isinstance(entry, dict) and "institution" in entry else entry
        if not isinstance(inst, dict):
            continue
        parts.append(str(inst.get("display_name") or ""))
        parts.append(str(inst.get("ror") or inst.get("id") or ""))
    return " ".join(parts)


def insert_work(conn, work, source, raw_file):
    """Insert a normalized work and its authorships if not already present."""
    existing = conn.execute(
        "SELECT 1 FROM openalex_works WHERE work_id = ?", (work["work_id"],)
    ).fetchone()
    if existing:
        return False
    conn.execute(
        """
        INSERT INTO openalex_works
        (work_id, doi, title, publication_year, publication_date, type, venue, source, raw_file, arxiv_ids)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            work["work_id"],
            work["doi"],
            decode_entities(work["title"]),
            work["publication_year"],
            work["publication_date"],
            work["type"],
            decode_entities(work["venue"]),
            source,
            raw_file,
            work.get("arxiv_ids") or "",
        ),
    )
    for entry in work["authorships"]:
        conn.execute(
            """
            INSERT INTO authorships
            (work_id, author_id, author_name, raw_author_name, position, institution_name, ror_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work["work_id"],
                entry["author_id"],
                entry["author_name"],
                entry.get("raw_author_name") or entry["author_name"],
                entry["position"],
                entry["institution_name"],
                entry["ror_id"],
            ),
        )
    return True


def load_author_records(conn, raw_dir):
    """Load author search results, marking kept and rejected records."""
    author_info = {}
    full_ids_by_short = {}
    page_paths = page_files(raw_dir, "authors")
    for path in page_paths:
        data = load_json(path)
        for raw in data.get("results") or []:
            openalex_id = raw.get("id") or ""
            name = raw.get("display_name") or ""
            aff_ok = affiliation_ok(raw)
            name_ok = is_karsten_berns(name, affiliation_text(raw))
            kept = 1 if (name_ok and aff_ok) else 0
            if kept:
                reason = "kept"
            elif not name_ok:
                reason = "name not Karsten Berns or K. Berns"
            else:
                reason = "no Kaiserslautern, KIT or FZI affiliation"
            conn.execute(
                """
                INSERT OR REPLACE INTO author_records
                (openalex_id, display_name, works_count, kept, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    openalex_id,
                    name,
                    raw.get("works_count"),
                    kept,
                    reason,
                ),
            )
            short = short_id(openalex_id)
            full_ids_by_short[short] = openalex_id
            author_info[openalex_id] = {"short": short, "kept": kept}
    return author_info, full_ids_by_short


def load_record_works(conn, raw_dir, full_ids_by_short):
    """Load all saved OpenAlex works pages for kept author records."""
    for short, author_id in sorted(full_ids_by_short.items()):
        for path in page_files(raw_dir, f"works_{short}"):
            data = load_json(path)
            for raw in data.get("results") or []:
                work = normalize_work(raw)
                insert_work(conn, work, "records", path.name)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO work_records (work_id, author_record_id)
                    VALUES (?, ?)
                    """,
                    (work["work_id"], author_id),
                )


def find_lookup_work(golden, query_kind, results):
    """Pick a lookup result matching the golden row by DOI or cleaned title."""
    if query_kind == "doi":
        goal = clean_doi(golden.get("doi"))
        if not goal:
            return None
        for raw in results:
            if clean_doi(raw.get("doi")) == goal:
                return raw
        return None
    goal_title = clean_title(golden.get("title"))
    for raw in results:
        if clean_title(raw.get("title")) == goal_title:
            return raw
    return None


def load_lookups(conn, raw_dir, golden_by_id):
    """Load second-lookup OpenAlex answers for unmatched golden rows."""
    for path in sorted(raw_dir.glob("golden_*_*.json")):
        match = re.match(r"golden_(\d+)_(doi|title)_(default|all)\.json$", path.name)
        if not match:
            continue
        golden_id = int(match.group(1))
        query_kind = match.group(2)
        corpus = match.group(3)
        data = load_json(path)
        golden = golden_by_id[golden_id]
        query_value = golden.get("doi") if query_kind == "doi" else clean_title(golden.get("title"))
        if data.get("_corpus_all_rejected"):
            conn.execute(
                """
                INSERT INTO openalex_lookups
                (golden_id, query_kind, query_value, corpus, found, work_id, raw_file)
                VALUES (?, ?, ?, ?, 0, NULL, ?)
                """,
                (golden_id, query_kind, query_value, corpus, path.name),
            )
            continue
        raw_found = find_lookup_work(golden, query_kind, data.get("results") or [])
        work_id = raw_found.get("id") if raw_found else None
        if raw_found:
            work = normalize_work(raw_found)
            insert_work(conn, work, "lookup", path.name)
        conn.execute(
            """
            INSERT INTO openalex_lookups
            (golden_id, query_kind, query_value, corpus, found, work_id, raw_file)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                golden_id,
                query_kind,
                query_value,
                corpus,
                1 if work_id else 0,
                work_id,
                path.name,
            ),
        )


def date_year(message, key):
    """Extract the first year from a Crossref date-parts field."""
    value = message.get(key) or {}
    parts = value.get("date-parts") or []
    if parts and parts[0] and parts[0][0]:
        return int(parts[0][0])
    return None


def crossref_fields(message):
    """Extract the needed fields from a Crossref work message."""
    titles = message.get("title") or []
    containers = message.get("container-title") or []
    authors = []
    affiliations = []
    for author in message.get("author") or []:
        name = f"{author.get('given', '')} {author.get('family', '')}".strip()
        if name:
            authors.append(name)
            parts = []
            for aff in author.get("affiliation") or []:
                if isinstance(aff, dict) and aff.get("name"):
                    parts.append(str(aff.get("name")))
                elif isinstance(aff, str) and aff:
                    parts.append(aff)
            affiliations.append("; ".join(parts))
    return {
        "doi": clean_doi(message.get("DOI") or ""),
        "title": decode_entities(titles[0] if titles else ""),
        "authors": decode_entities("; ".join(authors)),
        "author_affiliations": json.dumps(affiliations, ensure_ascii=False),
        "container_title": decode_entities(containers[0] if containers else ""),
        "type": message.get("type") or "",
        "issued_year": date_year(message, "issued"),
        "print_year": date_year(message, "published-print"),
        "online_year": date_year(message, "published-online"),
    }


def load_crossref(conn, raw_dir):
    """Load saved Crossref DOI and bibliographic answers."""
    if not raw_dir.exists():
        return
    for path in sorted(raw_dir.glob("doi_*.json")):
        data = load_json(path)
        if data.get("_not_found"):
            value = clean_doi(data.get("_lookup_value") or "")
            conn.execute(
                """
                INSERT OR REPLACE INTO crossref_works
                (lookup_key, lookup_kind, lookup_value, doi, title, authors, author_affiliations,
                 container_title, type, issued_year, print_year, online_year, found)
                VALUES (?, 'doi', ?, ?, '', '', '', '', '', NULL, NULL, NULL, 0)
                """,
                (f"doi:{value}", value, value),
            )
            continue
        message = data.get("message") or {}
        fields = crossref_fields(message)
        value = fields["doi"] or clean_doi(data.get("_lookup_value") or "")
        conn.execute(
            """
            INSERT OR REPLACE INTO crossref_works
            (lookup_key, lookup_kind, lookup_value, doi, title, authors, author_affiliations,
             container_title, type, issued_year, print_year, online_year, found)
            VALUES (?, 'doi', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                f"doi:{value}",
                value,
                fields["doi"],
                fields["title"],
                fields["authors"],
                fields["author_affiliations"],
                fields["container_title"],
                fields["type"],
                fields["issued_year"],
                fields["print_year"],
                fields["online_year"],
            ),
        )
    for path in sorted(raw_dir.glob("golden_*_bib.json")):
        match = re.match(r"golden_(\d+)_bib\.json$", path.name)
        if not match:
            continue
        golden_id = int(match.group(1))
        data = load_json(path)
        items = (data.get("message") or {}).get("items") or []
        for index, message in enumerate(items):
            fields = crossref_fields(message)
            lookup_key = f"golden_{golden_id}_bib:{index}"
            conn.execute(
                """
                INSERT OR REPLACE INTO crossref_works
                (lookup_key, lookup_kind, lookup_value, doi, title, authors, author_affiliations,
                 container_title, type, issued_year, print_year, online_year, found)
                VALUES (?, 'bib', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    lookup_key,
                    f"golden_{golden_id}",
                    fields["doi"],
                    fields["title"],
                    fields["authors"],
                    fields["author_affiliations"],
                    fields["container_title"],
                    fields["type"],
                    fields["issued_year"],
                    fields["print_year"],
                    fields["online_year"],
                ),
            )


def rebuild(db_path=None, raw_dir=None, golden_path=None, neighbours_path=None):
    """Rebuild the SQLite database from the saved raw files and CSV inputs."""
    db_path = Path(db_path or config.DB_PATH)
    raw_dir = Path(raw_dir or config.RAW_DIR)
    golden_path = Path(golden_path or config.GOLDEN_PATH)
    neighbours_path = Path(neighbours_path or config.NEIGHBOURS_PATH)
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    golden_rows = read_golden_csv(golden_path)
    golden_by_id = {row["golden_id"]: row for row in golden_rows}
    for row in golden_rows:
        conn.execute(
            """
            INSERT INTO golden
            (golden_id, title, first_author, year, venue, doi, type, link, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["golden_id"],
                row["title"],
                row["first_author"],
                row["year"],
                row["venue"],
                row["doi"],
                row["type"],
                row["link"],
                row["note"],
            ),
        )
    for row in read_neighbours_csv(neighbours_path):
        conn.execute(
            "INSERT INTO lab_neighbours (title, first_author, year) VALUES (?, ?, ?)",
            (row["title"], row["first_author"], row["year"]),
        )
    openalex_dir = raw_dir / "openalex"
    _, full_ids_by_short = load_author_records(conn, openalex_dir)
    load_record_works(conn, openalex_dir, full_ids_by_short)
    load_lookups(conn, openalex_dir, golden_by_id)
    load_crossref(conn, raw_dir / "crossref")
    conn.commit()
    conn.close()


def load_golden_rows(conn):
    """Read golden rows from the database as dictionaries."""
    rows = []
    for row in conn.execute("SELECT * FROM golden ORDER BY golden_id"):
        rows.append(dict(row))
    return rows


def load_kept_ids(conn):
    """Read all kept author record IDs from the database."""
    return [
        row["openalex_id"]
        for row in conn.execute(
            "SELECT openalex_id FROM author_records WHERE kept = 1 ORDER BY record_id"
        )
    ]


def load_works_by_record(conn):
    """Read the mapping of author record IDs to work IDs."""
    mapping = {}
    for row in conn.execute("SELECT work_id, author_record_id FROM work_records"):
        mapping.setdefault(row["author_record_id"], set()).add(row["work_id"])
    return mapping


def load_works(conn):
    """Read all works with their authorships grouped by work ID."""
    works = {}
    for row in conn.execute("SELECT * FROM openalex_works"):
        works[row["work_id"]] = {
            "work_id": row["work_id"],
            "doi": row["doi"] or "",
            "title": row["title"] or "",
            "publication_year": row["publication_year"],
            "publication_date": row["publication_date"] or "",
            "type": row["type"] or "",
            "venue": row["venue"] or "",
            "source": row["source"],
            "arxiv_ids": row["arxiv_ids"] or "" if "arxiv_ids" in row.keys() else "",
            "authorships": [],
        }
    for row in conn.execute("SELECT * FROM authorships ORDER BY work_id, position, authorship_id"):
        work = works.get(row["work_id"])
        if work is None:
            continue
        work["authorships"].append(
            {
                "author_id": row["author_id"],
                "author_name": row["author_name"] or "",
                "raw_author_name": row["raw_author_name"] or row["author_name"] or "",
                "position": row["position"],
                "institution_name": row["institution_name"] or "",
                "ror_id": row["ror_id"] or "",
            }
        )
    return works


def load_neighbours(conn):
    """Read the lab neighbour list from the database."""
    return [dict(row) for row in conn.execute("SELECT * FROM lab_neighbours ORDER BY neighbour_id")]


def load_lookups_by_golden(conn):
    """Read OpenAlex second-lookup rows grouped by golden ID."""
    mapping = {}
    for row in conn.execute("SELECT * FROM openalex_lookups ORDER BY lookup_id"):
        mapping.setdefault(row["golden_id"], []).append(dict(row))
    return mapping


def load_crossref_rows(conn):
    """Read all Crossref rows from the database."""
    return [dict(row) for row in conn.execute("SELECT * FROM crossref_works")]


def clear_compare(conn):
    """Remove stored matches and findings before a new comparison run."""
    conn.execute("DELETE FROM findings")
    conn.execute("DELETE FROM matches")


def store_compare(conn, matches_by_set, findings_by_set):
    """Store matches and findings for all evaluated rule sets."""
    for rule_set, matches in matches_by_set.items():
        for match in matches:
            conn.execute(
                """
                INSERT OR IGNORE INTO matches
                (rule_set, golden_id, work_id, rule, is_main)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    rule_set,
                    match["golden_id"],
                    match["work_id"],
                    match["rule"],
                    match["is_main"],
                ),
            )
    for rule_set, findings in findings_by_set.items():
        for finding in findings:
            conn.execute(
                """
                INSERT INTO findings
                (rule_set, problem, golden_id, work_id, related_work_id, detail)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    rule_set,
                    finding["problem"],
                    finding.get("golden_id"),
                    finding.get("work_id"),
                    finding.get("related_work_id"),
                    finding.get("detail") or "",
                ),
            )


def count_golden_without_match(conn, rule_set):
    """Count golden rows that have no main match under a rule set."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS total FROM golden g
        WHERE NOT EXISTS (
            SELECT 1 FROM matches m
            WHERE m.golden_id = g.golden_id AND m.rule_set = ? AND m.is_main = 1
        )
        """,
        (rule_set,),
    ).fetchone()
    return row["total"]


def finding_counts(conn, rule_set):
    """Count findings per problem type for a rule set."""
    return {
        row["problem"]: row["total"]
        for row in conn.execute(
            "SELECT problem, COUNT(*) AS total FROM findings WHERE rule_set = ? GROUP BY problem",
            (rule_set,),
        )
    }
