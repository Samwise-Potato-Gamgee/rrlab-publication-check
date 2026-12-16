"""Write summary tables, findings CSV and blind case list from stored results."""
import csv
import re
from pathlib import Path

from . import config, database, grades, match
from .clean import clean_doi, clean_name, clean_title, first_author_matches
from .config import RULE_NAMES

MISTAKE_PROBLEMS = (
    "missing_not_in_openalex",
    "missing_outside_default_search",
    "missing_name_not_linked",
    "missing_other_author",
    "missing_split_record",
    "missing_merged_with_other_version",
    "extra",
    "duplicate",
    "wrong_year",
    "wrong_university",
    "doubtful",
)
NOTE_PROBLEMS = ("old_ror_only", "not_a_paper")
CASE_PROBLEMS = (
    "missing_not_in_openalex",
    "missing_outside_default_search",
    "missing_name_not_linked",
    "missing_other_author",
    "missing_split_record",
    "missing_merged_with_other_version",
    "extra",
    "doubtful",
    "duplicate",
    "wrong_year",
)


def finding_year(finding, golden_by_id, works_by_id):
    """Return the golden or OpenAlex year associated with a finding."""
    if finding.get("golden_id") and finding["golden_id"] in golden_by_id:
        return golden_by_id[finding["golden_id"]]["year"]
    work = works_by_id.get(finding.get("work_id"))
    if work:
        return work.get("publication_year")
    return None


def detail_lab_year(finding):
    """Return the lab_year stored in a finding detail string, if present."""
    match_obj = re.search(r"lab_year=(\d+)", finding.get("detail") or "")
    return int(match_obj.group(1)) if match_obj else None


def count_findings(findings, golden_by_id, works_by_id, period_years):
    """Count findings per problem type for a set of years."""
    counts = {problem: 0 for problem in MISTAKE_PROBLEMS + NOTE_PROBLEMS}
    for finding in findings:
        if finding_year(finding, golden_by_id, works_by_id) not in period_years:
            continue
        problem = finding["problem"]
        counts[problem] = counts.get(problem, 0) + 1
    return counts


def load_analysis_inputs(conn):
    """Load database tables needed for matching and reporting."""
    golden_rows = database.load_golden_rows(conn)
    golden_by_id = {row["golden_id"]: row for row in golden_rows}
    works_by_id = database.load_works(conn)
    works_by_record = database.load_works_by_record(conn)
    kept_ids = database.load_kept_ids(conn)
    neighbours = database.load_neighbours(conn)
    lookups = database.load_lookups_by_golden(conn)
    return golden_rows, golden_by_id, works_by_id, works_by_record, kept_ids, neighbours, lookups


def run_rule_set(rules, inputs):
    """Run analysis for one rule dictionary using loaded inputs."""
    golden_rows, _, works_by_id, works_by_record, kept_ids, neighbours, lookups = inputs
    matches, findings = match.analyze(
        golden_rows,
        works_by_id,
        works_by_record,
        kept_ids,
        set(kept_ids),
        neighbours,
        lookups,
        rules,
    )
    return matches, findings


def full_findings_from_db(conn, rule_set):
    """Read stored findings for one rule set."""
    return [dict(row) for row in conn.execute(
        "SELECT * FROM findings WHERE rule_set = ? ORDER BY finding_id", (rule_set,)
    )]


def stored_matches(conn, rule_set):
    """Read stored matches for one rule set."""
    return [dict(row) for row in conn.execute(
        "SELECT * FROM matches WHERE rule_set = ? ORDER BY match_id", (rule_set,)
    )]


def build_period_metrics(golden_rows, golden_by_id, works_by_id, matches, findings, years):
    """Count one period's summary metrics for a rule set."""
    period_golden = [row for row in golden_rows if row["year"] in years]
    period_ids = {row["golden_id"] for row in period_golden}
    found_ids = {
        row["golden_id"]
        for row in matches
        if row.get("is_main") == 1 and row.get("golden_id") in period_ids
    }
    metrics = {
        "lab_papers": len(period_golden),
        "papers_found": len(found_ids),
        "papers_missing": len(period_golden) - len(found_ids),
        "extra": 0,
        "wrong_year_found": 0,
        "wrong_university_found": 0,
        "duplicates": 0,
        "doubtful_missing": 0,
        "neighbour_year": 0,
        "old_ror_only": 0,
        "not_a_paper": 0,
    }
    doubtful_ids = set()
    for finding in findings:
        problem = finding["problem"]
        year = finding_year(finding, golden_by_id, works_by_id)
        gid = finding.get("golden_id")
        golden = golden_by_id.get(gid) if gid else None
        if problem == "extra" and year in years:
            metrics["extra"] += 1
        elif problem == "wrong_year":
            if gid is None and year in years:
                metrics["neighbour_year"] += 1
            elif golden and golden["year"] in years and gid in found_ids:
                metrics["wrong_year_found"] += 1
        elif problem == "wrong_university":
            if golden and golden["year"] in years and gid in found_ids:
                metrics["wrong_university_found"] += 1
        elif problem == "duplicate" and year in years:
            metrics["duplicates"] += 1
        elif problem == "doubtful":
            if golden and golden["year"] in years and gid not in found_ids:
                doubtful_ids.add(gid)
        if problem == "old_ror_only" and year in years:
            metrics["old_ror_only"] += 1
        if problem == "not_a_paper" and year in years:
            metrics["not_a_paper"] += 1
    metrics["doubtful_missing"] = len(doubtful_ids)
    return metrics


def format_counts_table(conn, golden_rows, golden_by_id, works_by_id):
    """Build markdown tables of the new counts for simple and full by period."""
    lines = []
    rows = [
        ("lab_papers", "lab papers"),
        ("papers_found", "papers found"),
        ("papers_missing", "papers missing"),
        ("extra", "extra papers"),
        ("wrong_year_found", "of the found papers: wrong year"),
        ("wrong_university_found", "of the found papers: wrong university"),
        ("duplicates", "duplicates"),
        ("doubtful_missing", "missing papers with a doubtful candidate"),
        ("neighbour_year", "filed under a neighbouring year"),
        ("old_ror_only", "old ROR only (not a mistake)"),
        ("not_a_paper", "not a paper (not a mistake)"),
    ]
    for label, years in (("2023-2024", {2023, 2024}), ("2025", {2025})):
        simple = build_period_metrics(
            golden_rows,
            golden_by_id,
            works_by_id,
            stored_matches(conn, "simple"),
            full_findings_from_db(conn, "simple"),
            years,
        )
        full = build_period_metrics(
            golden_rows,
            golden_by_id,
            works_by_id,
            stored_matches(conn, "full"),
            full_findings_from_db(conn, "full"),
            years,
        )
        lines.append(f"### {label}")
        lines.append("")
        lines.append("| Metric | simple | full |")
        lines.append("|---|---:|---:|")
        for key, text in rows:
            lines.append(f"| {text} | {simple[key]} | {full[key]} |")
        lines.append("")
    lines.append("### Missing reasons in full")
    lines.append("")
    lines.append("| Reason | 2023-2024 | 2025 |")
    lines.append("|---|---:|---:|")
    reasons = (
        ("missing_not_in_openalex", "not in OpenAlex"),
        ("missing_outside_default_search", "outside default search"),
        ("missing_name_not_linked", "name not linked"),
        ("missing_other_author", "other author"),
        ("missing_split_record", "split record"),
        ("missing_merged_with_other_version", "merged with another version"),
    )
    full_findings = full_findings_from_db(conn, "full")
    for problem, text in reasons:
        cells = []
        for years in ({2023, 2024}, {2025}):
            count = 0
            for finding in full_findings:
                if finding["problem"] != problem:
                    continue
                golden = golden_by_id.get(finding.get("golden_id"))
                year = golden["year"] if golden else finding_year(finding, golden_by_id, works_by_id)
                if year in years:
                    count += 1
            cells.append(str(count))
        lines.append(f"| {text} | {cells[0]} | {cells[1]} |")
    lines.append("")
    return lines


def diff_metrics(full_metrics, off_metrics):
    """Describe changes in papers found, extra papers and wrong university."""
    parts = []
    for key, label in (
        ("papers_found", "papers found"),
        ("extra", "extra papers"),
        ("wrong_university_found", "wrong university"),
    ):
        before = full_metrics.get(key, 0)
        after = off_metrics.get(key, 0)
        if before != after:
            parts.append(f"{label}: {before} to {after}")
    return "; ".join(parts) if parts else "no change"


def format_rule_off_table(conn, inputs):
    """Build the markdown table of changes when each single rule is switched off."""
    golden_rows, golden_by_id, works_by_id, _, _, _, _ = inputs
    periods = (("2023-2024", {2023, 2024}), ("2025", {2025}))
    full_matches = stored_matches(conn, "full")
    full_findings = full_findings_from_db(conn, "full")
    full_by_period = {
        label: build_period_metrics(
            golden_rows, golden_by_id, works_by_id, full_matches, full_findings, years
        )
        for label, years in periods
    }
    lines = [
        "### Single rule switched off in full",
        "",
        "| Rule off | 2023-2024 change | 2025 change |",
        "|---|---|---|",
    ]
    for rule_name in RULE_NAMES:
        rules = dict(match.RULE_SETS["full"])
        rules[rule_name] = False
        off_matches, off_findings = run_rule_set(rules, inputs)
        cells = []
        for label, years in periods:
            off_metrics = build_period_metrics(
                golden_rows, golden_by_id, works_by_id, off_matches, off_findings, years
            )
            cells.append(diff_metrics(full_by_period[label], off_metrics))
        lines.append(f"| {rule_name} | {cells[0]} | {cells[1]} |")
    lines.append("")
    return lines


def crossref_years_text(row):
    """Format the Crossref year fields of one row."""
    parts = []
    if row.get("issued_year") is not None:
        parts.append(f"issued={row['issued_year']}")
    if row.get("print_year") is not None:
        parts.append(f"print={row['print_year']}")
    if row.get("online_year") is not None:
        parts.append(f"online={row['online_year']}")
    if parts:
        return "; ".join(parts)
    if not row.get("found"):
        return "not in Crossref"
    return ""


def crossref_first_author(row):
    """Return the first author name from a Crossref author string."""
    authors = (row.get("authors") or "").split(";")
    return authors[0].strip() if authors else ""


def crossref_years_for(crossref_rows, dois, golden=None):
    """Return a Crossref years description for a DOI set or golden row."""
    texts = []
    cleaned_dois = {clean_doi(doi) for doi in dois if clean_doi(doi)}
    for row in crossref_rows:
        if row.get("lookup_kind") != "doi":
            continue
        row_doi = clean_doi(row.get("doi") or row.get("lookup_value"))
        if row_doi in cleaned_dois:
            text = crossref_years_text(row)
            if text:
                texts.append(text)
    if not texts and golden is not None:
        gid = golden.get("golden_id")
        for row in crossref_rows:
            if row.get("lookup_kind") != "bib":
                continue
            if row.get("lookup_value") != f"golden_{gid}":
                continue
            if clean_title(row.get("title")) != clean_title(golden.get("title")):
                continue
            if not first_author_matches(
                golden.get("first_author"), crossref_first_author(row)
            ):
                continue
            text = crossref_years_text(row)
            if text:
                texts.append(text)
                break
    unique = []
    for text in texts:
        if text not in unique:
            unique.append(text)
    return " | ".join(unique)


def other_authors_text(work, kept_ids):
    """Return work author names other than Karsten Berns and his records."""
    if not work:
        return ""
    names = []
    for entry in sorted(work.get("authorships", []), key=lambda item: item["position"]):
        name = entry.get("author_name") or ""
        if not name:
            continue
        if entry.get("author_id") in kept_ids:
            continue
        if clean_name(name) in ("karsten berns", "k berns"):
            continue
        if name not in names:
            names.append(name)
    return "; ".join(names)


def build_case_rows(conn):
    """Build 2023-2025 blind case rows from full findings."""
    golden_rows = database.load_golden_rows(conn)
    golden_by_id = {row["golden_id"]: row for row in golden_rows}
    works_by_id = database.load_works(conn)
    kept_ids = set(database.load_kept_ids(conn))
    crossref_rows = database.load_crossref_rows(conn)
    findings = full_findings_from_db(conn, "full")
    cases = []
    for finding in findings:
        problem = finding["problem"]
        if problem not in CASE_PROBLEMS:
            continue
        year = finding_year(finding, golden_by_id, works_by_id)
        if year not in config.TARGET_YEARS:
            continue
        golden = golden_by_id.get(finding.get("golden_id"))
        work = works_by_id.get(finding.get("work_id"))
        related = works_by_id.get(finding.get("related_work_id"))
        if problem == "duplicate":
            work_ids = [wid for wid in (finding.get("work_id"), finding.get("related_work_id")) if wid]
            works_pair = [works_by_id[wid] for wid in work_ids if wid in works_by_id]
            title = works_pair[0]["title"] if works_pair else ""
            first_author = works_pair[0]["authorships"][0]["author_name"] if works_pair and works_pair[0]["authorships"] else ""
            lab_year = ""
            openalex_years = []
            for item in works_pair:
                yr = str(item.get("publication_year") or "")
                if yr not in openalex_years:
                    openalex_years.append(yr)
            openalex_year = "; ".join(openalex_years)
            venues = []
            dois = []
            urls = []
            authors = []
            for item in works_pair:
                if item.get("venue") and item["venue"] not in venues:
                    venues.append(item["venue"])
                if clean_doi(item.get("doi")) and clean_doi(item.get("doi")) not in dois:
                    dois.append(clean_doi(item.get("doi")))
                if item["work_id"] not in urls:
                    urls.append(item["work_id"])
                text = other_authors_text(item, kept_ids)
                if text and text not in authors:
                    authors.append(text)
            venue = " | ".join(venues)
            doi = "; ".join(dois)
            url = "; ".join(urls)
            other = " | ".join(authors)
            crossref = crossref_years_for(crossref_rows, dois)
        elif problem == "extra":
            title = work["title"] if work else ""
            first_author = ""
            if work and work.get("authorships"):
                first_author = sorted(work["authorships"], key=lambda item: item["position"])[0]["author_name"]
            lab_year = ""
            openalex_year = work.get("publication_year") if work else ""
            venue = work.get("venue") if work else ""
            doi = clean_doi(work.get("doi")) if work else ""
            url = work["work_id"] if work else ""
            other = other_authors_text(work, kept_ids)
            crossref = crossref_years_for(crossref_rows, [doi])
        else:
            title = golden["title"] if golden else (work["title"] if work else "")
            first_author = golden["first_author"] if golden else ""
            if not first_author and work and work.get("authorships"):
                ordered = sorted(work["authorships"], key=lambda item: item["position"])
                first_author = ordered[0]["author_name"]
            lab_year = golden["year"] if golden else detail_lab_year(finding)
            if lab_year is None:
                lab_year = ""
            openalex_year = work.get("publication_year") if work else ""
            if problem == "missing_not_in_openalex":
                openalex_year = ""
            venue = (work.get("venue") if work else "") or (golden.get("venue") if golden else "")
            doi = clean_doi(work.get("doi")) if work else ""
            if not doi and golden:
                doi = clean_doi(golden.get("doi"))
            url = work["work_id"] if work else ""
            other = other_authors_text(work, kept_ids)
            crossref_dois = [doi]
            crossref = crossref_years_for(crossref_rows, crossref_dois, golden)
        cases.append(
            {
                "problem": problem,
                "title": title,
                "first_author": first_author,
                "lab_year": lab_year,
                "openalex_year": openalex_year,
                "crossref_years": crossref,
                "venue": venue,
                "doi": doi,
                "openalex_url": url,
                "other_authors": other,
                "my_verdict": "",
                "my_comment": "",
                "_sort_year": year,
                "_golden_id": finding.get("golden_id") or 0,
                "_work_id": finding.get("work_id") or "",
            }
        )
    order = {problem: index for index, problem in enumerate(CASE_PROBLEMS)}
    cases.sort(
        key=lambda row: (
            row["_sort_year"],
            order.get(row["problem"], 99),
            row["_golden_id"],
            row["_work_id"],
        )
    )
    for index, row in enumerate(cases, start=1):
        row["case_id"] = index
    return cases


def write_cases(conn, path):
    """Write the blind cases CSV unless existing verdicts would be overwritten."""
    path = Path(path)
    if path.exists():
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if (row.get("my_verdict") or "").strip():
                    print(
                        f"{path} already has filled my_verdict values; not overwriting."
                    )
                    raise SystemExit(1)
    cases = build_case_rows(conn)
    columns = [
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
    ]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for case in cases:
            writer.writerow(case)
    return len(cases)


def write_findings(conn, path):
    """Write every finding of the full rule set to CSV."""
    golden_by_id = {row["golden_id"]: row for row in database.load_golden_rows(conn)}
    works_by_id = database.load_works(conn)
    crossref_rows = database.load_crossref_rows(conn)
    columns = [
        "rule_set",
        "problem",
        "golden_id",
        "title",
        "first_author",
        "lab_year",
        "work_id",
        "openalex_title",
        "openalex_year",
        "doi",
        "crossref_years",
        "related_work_id",
        "detail",
    ]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for finding in full_findings_from_db(conn, "full"):
            golden = golden_by_id.get(finding.get("golden_id"))
            work = works_by_id.get(finding.get("work_id"))
            lab_year = golden["year"] if golden else detail_lab_year(finding)
            if lab_year is None:
                lab_year = ""
            first_author = golden["first_author"] if golden else ""
            if not first_author and work and work.get("authorships"):
                ordered = sorted(work["authorships"], key=lambda item: item["position"])
                first_author = ordered[0]["author_name"]
            dois = []
            if work and clean_doi(work.get("doi")):
                dois.append(clean_doi(work.get("doi")))
            if golden and clean_doi(golden.get("doi")):
                dois.append(clean_doi(golden.get("doi")))
            crossref = crossref_years_for(crossref_rows, dois, golden)
            writer.writerow(
                {
                    "rule_set": finding["rule_set"],
                    "problem": finding["problem"],
                    "golden_id": finding.get("golden_id") or "",
                    "title": golden["title"] if golden else (work["title"] if work else ""),
                    "first_author": first_author,
                    "lab_year": lab_year,
                    "work_id": finding.get("work_id") or "",
                    "openalex_title": work["title"] if work else "",
                    "openalex_year": work.get("publication_year") if work else "",
                    "doi": work["doi"] if work else "",
                    "crossref_years": crossref,
                    "related_work_id": finding.get("related_work_id") or "",
                    "detail": finding.get("detail") or "",
                }
            )


def build_concrete_examples(conn, inputs):
    """Build neutral concrete examples from the current full results."""
    golden_rows, golden_by_id, works_by_id, _, kept_ids, _, _ = inputs
    examples = []
    full_matches = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM matches WHERE rule_set = 'full' ORDER BY golden_id, match_id"
        )
    ]
    for row in full_matches:
        if row["rule"] != "doi":
            continue
        golden = golden_by_id.get(row["golden_id"])
        work = works_by_id.get(row["work_id"])
        if golden and work and golden.get("doi") and work.get("doi"):
            examples.append(
                f"The golden row '{golden['title']}' ({golden['year']}) has DOI "
                f"`{golden['doi']}` while OpenAlex stores `{work.get('doi')}`; "
                f"clean_doi matches them by the same DOI."
            )
            break
    for row in full_matches:
        if row["rule"] != "title":
            continue
        golden = golden_by_id.get(row["golden_id"])
        work = works_by_id.get(row["work_id"])
        if golden and work and golden["title"] != work["title"]:
            examples.append(
                f"The golden row '{golden['title']}' matches OpenAlex title "
                f"'{work['title']}'; both have the same cleaned title."
            )
            break
    for row in full_matches:
        if row["rule"] != "version":
            continue
        golden = golden_by_id.get(row["golden_id"])
        work = works_by_id.get(row["work_id"])
        if golden and work:
            examples.append(
                f"OpenAlex work '{work['title']}' (DOI `{clean_doi(work.get('doi'))}`) "
                f"is linked as a second version of the golden row '{golden['title']}'."
            )
            break
    findings = full_findings_from_db(conn, "full")
    crossref_rows = database.load_crossref_rows(conn)
    for finding in findings:
        if finding["problem"] != "wrong_year":
            continue
        golden = golden_by_id.get(finding["golden_id"])
        work = works_by_id.get(finding["work_id"])
        if not golden or not work:
            continue
        if golden["year"] not in config.TARGET_YEARS:
            continue
        years_text = crossref_years_for(
            crossref_rows, [golden.get("doi"), work.get("doi")], golden
        )
        examples.append(
            f"The golden row '{golden['title']}' is listed under {golden['year']}, "
            f"while the matched OpenAlex work has year {work.get('publication_year')} "
            f"(Crossref years: {years_text or 'none'})."
        )
        break
    for finding in findings:
        if finding["problem"] not in (
            "missing_outside_default_search",
            "missing_name_not_linked",
            "missing_other_author",
            "extra",
        ):
            continue
        year = finding_year(finding, golden_by_id, works_by_id)
        if year not in config.TARGET_YEARS:
            continue
        if finding["problem"].startswith("missing_") and finding.get("golden_id"):
            golden = golden_by_id[finding["golden_id"]]
            examples.append(
                f"The golden row '{golden['title']}' ({golden['year']}) is found in "
                f"OpenAlex via a second lookup, not under his kept author records."
            )
        else:
            work = works_by_id.get(finding.get("work_id"))
            if work:
                examples.append(
                    f"OpenAlex work '{work['title']}' ({work.get('publication_year')}) "
                    f"is not matched to the golden list or the neighbour list."
                )
        break
    rules = dict(match.RULE_SETS["full"])
    rules["all_author_records"] = False
    _, split_findings = run_rule_set(rules, inputs)
    for finding in split_findings:
        if finding["problem"] != "missing_split_record":
            continue
        if finding.get("year") not in config.TARGET_YEARS:
            continue
        golden = golden_by_id.get(finding["golden_id"])
        if golden:
            examples.append(
                f"With all_author_records off, the golden row '{golden['title']}' "
                f"({golden['year']}) is reported as missing_split_record because it "
                f"only appears under a smaller author record."
            )
            break
    return examples[:5]


def write_summary(conn, inputs, path):
    """Write results/summary.md with tables, changes and concrete examples."""
    golden_rows, golden_by_id, works_by_id, _, _, _, _ = inputs
    lines = ["# RRLab OpenAlex check summary", ""]
    lines.extend(
        format_counts_table(conn, golden_rows, golden_by_id, works_by_id)
    )
    lines.extend(format_rule_off_table(conn, inputs))
    lines.append("### Changes after the first 2025 run")
    lines.append("")
    lines.append(
        "- The simple rule set now removes only a leading https://doi.org/ DOI "
        "prefix, lower-cases titles, trims outer spaces and one final full stop, "
        "uses only the largest author record, requires the same year, accepts only "
        "the new ROR ID and does not group versions; first-author checking is unchanged."
    )
    lines.append(
        "- Counting now reports lab papers, papers found, papers missing, extra papers, "
        "wrong year and wrong university among found papers, duplicates, and separate "
        "lines for doubtful candidates and papers filed under a neighbouring year. "
        "total_mistakes is removed, and works found only by the second lookup stay "
        "missing and are not counted under found-paper wrong year."
    )
    lines.append(
        "- group_versions now explicitly links other DOI versions of "
        "lab_list_neighbours.csv works as versions rather than extras."
    )
    lines.append(
        "- Missing other-author cases are split into outside default search, "
        "name not linked and other author."
    )
    lines.append(
        "- Crossref years from a title search are shown only when the cleaned "
        "title is the same and the first author matches."
    )
    lines.append("")
    lines.append("### Concrete findings")
    lines.append("")
    examples = build_concrete_examples(conn, inputs)
    for example in examples:
        lines.append(f"- {example}")
    lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def save_results(conn):
    """Generate all result files from the stored comparison."""
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    inputs = load_analysis_inputs(conn)
    write_summary(conn, inputs, config.RESULTS_DIR / "summary.md")
    write_findings(conn, config.RESULTS_DIR / "findings.csv")
    cases_path = config.RESULTS_DIR / "cases_to_judge.csv"
    if cases_path.exists():
        print("Kept existing results/cases_to_judge.csv")
    else:
        count = write_cases(conn, cases_path)
        print(f"Wrote {count} cases_to_judge rows")
    names = grades.save_names_to_check(conn)
    print(f"Wrote {len(names)} names_to_check rows")
    print("Wrote results/summary.md and results/findings.csv")
