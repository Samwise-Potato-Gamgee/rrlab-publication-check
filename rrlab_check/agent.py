"""Local Ollama agent for judging publication problem cases.
It reads only saved API answers and never reads answer columns.
"""
import csv
import hashlib
import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from pathlib import Path

import ollama
import requests
from dotenv import load_dotenv

from . import config, database
from .clean import (
    clean_doi,
    clean_name,
    clean_title,
    decode_entities,
    first_author_matches,
    is_karsten_berns,
)

OLLAMA_MODEL = "qwen3:8b"
OLLAMA_RUN = "qwen3-8b_v2"
DEEPSEEK_RUN = "deepseek-flash_v2"
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-flash"
MODEL_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": 2048}
VISIBLE_CASE_FIELDS = (
    "case_id",
    "problem",
    "title",
    "first_author",
    "lab_year",
    "openalex_year",
    "venue",
    "doi",
    "openalex_url",
    "other_authors",
)
ALLOWED_FIELDS = VISIBLE_CASE_FIELDS
VERDICTS_BY_PROBLEM = {
    "extra": ("real", "other_version", "wrong_author", "unsure"),
    "missing": (
        "not_there",
        "outside_default_search",
        "name_not_linked",
        "not_his",
        "other_version",
        "unsure",
    ),
    "wrong_year": ("both_ok", "lab_right", "openalex_right", "unsure"),
}
ANSWER_COLUMNS = (
    "case_id",
    "source",
    "source_case_id",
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
    "verdict",
    "reason",
    "evidence",
    "note",
    "elapsed_seconds",
    "tool_call_count",
    "model",
    "prompt_tokens",
    "completion_tokens",
    "cost_usd",
)

SYSTEM_PROMPT = """You judge publication problem cases for Karsten Berns of the Robotics Research Lab (RRLab) at RPTU Kaiserslautern-Landau. You receive the case and a complete numbered fact list collected by code from Crossref, OpenAlex, an OpenAlex title search and the lab list. You have no tools. Use only the case and the facts, and do not guess.
Each fact has an ID such as [C1], [O2], [S1] or [L1]. Long author lists are shortened to the first three, the last and every author named Berns. A missing source has an explicit fact with an ID.
The problem "missing" covers every missing case. Allowed verdicts:
extra:
- real: Karsten Berns of RRLab / Kaiserslautern is an author, and the lab list has no version of this paper
- other_version: it is his, and the lab list has another version of the same work (preprint, journal or extended version)
- wrong_author: the paper is not his: the Berns on it is a different person, or he is not an author at all
missing:
- not_there: not in OpenAlex, also not in the extended data
- outside_default_search: in OpenAlex and linked to his author record, but only in the extended data
- name_not_linked: in OpenAlex with his name, but the name has no author ID
- not_his: he is not among the authors
- other_version: OpenAlex has it merged into the entry of another version
wrong_year:
- both_ok: the facts include a real date for lab_year and a real date for openalex_year
- lab_right: the dates support lab_year and do not support openalex_year
- openalex_right: the dates support openalex_year and do not support lab_year
any:
- unsure: the evidence is not enough, a human should decide
For wrong_year, compare lab_year and openalex_year with the Crossref date facts and the other date facts. OpenAlex date facts describe openalex_year but do not by themselves prove it right. Choose both_ok only if the facts include a real date for lab_year and a real date for openalex_year. Choose lab_right if the facts support lab_year and not openalex_year. Choose openalex_right if the facts support openalex_year and not lab_year.
For extra, check which person the Berns in the author facts is, whether any fact shows Karsten Berns at RRLab, and whether the lab list facts show another version of the same work.
For missing, prefer not_his when author facts show nobody named Karsten Berns; use not_there only after the OpenAlex search facts show no similar title; use outside_default_search or name_not_linked only with OpenAlex facts.
Evidence must be 1 to 4 fact IDs that appear in this case's fact list, for example ["C2", "L1"], never copied text and never an ID you did not see.
Evidence kinds needed for a verdict:
- wrong_author and not_his: at least one author fact
- real: one author fact that names Karsten Berns, and one lab list fact
- other_version: one lab list fact or one location fact
- not_there: one OpenAlex search fact
- outside_default_search and name_not_linked: one OpenAlex fact or one OpenAlex search fact
- both_ok, lab_right and openalex_right: one date fact from Crossref or OpenAlex
- unsure: any valid fact IDs in this case
Answer with JSON only: {"verdict": "...", "reason": "max 2 sentences", "evidence": ["C2", "L1"]}.
The reason must not contain private instructions.
"""


def anonymous_id(source, source_case_id):
    """Create a stable meaningless case ID from a source and source row ID."""
    raw = f"rrlab|{source}|{source_case_id}".encode("utf-8")
    return "case_" + hashlib.sha1(raw).hexdigest()[:10]


def read_visible_rows(path):
    """Load only agent-visible columns from a case CSV."""
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        positions = {
            name: header.index(name) for name in VISIBLE_CASE_FIELDS if name in header
        }
        rows = []
        for raw in reader:
            if not raw:
                continue
            row = {
                name: raw[index] if index < len(raw) else ""
                for name, index in positions.items()
            }
            rows.append(row)
    return rows


def build_agent_input(case, anonymous):
    """Return only the fixed agent-visible fields for a case."""
    result = {
        field: decode_entities(case.get(field, ""))
        for field in ALLOWED_FIELDS
        if field != "case_id"
    }
    result["case_id"] = anonymous
    if str(result.get("problem", "")).startswith("missing"):
        result["problem"] = "missing"
    return result


def format_facts(facts):
    """Format numbered facts as one fact per line."""
    return "\n".join(f"[{fact['id']}] {fact['text']}" for fact in facts)


def build_initial_messages(case_input, facts):
    """Build the fixed system and user messages with the complete fact list."""
    user_text = (
        json.dumps({"case": case_input}, ensure_ascii=False)
        + "\nFACTS:\n"
        + format_facts(facts)
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]


def collect_case_facts(case_input, tools):
    """Collect all Crossref, OpenAlex, search and lab list facts before the model runs."""
    facts = []
    counters = {}
    lookups = []
    work_id = case_input.get("openalex_url") or ""
    results = [
        ("get_crossref", tools.crossref_summary(case_input.get("doi") or "")),
        (
            "get_openalex",
            tools.openalex_summary(work_id, case_input)
            if work_id
            else {"found": False, "work_id": "", "note": "no OpenAlex work URL in this case"},
        ),
        ("search_openalex", tools.search_openalex(case_input.get("title") or "", case_input)),
        ("search_lab_list", tools.search_lab_list(case_input.get("title") or "", case_input)),
    ]
    for name, result in results:
        new_facts = tool_facts(name, result, counters)
        facts.extend(new_facts)
        lookups.append({"tool": name, "result": result, "fact_ids": [f["id"] for f in new_facts]})
    return facts, lookups


def mixed_cases(cases):
    """Return cases in a fixed mixed order using a constant seed."""
    ordered = list(cases)
    random.Random(20261216).shuffle(ordered)
    return ordered


def load_cases(practice=False):
    """Load real and trap cases, or practice cases, with only visible fields."""
    if practice:
        rows = read_visible_rows(config.DATA_DIR / "practice_cases.csv")
        for row in rows:
            row["_source"] = "practice"
        return rows
    real_rows = read_visible_rows(config.RESULTS_DIR / "cases_to_judge.csv")
    trap_rows = read_visible_rows(config.DATA_DIR / "trap_cases.csv")
    for row in real_rows:
        row["_source"] = "real"
    for row in trap_rows:
        row["_source"] = "trap"
    return mixed_cases(real_rows + trap_rows)


def first_text(value):
    """Return the first text value from a string or list field."""
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


def parse_int(value):
    """Return the first integer found in a value, or None."""
    match_obj = re.search(r"\d+", str(value or ""))
    return int(match_obj.group(0)) if match_obj else None


def trim_authors(authors):
    """Keep the first three, the last and every author named Berns."""
    if len(authors) <= 4:
        chosen = list(range(len(authors)))
    else:
        chosen = [0, 1, 2, len(authors) - 1]
        for index, author in enumerate(authors):
            family = clean_name(author.get("family") or decode_entities(author.get("name") or ""))
            if "berns" in family.split():
                chosen.append(index)
        chosen = sorted(set(chosen))
    shortened = [authors[index] for index in chosen]
    return len(authors), shortened


FACT_PREFIXES = {
    "get_crossref": "C",
    "get_openalex": "O",
    "search_openalex": "S",
    "search_lab_list": "L",
}


def is_berns_name(name):
    """Return True when the cleaned name contains the family name Berns."""
    return "berns" in clean_name(name).split()


def is_karsten_berns_name(name, affiliation=""):
    """Return True when the shared name rule accepts Karsten Berns."""
    return is_karsten_berns(name, affiliation=affiliation)


def add_fact(facts, counters, prefix, kind, source, text, **extra):
    """Add one numbered fact and return it."""
    counters[prefix] = counters.get(prefix, 0) + 1
    fact = {
        "id": f"{prefix}{counters[prefix]}",
        "kind": kind,
        "source": source,
        "text": text,
    }
    fact.update(extra)
    facts.append(fact)
    return fact


def crossref_facts(result, counters):
    """Turn one Crossref summary into short numbered facts."""
    facts = []
    prefix = "C"
    if not result.get("found"):
        note = result.get("note") or "no record found"
        add_fact(facts, counters, prefix, "absence", "crossref", f"Crossref: {note} for DOI {result.get('doi') or 'unknown'}")
        return facts
    title = decode_entities(result.get("title") or "")
    if title:
        add_fact(facts, counters, prefix, "title", "crossref", f"Crossref title: {title}")
    authors = result.get("authors") or []
    for author in authors:
        affiliations = author.get("affiliations") or []
        aff_text = ", ".join(str(item) for item in affiliations) or "no affiliation"
        position = author.get("position") or ""
        name = decode_entities(decode_entities(author.get("name") or ""))
        text = f"Crossref author {position}: {name} ({decode_entities(aff_text)})"
        add_fact(facts, counters, prefix, "author", "crossref", text, names_karsten=is_karsten_berns_name(name, aff_text))
    if not any(is_berns_name(item.get("name") or "") for item in authors):
        count = result.get("author_count") or 0
        add_fact(facts, counters, prefix, "author", "crossref", f"Nobody named Berns is among the Crossref authors ({count} authors)", absence=True)
    years = result.get("years") or {}
    for label in ("issued", "print", "online"):
        year = years.get(label)
        if isinstance(year, int):
            add_fact(facts, counters, prefix, "date", "crossref", f"Crossref {label} year: {year}")
    conference_year = result.get("conference_year")
    if isinstance(conference_year, int):
        conference_name = result.get("conference_name") or ""
        text = f"Crossref conference year: {conference_year}"
        if conference_name:
            text += f" ({conference_name})"
        add_fact(facts, counters, prefix, "date", "crossref", text)
    container = decode_entities(result.get("container_title") or "")
    kind = result.get("type") or ""
    if container or kind:
        add_fact(facts, counters, prefix, "venue", "crossref", f"Crossref container: {container or 'unknown'}; type: {kind or 'unknown'}")
    return facts


def openalex_facts(result, counters):
    """Turn one OpenAlex summary into short numbered facts."""
    facts = []
    prefix = "O"
    if not result.get("found"):
        note = result.get("note") or "no saved work"
        add_fact(facts, counters, prefix, "absence", "openalex", f"OpenAlex: {note} for {result.get('work_id') or 'unknown'}")
        return facts
    title = decode_entities(result.get("title") or "")
    if title:
        add_fact(facts, counters, prefix, "title", "openalex", f"OpenAlex title: {title}")
    year = result.get("year")
    date = result.get("date") or ""
    if year is not None or date:
        add_fact(facts, counters, prefix, "date", "openalex", f"OpenAlex year: {year}; publication date: {date or 'unknown'}")
    authors = result.get("authors") or []
    for author in authors:
        affiliations = author.get("affiliations") or []
        parts = []
        for item in affiliations:
            if isinstance(item, dict):
                label = decode_entities(item.get("name") or "unknown")
                if item.get("ror"):
                    label += f" ({item.get('ror')})"
                parts.append(label)
            elif item:
                parts.append(str(item))
        aff_text = ", ".join(parts) or "no affiliation"
        position = author.get("position") or ""
        name = decode_entities(decode_entities(author.get("name") or ""))
        author_id = author.get("author_id") or "none"
        text = f"OpenAlex author {position}: {name} ({aff_text}); author ID: {author_id}"
        add_fact(facts, counters, prefix, "author", "openalex", text, names_karsten=is_karsten_berns_name(name, aff_text))
    if not any(is_berns_name(item.get("name") or "") for item in authors):
        count = result.get("author_count") or 0
        add_fact(facts, counters, prefix, "author", "openalex", f"Nobody named Berns is among the OpenAlex authors ({count} authors)", absence=True)
    locations = result.get("locations") or []
    for location in locations:
        text = (
            f"OpenAlex location: {location.get('source') or 'unknown'}; "
            f"version: {location.get('version') or 'unknown'}; "
            f"DOI: {location.get('doi') or 'none'}; "
            f"landing page: {location.get('landing_page_url') or 'none'}; "
            f"primary: {bool(location.get('is_primary'))}"
        )
        add_fact(facts, counters, prefix, "location", "openalex", text)
    if not locations:
        add_fact(facts, counters, prefix, "note", "openalex", "OpenAlex: no locations saved for this work")
    return facts


def search_openalex_facts(rows, counters):
    """Turn OpenAlex title search rows into numbered facts."""
    facts = []
    prefix = "S"
    if not rows:
        add_fact(facts, counters, prefix, "search", "search_openalex", "No similar title found in OpenAlex.")
        return facts
    for index, row in enumerate(rows, start=1):
        names = ", ".join(row.get("authors") or []) or "none"
        text = (
            f"OpenAlex search result {index} ({row.get('source') or 'unknown'}): "
            f"{row.get('title') or ''}; year: {row.get('year')}; "
            f"DOI: {row.get('doi') or 'none'}; authors: {names} "
            f"({row.get('author_count') or 0} authors); similarity: {row.get('similarity')}"
        )
        add_fact(facts, counters, prefix, "search", "search_openalex", text)
    return facts


def lab_list_facts(rows, counters):
    """Turn lab list search rows into numbered facts."""
    facts = []
    prefix = "L"
    if not rows:
        add_fact(facts, counters, prefix, "absence", "lab_list", "No similar title found in lab list.")
        return facts
    for index, row in enumerate(rows, start=1):
        text = (
            f"Lab list match {index} ({row.get('source') or 'unknown'}): "
            f"{row.get('title') or ''}; first author: {row.get('first_author') or ''}; "
            f"year: {row.get('year') or ''}; venue: {row.get('venue') or ''}; "
            f"similarity: {row.get('similarity')}"
        )
        add_fact(facts, counters, prefix, "lab", "lab_list", text)
    return facts


def tool_facts(name, result, counters):
    """Build the numbered facts for one tool result."""
    if name == "get_crossref":
        return crossref_facts(result if isinstance(result, dict) else {}, counters)
    if name == "get_openalex":
        return openalex_facts(result if isinstance(result, dict) else {}, counters)
    if name == "search_openalex":
        return search_openalex_facts(result if isinstance(result, list) else [], counters)
    if name == "search_lab_list":
        return lab_list_facts(result if isinstance(result, list) else [], counters)
    facts = []
    add_fact(facts, counters, "S", "error", "search_openalex", f"Unknown tool: {name}")
    return facts


class AgentTools:
    """Tool implementations backed only by saved local answers."""

    def __init__(self):
        """Load local indexes for Crossref, OpenAlex, lab list and searches."""
        self.crossref_by_doi, self.crossref_missing = self.index_crossref()
        self.works_by_id = self.index_openalex()
        self.lab_entries = self.load_lab_entries()
        self.searches = self.load_searches()

    def load_json_file(self, path):
        """Read a JSON file and return an empty object on failure."""
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def index_crossref(self):
        """Index saved Crossref records by cleaned DOI."""
        by_doi = {}
        missing = set()
        raw_dir = config.RAW_DIR
        for path in raw_dir.rglob("*.json"):
            data = self.load_json_file(path)
            if not isinstance(data, dict):
                continue
            if data.get("_not_found"):
                doi = clean_doi(data.get("_lookup_value") or data.get("doi"))
                if doi:
                    missing.add(doi)
                continue
            message = data.get("message")
            if not isinstance(message, dict):
                continue
            items = message.get("items")
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("DOI"):
                        by_doi[clean_doi(item.get("DOI"))] = item
            elif message.get("DOI"):
                by_doi[clean_doi(message.get("DOI"))] = message
        return by_doi, missing

    def index_openalex(self):
        """Index saved OpenAlex works by short work ID."""
        works = {}

        def walk(node):
            """Walk a raw JSON value and index OpenAlex work dictionaries."""
            if isinstance(node, dict):
                raw_id = node.get("id")
                if (
                    isinstance(raw_id, str)
                    and "/W" in raw_id
                    and "authorships" in node
                ):
                    works[database.short_id(raw_id)] = node
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        for path in config.RAW_DIR.rglob("*.json"):
            data = self.load_json_file(path)
            if data:
                walk(data)
        return works

    def load_lab_entries(self):
        """Load golden and neighbour lab list entries without any note column."""
        entries = []
        golden_path = config.GOLDEN_PATH
        with open(golden_path, newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                entries.append(
                    {
                        "source": "golden",
                        "title": decode_entities(row.get("title") or ""),
                        "first_author": row.get("first_author") or "",
                        "year": row.get("year") or "",
                        "venue": row.get("venue") or "",
                    }
                )
        neighbour_path = config.NEIGHBOURS_PATH
        with open(neighbour_path, newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                entries.append(
                    {
                        "source": "neighbour",
                        "title": decode_entities(row.get("title") or ""),
                        "first_author": row.get("first_author") or "",
                        "year": row.get("year") or "",
                        "venue": row.get("venue") or "",
                    }
                )
        return entries

    def load_searches(self):
        """Load saved OpenAlex title searches by cleaned title and corpus."""
        searches = {}
        search_dir = config.RAW_DIR / "agent_searches"
        if not search_dir.exists():
            return searches
        for path in sorted(search_dir.glob("*.json")):
            data = self.load_json_file(path)
            if not isinstance(data, dict):
                continue
            query = clean_title(data.get("query"))
            corpus = data.get("corpus") or "default"
            response = data.get("response") or {}
            if data.get("_corpus_all_rejected"):
                results = []
            elif isinstance(response, dict):
                results = response.get("results") or []
            else:
                results = []
            searches[(query, corpus)] = results
        return searches

    def crossref_authors(self, message):
        """Build a short list of Crossref authors with affiliations."""
        authors = []
        for index, item in enumerate(message.get("author") or [], start=1):
            given = str(item.get("given") or "").strip()
            family = str(item.get("family") or "").strip()
            name = f"{given} {family}".strip() or str(item.get("name") or "")
            affiliations = []
            for aff in item.get("affiliation") or []:
                if isinstance(aff, dict) and aff.get("name"):
                    affiliations.append(str(aff.get("name")))
                elif isinstance(aff, str) and aff:
                    affiliations.append(aff)
            authors.append(
                {
                    "name": name,
                    "given": given,
                    "family": family,
                    "position": index,
                    "affiliations": affiliations,
                }
            )
        count, short = trim_authors(authors)
        return count, short

    def crossref_conference(self, message):
        """Return the conference name and year from Crossref assertion or event."""
        name = ""
        year = None
        for entry in message.get("assertion") or []:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("name") or "").casefold()
            value = entry.get("value")
            if "conference" in label and "year" in label:
                year = parse_int(value)
            elif "conference" in label and ("name" in label or "title" in label):
                name = str(value or "")
        if not name or year is None:
            event = message.get("event") or {}
            if isinstance(event, dict):
                if not name:
                    name = str(event.get("name") or "")
                if year is None:
                    year = parse_int(event.get("start-date") or event.get("year"))
        return name, year

    def crossref_summary(self, doi):
        """Return a short Crossref summary from saved data for one DOI."""
        key = clean_doi(doi)
        if key in self.crossref_by_doi:
            message = self.crossref_by_doi[key]
            count, authors = self.crossref_authors(message)
            conference_name, conference_year = self.crossref_conference(message)
            return {
                "found": True,
                "doi": clean_doi(message.get("DOI")) or key,
                "title": decode_entities(first_text(message.get("title"))),
                "author_count": count,
                "authors": authors,
                "years": {
                    "issued": database.date_year(message, "issued"),
                    "print": database.date_year(message, "published-print"),
                    "online": database.date_year(message, "published-online"),
                },
                "conference_name": conference_name,
                "conference_year": conference_year,
                "container_title": decode_entities(first_text(message.get("container-title"))),
                "type": message.get("type") or "",
            }
        if key in self.crossref_missing:
            return {"found": False, "doi": key, "note": "not in Crossref"}
        return {"found": False, "doi": key, "note": "no saved Crossref answer"}

    def openalex_authors(self, raw):
        """Build a short list of OpenAlex authors with IDs and affiliations."""
        authors = []
        for index, item in enumerate(raw.get("authorships") or [], start=1):
            author = item.get("author") or {}
            name = decode_entities(str(author.get("display_name") or ""))
            affiliations = []
            for institution in item.get("institutions") or []:
                if not isinstance(institution, dict):
                    continue
                affiliations.append(
                    {
                        "name": institution.get("display_name") or "",
                        "ror": institution.get("ror") or "",
                    }
                )
            authors.append(
                {
                    "name": name,
                    "family": name.split()[-1] if name.split() else "",
                    "position": index,
                    "author_id": database.short_id(author.get("id") or ""),
                    "affiliations": affiliations,
                }
            )
        return authors

    def override_openalex_year(self, work_id, year, date, case):
        """Replace an OpenAlex year when a wrong-year case changed it."""
        if not case or case.get("problem") != "wrong_year" or not case.get("openalex_url"):
            return year, date
        target = database.short_id(case.get("openalex_url"))
        if database.short_id(work_id) != target:
            return year, date
        wanted = parse_int(case.get("openalex_year"))
        if wanted is None or wanted == year:
            return year, date
        changed_date = re.sub(r"^\d{4}", str(wanted), str(date or ""), count=1)
        if not re.match(r"^\d{4}", str(date or "")):
            changed_date = str(wanted)
        return wanted, changed_date

    def openalex_summary(self, work_id, case=None):
        """Return a short OpenAlex summary from saved data for one work ID."""
        short = database.short_id(work_id)
        raw = self.works_by_id.get(short)
        if not raw:
            return {"found": False, "work_id": short, "note": "no saved OpenAlex work"}
        year = raw.get("publication_year")
        date = raw.get("publication_date") or ""
        year, date = self.override_openalex_year(raw.get("id") or short, year, date, case)
        authors = self.openalex_authors(raw)
        count, short_authors = trim_authors(authors)
        locations = []
        for location in raw.get("locations") or []:
            if not isinstance(location, dict):
                continue
            source = location.get("source") or {}
            locations.append(
                {
                    "source": source.get("display_name") or "",
                    "landing_page_url": location.get("landing_page_url") or "",
                    "doi": clean_doi(location.get("doi")),
                    "version": location.get("version") or "",
                    "is_primary": bool(location.get("is_primary")),
                }
            )
        if not locations and raw.get("primary_location"):
            location = raw.get("primary_location") or {}
            source = location.get("source") or {}
            locations.append(
                {
                    "source": source.get("display_name") or "",
                    "landing_page_url": location.get("landing_page_url") or "",
                    "doi": clean_doi(location.get("doi")),
                    "version": location.get("version") or "",
                    "is_primary": True,
                }
            )
        return {
            "found": True,
            "work_id": database.short_id(raw.get("id") or short),
            "title": decode_entities(raw.get("title") or ""),
            "year": year,
            "date": date,
            "type": raw.get("type") or "",
            "author_count": count,
            "authors": short_authors,
            "locations": locations,
        }

    def short_names(self, raw):
        """Return a short list of author names for a saved OpenAlex work."""
        authors = self.openalex_authors(raw)
        count, short = trim_authors(authors)
        return count, [item.get("name") or "" for item in short]

    def search_openalex(self, title, case=None):
        """Return the best five saved OpenAlex title matches with data source."""
        key = clean_title(title)
        default_results = self.searches.get((key, "default")) or []
        extended_results = self.searches.get((key, "all")) or []
        candidates = {}
        for result in default_results:
            raw_id = database.short_id(result.get("id") or "")
            if raw_id:
                candidates[raw_id] = (result, "default")
        for result in extended_results:
            raw_id = database.short_id(result.get("id") or "")
            if raw_id and raw_id not in candidates:
                candidates[raw_id] = (result, "extended")
        if not candidates:
            scored = []
            for raw_id, raw in self.works_by_id.items():
                score = SequenceMatcher(None, key, clean_title(raw.get("title"))).ratio()
                if score >= 0.55:
                    scored.append((score, raw_id, raw))
            scored.sort(reverse=True, key=lambda item: (item[0], item[1]))
            for score, raw_id, raw in scored[:5]:
                candidates[raw_id] = (raw, "local")
        rows = []
        for raw_id, (raw, source) in candidates.items():
            score = SequenceMatcher(None, key, clean_title(raw.get("title"))).ratio()
            year = raw.get("publication_year")
            if case and case.get("problem") == "wrong_year":
                target = database.short_id(case.get("openalex_url") or "")
                if target and target == raw_id:
                    wanted = parse_int(case.get("openalex_year"))
                    if wanted is not None and wanted != year:
                        year = wanted
            count, names = self.short_names(raw)
            rows.append(
                {
                    "openalex_id": raw_id,
                    "title": decode_entities(raw.get("title") or ""),
                    "year": year,
                    "doi": clean_doi(raw.get("doi")),
                    "source": source,
                    "similarity": round(score, 3),
                    "author_count": count,
                    "authors": names,
                }
            )
        rows.sort(key=lambda item: (-item["similarity"], item["openalex_id"]))
        return rows[:5]

    def search_lab_list(self, title, case=None):
        """Return the three most similar lab list entries without notes."""
        key = clean_title(title)
        scored = []
        for index, entry in enumerate(self.lab_entries):
            score = SequenceMatcher(None, key, clean_title(entry["title"])).ratio()
            scored.append((score, index, entry))
        scored.sort(key=lambda item: (-item[0], item[1]))
        rows = []
        for score, _, entry in scored[:3]:
            year = entry["year"]
            if (
                case
                and case.get("problem") == "wrong_year"
                and entry["source"] == "golden"
                and clean_title(entry["title"]) == key
                and first_author_matches(entry["first_author"], case.get("first_author") or "")
                and case.get("lab_year")
            ):
                year = str(case.get("lab_year"))
            rows.append(
                {
                    "source": entry["source"],
                    "title": decode_entities(entry["title"]),
                    "first_author": decode_entities(entry["first_author"]),
                    "year": year,
                    "venue": decode_entities(entry["venue"]),
                    "similarity": round(score, 3),
                }
            )
        return rows

    def call(self, name, arguments, case):
        """Run one tool by name and return the short result dictionary."""
        args = arguments if isinstance(arguments, dict) else {}
        if name == "get_crossref":
            return self.crossref_summary(args.get("doi") or case.get("doi") or "")
        if name == "get_openalex":
            work_id = args.get("work_id") or case.get("openalex_url") or ""
            return self.openalex_summary(work_id, case)
        if name == "search_openalex":
            return self.search_openalex(args.get("title") or case.get("title") or "", case)
        if name == "search_lab_list":
            return self.search_lab_list(args.get("title") or case.get("title") or "", case)
        return {"error": f"unknown tool: {name}"}


def parse_json_text(text):
    """Parse a JSON object from model text, ignoring think blocks and fences."""
    cleaned = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S | re.I)
    cleaned = cleaned.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        return value if isinstance(value, dict) else None
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            value = json.loads(cleaned[start:end + 1])
            return value if isinstance(value, dict) else None
        except Exception:
            return None


def evidence_fits(verdict, chosen):
    """Return True when the chosen facts fit the verdict kind rule."""
    if verdict == "unsure":
        return True
    if verdict in ("wrong_author", "not_his"):
        return any(fact.get("kind") == "author" for fact in chosen)
    if verdict == "real":
        has_author = any(fact.get("kind") == "author" and fact.get("names_karsten") for fact in chosen)
        has_lab = any(fact.get("source") == "lab_list" for fact in chosen)
        return has_author and has_lab
    if verdict == "other_version":
        return any(fact.get("source") == "lab_list" or fact.get("kind") == "location" for fact in chosen)
    if verdict == "not_there":
        return any(fact.get("source") == "search_openalex" for fact in chosen)
    if verdict in ("outside_default_search", "name_not_linked"):
        return any(fact.get("source") in ("openalex", "search_openalex") for fact in chosen)
    if verdict in ("both_ok", "lab_right", "openalex_right"):
        return any(fact.get("kind") == "date" and fact.get("source") in ("crossref", "openalex") for fact in chosen)
    return False


def validate_answer(answer, case, facts):
    """Validate verdict and fact-ID evidence, downgrading failures to unsure."""
    problem = case.get("problem") or ""
    allowed = VERDICTS_BY_PROBLEM.get(problem, ("unsure",))
    verdict = answer.get("verdict") if isinstance(answer, dict) else None
    reason = str(answer.get("reason") or "") if isinstance(answer, dict) else ""
    evidence = answer.get("evidence") if isinstance(answer, dict) else None
    base = {
        "verdict": "unsure",
        "reason": reason,
        "evidence": evidence if isinstance(evidence, list) else [],
        "note": "",
    }
    if verdict not in allowed:
        base["verdict"] = "unsure"
        base["note"] = "verdict not allowed"
        return base
    if not isinstance(evidence, list) or not (1 <= len(evidence) <= 4):
        base["verdict"] = "unsure"
        base["note"] = "evidence check failed: 1 to 4 fact IDs needed"
        return base
    by_id = {fact.get("id"): fact for fact in facts}
    chosen = []
    for item in evidence:
        if not isinstance(item, str) or item not in by_id:
            base["verdict"] = "unsure"
            base["note"] = f"evidence check failed: unknown fact ID {item}"
            return base
        chosen.append(by_id[item])
    if not evidence_fits(verdict, chosen):
        base["verdict"] = "unsure"
        base["note"] = f"evidence check failed: an evidence kind does not fit {verdict}"
        return base
    base["verdict"] = verdict
    base["note"] = ""
    return base


def answer_schema(problem):
    """Return the structured-output JSON schema for one problem."""
    allowed = list(VERDICTS_BY_PROBLEM.get(problem, ("unsure",)))
    return {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": allowed},
            "reason": {"type": "string"},
            "evidence": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[COSL][0-9]+$"},
                "minItems": 1,
                "maxItems": 4,
            },
            "tool": {"type": "string"},
            "arguments": {"type": "object"},
        },
    }


class OllamaModel:
    """Ollama chat backend for qwen3-8b with timeout and one retry."""

    key = OLLAMA_RUN

    def __init__(self):
        """Set up model metadata and accounting."""
        self.model_name = OLLAMA_MODEL
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost_usd = 0.0
        self.calls = 0
        self.errors = []
        self.lock = threading.Lock()

    def complete(self, messages, schema):
        """Send one chat request to Ollama, retrying once on a request error."""
        last_error = None
        for attempt in range(2):
            try:
                client = ollama.Client(timeout=180)
                response = client.chat(
                    model=OLLAMA_MODEL,
                    messages=messages,
                    format=schema,
                    options=MODEL_OPTIONS,
                )
                if isinstance(response, dict):
                    message = response.get("message") or {}
                    content = str(message.get("content") or "")
                    model_name = str(response.get("model") or OLLAMA_MODEL)
                else:
                    message = getattr(response, "message", None)
                    content = str(getattr(message, "content", "") or "")
                    model_name = str(getattr(response, "model", "") or OLLAMA_MODEL)
                with self.lock:
                    self.calls += 1
                    self.model_name = model_name
                return {
                    "content": content,
                    "model": model_name,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "cost_usd": 0.0,
                }
            except Exception as error:
                last_error = error
                if attempt == 0:
                    time.sleep(2)
        raise RuntimeError(f"Ollama request failed: {type(last_error).__name__}")


class DeepSeekModel:
    """DeepSeek chat backend with shared limits for concurrency, tokens and cost."""

    key = DEEPSEEK_RUN

    def __init__(self):
        """Set up shared accounting and check that the API key exists."""
        self.model_name = DEEPSEEK_MODEL
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost_usd = 0.0
        self.calls = 0
        self.errors = []
        self.lock = threading.Lock()
        self.budget_hit = False
        load_dotenv(config.ROOT / ".env")
        self.key = os.getenv("DEEPSEEK_API_KEY") or ""

    def complete(self, messages, schema):
        """Send one DeepSeek chat request with retries and token cost accounting."""
        if not self.key:
            raise RuntimeError("missing DEEPSEEK_API_KEY")
        with self.lock:
            if self.cost_usd >= 1.0:
                self.budget_hit = True
                raise RuntimeError("DeepSeek cost limit reached")
        payload = {
            "model": DEEPSEEK_MODEL,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }
        last_error = None
        for attempt in range(3):
            try:
                response = requests.post(
                    DEEPSEEK_URL,
                    headers=headers,
                    json=payload,
                    timeout=120,
                )
            except requests.RequestException as error:
                last_error = type(error).__name__
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(f"DeepSeek request failed: {last_error}")
            if response.status_code in (401, 403):
                raise PermissionError("DeepSeek API key refused")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"status {response.status_code}"
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(f"DeepSeek request failed: {last_error}")
            if response.status_code >= 400:
                raise RuntimeError(f"DeepSeek request failed: status {response.status_code}")
            data = response.json()
            choices = data.get("choices") or []
            message = (choices[0] if choices else {}).get("message") or {}
            content = str(message.get("content") or "")
            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
            cost = prompt_tokens / 1_000_000 * 0.30 + completion_tokens / 1_000_000 * 1.20
            with self.lock:
                self.calls += 1
                self.prompt_tokens += prompt_tokens
                self.completion_tokens += completion_tokens
                self.cost_usd += cost
                self.model_name = str(data.get("model") or self.model_name)
                if self.cost_usd > 1.0:
                    self.budget_hit = True
            if self.budget_hit:
                raise RuntimeError("DeepSeek cost limit reached")
            return {
                "content": content,
                "model": str(data.get("model") or DEEPSEEK_MODEL),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost_usd": cost,
            }
        raise RuntimeError(f"DeepSeek request failed: {last_error}")


def chat(messages, schema, model=None):
    """Send one chat request through the selected model backend and return its text."""
    backend = model or OllamaModel()
    return backend.complete(messages, schema)["content"]


def run_case(case_input, tools, model):
    """Collect all facts, ask the model once, and validate its answer."""
    started = time.perf_counter()
    facts, lookups = collect_case_facts(case_input, tools)
    schema = answer_schema(case_input.get("problem") or "")
    messages = build_initial_messages(case_input, facts)
    raw_answers = []
    usage = {"model": getattr(model, "model_name", ""), "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    validated = None
    try:
        result = model.complete(messages, schema)
        raw_answers.append(result["content"])
        usage = {
            "model": result.get("model") or getattr(model, "model_name", ""),
            "prompt_tokens": result.get("prompt_tokens") or 0,
            "completion_tokens": result.get("completion_tokens") or 0,
            "cost_usd": result.get("cost_usd") or 0.0,
        }
        parsed = parse_json_text(result["content"])
        if parsed is None:
            messages.append({"role": "assistant", "content": result["content"]})
            messages.append(
                {
                    "role": "user",
                    "content": "Your answer was not valid JSON. Return one valid JSON object only.",
                }
            )
            result = model.complete(messages, schema)
            raw_answers.append(result["content"])
            usage = {
                "model": result.get("model") or usage["model"],
                "prompt_tokens": usage["prompt_tokens"] + (result.get("prompt_tokens") or 0),
                "completion_tokens": usage["completion_tokens"] + (result.get("completion_tokens") or 0),
                "cost_usd": usage["cost_usd"] + (result.get("cost_usd") or 0.0),
            }
            parsed = parse_json_text(result["content"])
        if parsed is None:
            validated = {
                "verdict": "unsure",
                "reason": "",
                "evidence": [],
                "note": "invalid JSON",
            }
        else:
            validated = validate_answer(parsed, case_input, facts)
    except PermissionError:
        raise
    except Exception as error:
        if "cost limit" in str(error):
            raise
        validated = {
            "verdict": "unsure",
            "reason": "",
            "evidence": [],
            "note": f"model request failed: {type(error).__name__}",
        }
    elapsed = round(time.perf_counter() - started, 3)
    return {
        "case_id": case_input.get("case_id"),
        "input": case_input,
        "messages": messages,
        "tool_calls": lookups,
        "facts": facts,
        "raw_answers": raw_answers,
        "answer": validated,
        "model": usage.get("model") or getattr(model, "model_name", ""),
        "prompt_tokens": usage.get("prompt_tokens") or 0,
        "completion_tokens": usage.get("completion_tokens") or 0,
        "cost_usd": usage.get("cost_usd") or 0.0,
        "elapsed_seconds": elapsed,
        "completed": True,
    }


def answer_row(case_input, source, source_case_id, log):
    """Build one row for the agent answers CSV from a case log."""
    answer = log["answer"]
    return {
        "case_id": case_input.get("case_id") or "",
        "source": source,
        "source_case_id": source_case_id,
        "problem": case_input.get("problem") or "",
        "title": case_input.get("title") or "",
        "first_author": case_input.get("first_author") or "",
        "lab_year": case_input.get("lab_year") or "",
        "openalex_year": case_input.get("openalex_year") or "",
        "crossref_years": case_input.get("crossref_years") or "",
        "venue": case_input.get("venue") or "",
        "doi": case_input.get("doi") or "",
        "openalex_url": case_input.get("openalex_url") or "",
        "other_authors": case_input.get("other_authors") or "",
        "verdict": answer.get("verdict") or "",
        "reason": answer.get("reason") or "",
        "evidence": json.dumps(answer.get("evidence") or [], ensure_ascii=False),
        "note": answer.get("note") or "",
        "elapsed_seconds": log.get("elapsed_seconds") or 0,
        "tool_call_count": len(log.get("tool_calls") or []),
        "model": log.get("model") or "",
        "prompt_tokens": log.get("prompt_tokens") or 0,
        "completion_tokens": log.get("completion_tokens") or 0,
        "cost_usd": log.get("cost_usd") or 0,
    }


def existing_answer_ids(path):
    """Return case IDs already present in an agent answers CSV."""
    if not path.exists():
        return set()
    finished = set()
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row.get("case_id") and row.get("verdict"):
                finished.add(row["case_id"])
    return finished


def write_answer_row(path, row):
    """Append one answer row to a CSV file, writing the header on first use."""
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ANSWER_COLUMNS, extrasaction="ignore")
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def run_paths(run_key, practice=False, round_no=1):
    """Return answers, logs, report and metadata paths for one run."""
    base = config.RESULTS_DIR / "runs" / run_key
    if practice:
        base = base / "practice"
        return {
            "answers": base / f"round{round_no}_answers.csv",
            "logs": base / f"round{round_no}_logs",
            "report": base / f"round{round_no}_report.md",
            "meta": base / f"round{round_no}_meta.json",
        }
    return {
        "answers": base / "agent_answers.csv",
        "logs": base / "agent_logs",
        "report": base / "agent_report.md",
        "meta": base / "run_meta.json",
    }


def write_run_meta(path, model, run_key, errors):
    """Save model name, token totals, cost and call counts for one run."""
    payload = {
        "run": run_key,
        "model": model.model_name,
        "prompt_tokens": model.prompt_tokens,
        "completion_tokens": model.completion_tokens,
        "cost_usd": round(model.cost_usd, 6),
        "calls": model.calls,
        "errors": errors,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def select_model(run_key):
    """Create the model backend for a run key."""
    if run_key == DEEPSEEK_RUN:
        return DeepSeekModel()
    return OllamaModel()


def run_agent(practice=False, model=DEEPSEEK_RUN, round_no=1):
    """Run the selected model on main or practice cases with resume support."""
    if model == "both":
        order = [DEEPSEEK_RUN, OLLAMA_RUN]
    else:
        order = [model]
    for run_key in order:
        only_model = select_model(run_key)
        if run_key == DEEPSEEK_RUN and not only_model.key:
            print("DeepSeek API key is missing; continuing with the local model only.")
            continue
        try:
            run_one(run_key, only_model, practice, round_no)
        except PermissionError:
            print("DeepSeek API key was refused; continuing with the local model only.")
            continue
        except KeyboardInterrupt:
            raise
        except Exception as error:
            if run_key == DEEPSEEK_RUN and "missing DEEPSEEK_API_KEY" in str(error):
                print("DeepSeek API key is missing; continuing with the local model only.")
                continue
            raise


def run_one(run_key, model, practice, round_no):
    """Run every unfinished case for one model and write logs, answers and report."""
    rows = load_cases(practice=practice)
    paths = run_paths(run_key, practice, round_no)
    paths["logs"].mkdir(parents=True, exist_ok=True)
    finished = existing_answer_ids(paths["answers"])
    tools = AgentTools()
    work = []
    for position, raw_case in enumerate(rows, start=1):
        source = raw_case.get("_source") or "real"
        source_case_id = raw_case.get("case_id") or ""
        anon = anonymous_id(source, source_case_id)
        case_input = build_agent_input(raw_case, anon)
        if anon in finished:
            print(f"{position}/{len(rows)} {anon} skip finished")
            continue
        work.append((position, source, source_case_id, anon, case_input))
    lock = threading.Lock()
    errors = []

    def handle(entry):
        """Run one prepared case and return its result tuple."""
        position, source, source_case_id, anon, case_input = entry
        log = run_case(case_input, tools, model)
        log["source"] = source
        log["source_case_id"] = source_case_id
        log_path = paths["logs"] / f"{anon}.json"
        log_path.write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
        row = answer_row(case_input, source, source_case_id, log)
        with lock:
            write_answer_row(paths["answers"], row)
            verdict = log["answer"].get("verdict") or ""
            note = log["answer"].get("note") or ""
            suffix = f" ({note})" if note else ""
            print(f"{position}/{len(rows)} {anon} {case_input.get('problem')} -> {verdict}{suffix}", flush=True)
        return row

    if run_key == DEEPSEEK_RUN:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(handle, entry): entry for entry in work}
            for future in as_completed(futures):
                try:
                    future.result()
                except PermissionError:
                    errors.append("API key refused")
                    for pending in futures:
                        pending.cancel()
                    raise
                except Exception as error:
                    errors.append(f"{type(error).__name__}: {error}")
                    if "cost limit" in str(error):
                        for pending in futures:
                            pending.cancel()
    else:
        for entry in work:
            try:
                handle(entry)
            except Exception as error:
                errors.append(f"{type(error).__name__}: {error}")
    write_run_meta(paths["meta"], model, run_key, errors)
    from . import score

    mode = "practice" if practice else "main"
    if paths["answers"].exists():
        score.write_report(mode, paths["answers"], paths["report"])
    return model
