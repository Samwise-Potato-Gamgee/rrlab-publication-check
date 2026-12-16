"""Build the static report page and its embedded data."""
import csv
import json
import re
from pathlib import Path

from . import config, database, enrich, grades, match, score
from .clean import clean_ror, decode_entities

DOCS_DIR = config.ROOT / "docs"
VENDOR_PATH = DOCS_DIR / "vendor" / "echarts.min.js"

PROBLEM_LABELS = {
    "missing": "Missing paper",
    "missing_not_in_openalex": "Not in OpenAlex",
    "missing_other_author": "He is not named as an author",
    "missing_split_record": "Merged into the entry of another version",
    "missing_merged_with_other_version": "Merged into the entry of another version",
    "missing_outside_default_search": "In OpenAlex, but hidden from the normal search",
    "missing_name_not_linked": "His name is there, but not linked to his author record",
    "extra": "Extra paper",
    "duplicate": "Duplicate",
    "wrong_year": "Different year",
    "wrong_university": "Wrong university",
    "doubtful": "Doubtful candidate",
    "old_ror_only": "Old ROR ID only",
    "not_a_paper": "Not a paper",
}

VERDICT_LABELS = {
    "real": "Real extra paper",
    "other_version": "Other version",
    "wrong_author": "Wrong author",
    "not_there": "Not in OpenAlex",
    "outside_default_search": "Only in extended search",
    "name_not_linked": "Name not linked",
    "not_his": "Not his paper",
    "both_ok": "Both years are right",
    "lab_right": "Lab year is right",
    "openalex_right": "OpenAlex year is right",
    "unsure": "Passed on to a person",
}

GRADE_LABELS = {"strong": "Strong", "medium": "Medium", "open": "Open"}
STATUS_LABELS = {"found": "Found", "missing": "Missing", "extra": "Extra"}
CODE_LABELS = {**PROBLEM_LABELS, **VERDICT_LABELS}


def read_csv_rows(path):
    """Read a CSV file into a list of dictionaries."""
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def plain_text(value):
    """Decode entities and replace known codes in text with plain words."""
    text = decode_entities(value)
    for code in sorted(CODE_LABELS, key=len, reverse=True):
        if code in ("extra", "real", "missing"):
            continue
        text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(code)}(?![A-Za-z0-9_])", CODE_LABELS[code], text)
    return text


def plain_label(mapping, value):
    """Return the plain label for a known code, or a cleaned fallback."""
    raw = str(value or "")
    if not raw:
        return ""
    return mapping.get(raw, plain_text(raw))


def parse_test_proof(path):
    """Parse the markdown test proof table into row dictionaries."""
    if not Path(path).exists():
        return []
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 4 or cells[0].lower().startswith("bug"):
            continue
        if set(cells[0]) <= {"-", " ", ":"}:
            continue
        rows.append({"bug": cells[0], "test": cells[1].replace("_", " "), "caught": cells[2], "others": cells[3].replace("_", " ")})
    return rows


def selected_chart_works(conn, papers):
    """Return work IDs for found lab papers and extra papers."""
    ids = set()
    for paper in papers:
        if paper["source"] == "lab" and paper["full_found"] and paper["openalex_url"]:
            ids.add(paper["openalex_url"])
        elif paper["source"] == "extra" and paper["openalex_url"]:
            ids.add(paper["openalex_url"])
    return sorted(ids)


def papers_per_year(papers):
    """Return found, missing and extra counts per target year."""
    years = list(config.TARGET_YEARS)
    result = {year: {"year": year, "found": 0, "missing": 0, "extra": 0} for year in years}
    for paper in papers:
        if paper["source"] == "lab":
            year = paper["lab_year"]
            if year in result:
                result[year]["found" if paper["full_found"] else "missing"] += 1
        elif paper["source"] == "extra":
            year = paper["openalex_year"]
            if year in result:
                result[year]["extra"] += 1
    return [result[year] for year in years]


def top_institutions(conn, work_ids):
    """Return partner institutions with at least two selected works."""
    if not work_ids:
        return []
    placeholders = ",".join("?" for _ in work_ids)
    rows = conn.execute(
        f"SELECT work_id, institution_name, ror_id FROM authorships WHERE work_id IN ({placeholders})",
        work_ids,
    ).fetchall()
    excluded_rors = {clean_ror(config.OLD_ROR), clean_ror(config.NEW_ROR)}
    by_name = {}
    for row in rows:
        name = plain_text(row["institution_name"] or "").strip()
        ror = clean_ror(row["ror_id"])
        lowered = name.lower()
        if not name or ror in excluded_rors:
            continue
        if "rptu" in lowered or "kaiserslautern" in lowered or "rheinland-pfalz" in lowered:
            continue
        by_name.setdefault(name, set()).add(row["work_id"])
    counts = [{"name": name, "count": len(works)} for name, works in by_name.items() if len(works) >= 2]
    counts.sort(key=lambda item: (-item["count"], item["name"]))
    return counts


def top_topics(work_ids):
    """Return primary OpenAlex topics with at least two selected works."""
    mapping = enrich.load_topics_map()
    counts = {}
    for work_id in work_ids:
        topics = mapping.get(work_id) or []
        if not topics:
            continue
        ordered = sorted(topics, key=lambda item: -(item.get("score") or 0))
        name = plain_text(ordered[0].get("display_name") or "")
        if name:
            counts[name] = counts.get(name, 0) + 1
    result = [{"name": name, "count": count} for name, count in counts.items() if count >= 2]
    result.sort(key=lambda item: (-item["count"], item["name"]))
    return result


def review_links(row):
    """Return safe links to show with an agent review card."""
    links = []
    doi = (row.get("doi") or "").strip()
    if doi:
        value = doi if doi.lower().startswith("http") else f"https://doi.org/{doi}"
        links.append({"label": "DOI", "url": value})
    openalex_url = (row.get("openalex_url") or "").strip()
    if openalex_url:
        links.append({"label": "OpenAlex", "url": openalex_url})
    return links


def evidence_facts(run_dir, answer_row):
    """Return the cited fact dictionaries for one answer row."""
    try:
        evidence = json.loads(answer_row.get("evidence") or "[]")
    except (ValueError, TypeError):
        evidence = []
    path = Path(run_dir) / "agent_logs" / f"{answer_row.get('case_id') or ''}.json"
    if not path.exists():
        return []
    log = json.loads(path.read_text(encoding="utf-8"))
    facts = log.get("facts") or []
    by_id = {fact.get("id"): fact for fact in facts}
    result = []
    for item in evidence:
        if item in by_id:
            result.append({"id": item, "text": plain_text(by_id[item].get("text") or "")})
    return result


def plain_paper(paper):
    """Return a copy of a paper row with plain display labels."""
    item = dict(paper)
    item["title"] = plain_text(paper.get("title") or "")
    item["grade_reason"] = plain_text(paper.get("grade_reason") or "")
    item["grade_label"] = GRADE_LABELS.get(paper.get("grade"), plain_text(paper.get("grade")))
    item["status_label"] = STATUS_LABELS.get(paper.get("status"), plain_text(paper.get("status")))
    item["missing_reason"] = plain_label(PROBLEM_LABELS, paper.get("missing_reason"))
    item["notes"] = [plain_text(note) for note in paper.get("notes") or []]
    item["findings"] = [plain_label(PROBLEM_LABELS, value) for value in paper.get("findings") or []]
    item["rule_label"] = "Matched by DOI" if paper.get("rule") == "doi" else (
        "Matched by title" if paper.get("rule") else "No match"
    )
    item["lab"] = (
        {
            "title": plain_text((paper.get("lab") or {}).get("title") or ""),
            "year": (paper.get("lab") or {}).get("year") or "",
            "venue": plain_text((paper.get("lab") or {}).get("venue") or ""),
            "link": (paper.get("lab") or {}).get("link") or "",
        }
        if paper.get("lab")
        else None
    )
    item["openalex"] = (
        {
            "title": plain_text((paper.get("openalex") or {}).get("title") or ""),
            "year": (paper.get("openalex") or {}).get("year") or "",
            "venue": plain_text((paper.get("openalex") or {}).get("venue") or ""),
            "url": (paper.get("openalex") or {}).get("url") or "",
        }
        if paper.get("openalex")
        else None
    )
    publisher = paper.get("publisher") or {}
    item["publisher"] = {
        "found": bool(publisher.get("found")),
        "source": publisher.get("source") or "",
        "title": plain_text(publisher.get("title") or ""),
        "authors": plain_text(publisher.get("authors") or ""),
        "container": plain_text(publisher.get("container") or ""),
        "years": publisher.get("years") or [],
        "url": publisher.get("url") or "",
    }
    item["authors"] = [plain_text(author) for author in paper.get("authors") or []]
    return item


def build_review_rows(run_dir, answer_rows):
    """Build plain review cards for real answers in one run."""
    references = score.load_reference_verdicts()
    review = []
    for row in answer_rows:
        if row.get("source") != "real":
            continue
        reference = references.get(str(row.get("source_case_id") or ""), {})
        verdict = row.get("verdict") or ""
        correct = reference.get("my_verdict") or ""
        if verdict == "unsure":
            outcome = "passed"
        elif verdict and verdict == correct:
            outcome = "right"
        else:
            outcome = "wrong"
        review.append(
            {
                "case_id": row.get("case_id") or "",
                "source_case_id": row.get("source_case_id") or "",
                "title": plain_text(row.get("title") or ""),
                "first_author": plain_text(row.get("first_author") or ""),
                "problem": plain_label(PROBLEM_LABELS, row.get("problem")),
                "problem_code": score.problem_category(row.get("problem")),
                "lab_year": row.get("lab_year") or "",
                "openalex_year": row.get("openalex_year") or "",
                "crossref_years": plain_text(row.get("crossref_years") or ""),
                "venue": plain_text(row.get("venue") or ""),
                "doi": row.get("doi") or "",
                "openalex_url": row.get("openalex_url") or "",
                "other_authors": plain_text(row.get("other_authors") or ""),
                "answer": plain_label(VERDICT_LABELS, verdict),
                "reason": plain_text(row.get("reason") or ""),
                "note": plain_text(row.get("note") or ""),
                "outcome": outcome,
                "outcome_label": {"right": "Right", "wrong": "Wrong", "passed": "Passed on"}[outcome],
                "facts": evidence_facts(run_dir, row),
                "links": review_links(row),
                "checked_answer": plain_label(VERDICT_LABELS, correct),
                "checked_comment": plain_text(reference.get("my_comment") or ""),
                "checked_sure": plain_text(reference.get("how_sure") or ""),
                "checked_proof": plain_text(reference.get("proof") or ""),
            }
        )
    return review


def wrong_answer_rows(joined_rows):
    """Return plain wrong non-unsure answers with reasons and source group."""
    rows = []
    for row in joined_rows:
        verdict = row.get("verdict") or ""
        correct = row.get("correct") or ""
        if verdict and verdict != correct and verdict != "unsure":
            rows.append(
                {
                    "title": plain_text(row.get("title") or ""),
                    "group": "Trap case" if row.get("source") == "trap" else "Real case",
                    "problem": plain_label(PROBLEM_LABELS, row.get("problem")),
                    "answer": plain_label(VERDICT_LABELS, verdict),
                    "correct": plain_label(VERDICT_LABELS, correct),
                    "reason": plain_text(row.get("reason") or ""),
                }
            )
    return rows


def simple_quality(joined_rows, source):
    """Return simple-comparison quality for source group using all joined_rows as basis."""
    subset = [row for row in joined_rows if row.get("source") == source]
    baseline = score.simple_counts(subset, joined_rows)
    total = len(subset)
    return {
        "n": total,
        "right": baseline["right"],
        "wrong": baseline["not_right"],
        "passed": 0,
        "right_given": round(baseline["right"] / total, 3) if total else 0.0,
        "seconds": 0.0,
        "cost": 0.0,
    }


def agent_data():
    """Build agent review, quality and wrong-answer data for all runs."""
    cases = read_csv_rows(config.RESULTS_DIR / "cases_to_judge.csv")
    traps = read_csv_rows(config.DATA_DIR / "trap_cases.csv")
    runs = []
    for raw in score.load_main_runs():
        answer_rows = raw["answers"]
        joined = raw["joined"]
        answered_real = sum(1 for row in answer_rows if row.get("source") == "real" and row.get("verdict"))
        answered_trap = sum(1 for row in answer_rows if row.get("source") == "trap" and row.get("verdict"))
        real_rows = [row for row in joined if row.get("source") == "real"]
        trap_rows = [row for row in joined if row.get("source") == "trap"]
        review = build_review_rows(raw["dir"], answer_rows)
        meta = raw["meta"]
        runs.append(
            {
                "key": raw["key"],
                "label": raw["label"],
                "returned_model": meta.get("model") or "",
                "prompt_tokens": meta.get("prompt_tokens") or 0,
                "completion_tokens": meta.get("completion_tokens") or 0,
                "meta_cost": meta.get("cost_usd") or 0.0,
                "complete": answered_real >= len(cases) and answered_trap >= len(traps),
                "answered_real": answered_real,
                "answered_trap": answered_trap,
                "passed_count": sum(1 for item in review if item["outcome"] == "passed"),
                "review": review,
                "quality": {
                    "real": score.group_quality(real_rows, raw["dir"]),
                    "trap": score.group_quality(trap_rows, raw["dir"]),
                    "real_simple": simple_quality(joined, "real"),
                    "trap_simple": simple_quality(joined, "trap"),
                },
                "wrong_answers": wrong_answer_rows(joined),
            }
        )
    default_run = ""
    if runs:
        default_run = max(runs, key=lambda item: (item["quality"]["real"]["right"], item["key"]))["key"]
    unfinished = not runs or any(not item["complete"] for item in runs)
    return {
        "unfinished": unfinished,
        "expected_real": len(cases),
        "expected_trap": len(traps),
        "default_run": default_run,
        "runs": runs,
    }


def count_extra_versions():
    """Count reference extra cases whose verdict is another version of a lab paper."""
    rows = read_csv_rows(config.DATA_DIR / "reference_verdicts.csv")
    return sum(
        1 for row in rows if row.get("problem") == "extra" and row.get("my_verdict") == "other_version"
    )


def build_site_data(conn):
    """Collect all data needed by the static report page."""
    enrich.ensure_audit_log()
    if not (config.RESULTS_DIR / "names_to_check.csv").exists():
        grades.save_names_to_check(conn)
    raw_papers = grades.build_papers(conn)
    papers = [plain_paper(paper) for paper in raw_papers]
    counts = grades.paper_counts(raw_papers)
    grade_counts = grades.grade_counts(raw_papers)
    work_ids = selected_chart_works(conn, papers)
    missing = [
        {"paper_id": paper["paper_id"], "title": paper["title"], "year": paper["lab_year"],
         "reason": paper["missing_reason"]}
        for paper in papers
        if paper["source"] == "lab" and paper["status"] == "missing"
    ]
    open_papers = [
        {"paper_id": paper["paper_id"], "title": paper["title"], "year": paper["year"],
         "reason": paper["grade_reason"]}
        for paper in papers
        if paper["grade"] == "open"
    ]
    names = [
        {
            "paper": plain_text(row.get("paper") or ""),
            "publisher": plain_text(row.get("publisher_name") or ""),
            "openalex": plain_text(row.get("openalex_raw_name") or ""),
            "linked": plain_text(row.get("linked_author_name") or ""),
        }
        for row in read_csv_rows(config.RESULTS_DIR / "names_to_check.csv")
    ]
    audit = [
        {
            "date": plain_text(row.get("date") or ""),
            "what": plain_text(row.get("what") or ""),
            "why": plain_text(row.get("why") or ""),
            "who": plain_text(row.get("who") or ""),
        }
        for row in read_csv_rows(config.DATA_DIR / "audit_log.csv")
    ]
    return {
        "date": audit[0]["date"] if audit else "",
        "counts": counts,
        "extra_versions": count_extra_versions(),
        "grades": grade_counts,
        "papers": papers,
        "missing": missing,
        "open_papers": open_papers,
        "names_to_check": names,
        "charts": {
            "years": papers_per_year(papers),
            "institutions": top_institutions(conn, work_ids),
            "topics": top_topics(work_ids),
            "basis": "Basis: lab papers found with all rules plus extra papers from the database.",
        },
        "agent": agent_data(),
        "test_proof": parse_test_proof(config.RESULTS_DIR / "test_proof.md"),
        "audit": audit,
    }


def page_html(data):
    """Return the complete static HTML page string."""
    payload = json.dumps(data, ensure_ascii=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RRLab publication check</title>
<link rel="stylesheet" href="site.css">
</head>
<body>
<header class="page-header">
<h1>RRLab publication check</h1>
<p>How complete and correct the OpenAlex record is for papers by Karsten Berns, 2023-2025.</p>
<p class="meta">Data date: <span id="data-date"></span>. <a href="https://github.com/Samwise-Potato-Gamgee/rrlab-publication-check" id="code-link">Code on GitHub</a>.</p>
<p class="note">Personal student project with public data; not an official page of RRLab or RPTU.</p>
</header>
<div class="layout">
<nav class="toc" aria-label="Page sections">
<strong>On this page</strong>
<a href="#result">Short result</a>
<a href="#limits">What could not be established</a>
<a href="#overview">Overview</a>
<a href="#papers">Paper table</a>
<a href="#review">Review agent suggestions</a>
<a href="#quality">How good is the agent</a>
<a href="#tests">How the tests were tested</a>
<a href="#audit">Audit record</a>
<a href="#method">Method and limits</a>
</nav>
<main>
<section id="result">
<h2>Short result</h2>
<div id="count-buttons" class="count-grid"></div>
<p class="hint">Choose a number to filter the paper table.</p>
</section>
<section id="limits">
<h2>What could not be established</h2>
<div class="limits-grid">
<div><h3>Missing papers and reasons</h3><div id="missing-list"></div></div>
<div><h3>Papers graded open</h3><div id="open-list"></div></div>
</div>
<div class="passed-box">
<p><strong id="passed-count">0</strong> cases were passed on to a person. <button type="button" id="open-passed-review">Open passed-on review</button></p>
</div>
<div id="names-check">
<h3>Possible wrong links, to be checked by a person</h3>
<div id="names-table"></div>
</div>
</section>
<section id="overview">
<h2>Overview</h2>
<div class="chart-grid">
<div><h3>Papers per year</h3><div id="chart-years" class="chart"></div></div>
<div><h3>Partner institutions</h3><div id="chart-institutions" class="chart"></div></div>
<div><h3>Topics</h3><div id="chart-topics" class="chart"></div></div>
</div>
<p id="chart-basis" class="basis"></p>
</section>
<section id="papers">
<h2>Paper table</h2>
<div class="filters">
<label>Search <input id="paper-search" type="search" placeholder="Title, author, venue"></label>
<label>Year <select id="filter-year"><option value="">All</option><option value="2023">2023</option><option value="2024">2024</option><option value="2025">2025</option></select></label>
<label>Status <select id="filter-status"><option value="">All</option><option value="found">Found</option><option value="missing">Missing</option><option value="extra">Extra</option></select></label>
<label>Grade <select id="filter-grade"><option value="">All</option><option value="strong">Strong</option><option value="medium">Medium</option><option value="open">Open</option></select></label>
<button type="button" id="show-all-papers">Show all papers</button>
</div>
<p id="active-filter" class="hint">No filter</p>
<p id="papers-count" class="hint"></p>
<div class="table-wrap">
<table id="papers-table">
<thead><tr><th>Title</th><th>Year</th><th>Status</th><th>Grade</th><th>First author</th></tr></thead>
<tbody id="papers-body"></tbody>
</table>
</div>
</section>
<section id="review">
<h2>Review agent suggestions</h2>
<p id="review-default-note" class="hint"></p>
<div id="review-controls"></div>
<div id="review-area"></div>
</section>
<section id="quality">
<h2>How good is the agent</h2>
<div id="quality-area"></div>
</section>
<section id="tests">
<h2>How the tests were tested</h2>
<div id="tests-area"></div>
</section>
<section id="audit">
<h2>Audit record</h2>
<div id="audit-area"></div>
</section>
<section id="method">
<h2>Method and limits</h2>
<p>This is a small study of one professor and the papers on the lab list for 2023-2025. The matching rules were written on 2023-2024, and 2025 was run once afterwards. The simple import removes only the DOI link prefix and one final full stop, while all rules add cleaning, year tolerance, author records and version grouping. Confidence grades compare only the lab list and publisher data; arXiv entries serve as publisher data for arXiv papers. OpenAlex is not treated as an independent source because much of its data comes from Crossref. The second agent version collects all lookups in code before a model judges, and the two second-version runs happened after the first result was known, so they are not a blind test. The local model sends no data out, while DeepSeek received public paper data only. Small counts mean single cases can change the result.</p>
</section>
</main>
</div>
<script id="page-data" type="application/json">{payload}</script>
<script src="vendor/echarts.min.js"></script>
<script src="site.js"></script>
</body>
</html>
"""


def build_site(db_path=None):
    """Generate docs/index.html from the database and result files."""
    if not VENDOR_PATH.exists():
        raise RuntimeError("Missing docs/vendor/echarts.min.js")
    conn = database.connect(db_path) if db_path else database.connect()
    data = build_site_data(conn)
    conn.close()
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    path = DOCS_DIR / "index.html"
    path.write_text(page_html(data), encoding="utf-8")
    print(f"Wrote {path}")
    return path
