"""Matching of golden rows to OpenAlex works and sorting into problem types."""
import re
from difflib import SequenceMatcher

from .clean import (
    clean_doi,
    clean_name,
    clean_ror,
    clean_title,
    clean_venue,
    first_author_matches,
    first_author_name,
    is_karsten_berns,
    simple_doi,
    simple_title,
)
from .config import NEW_ROR, OLD_ROR, RULE_NAMES

RULE_SETS = {
    "simple": {name: False for name in RULE_NAMES},
    "full": {name: True for name in RULE_NAMES},
}


def doi_key(value, rules):
    """Return the DOI key according to the active clean_doi rule."""
    if rules.get("clean_doi"):
        return clean_doi(value)
    return simple_doi(value)


def title_key(value, rules):
    """Return the title key according to the active clean_title rule."""
    if rules.get("clean_title"):
        return clean_title(value)
    return simple_title(value)


def year_allowed(golden_year, work_year, rules):
    """Check whether a golden year and an OpenAlex year are close enough."""
    if work_year is None:
        return False
    diff = abs(int(golden_year) - int(work_year))
    if rules.get("year_tolerance"):
        return diff <= 1
    return diff == 0


def accepted_rors(rules):
    """Return the set of accepted ROR IDs under the same_university rule."""
    if rules.get("same_university"):
        return {clean_ror(OLD_ROR), clean_ror(NEW_ROR)}
    return {clean_ror(NEW_ROR)}


def is_preprint_work(work):
    """Check whether a work looks like a preprint."""
    work_type = (work.get("type") or "").lower()
    venue = (work.get("venue") or "").lower()
    return work_type in ("preprint", "posted-content") or "arxiv" in venue


def candidate_sort_key(golden, work):
    """Sort matching candidates by version fit, year distance and work ID."""
    golden_is_preprint = (golden.get("type") or "").lower() == "preprint"
    work_is_preprint = is_preprint_work(work)
    mismatch = 0 if golden_is_preprint == work_is_preprint else 1
    year_diff = abs(int(golden["year"]) - int(work.get("publication_year") or 0))
    return (mismatch, year_diff, work.get("work_id") or "")


def choose_candidate(golden, candidates):
    """Pick the best candidate work for a golden row."""
    if not candidates:
        return None
    return min(candidates, key=lambda work: candidate_sort_key(golden, work))


def active_work_ids(rules, kept_ids, works_by_record):
    """Select the works visible under the all_author_records rule."""
    if not kept_ids:
        return set()
    if rules.get("all_author_records"):
        result = set()
        for author_id in kept_ids:
            result.update(works_by_record.get(author_id, set()))
        return result
    largest = max(kept_ids, key=lambda item: (len(works_by_record.get(item, set())), item))
    return set(works_by_record.get(largest, set()))


def match_doi_phase(golden_rows, works, rules, assigned_work, golden_main, matches):
    """Assign works to golden rows with the same DOI."""
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        gkey = doi_key(golden.get("doi"), rules)
        if not gkey:
            continue
        candidates = []
        for work in works:
            wid = work["work_id"]
            if wid in assigned_work:
                continue
            if doi_key(work.get("doi"), rules) == gkey:
                candidates.append(work)
        chosen = choose_candidate(golden, candidates)
        if chosen:
            wid = chosen["work_id"]
            assigned_work.add(wid)
            golden_main[golden["golden_id"]] = chosen
            matches.append(
                {
                    "golden_id": golden["golden_id"],
                    "work_id": wid,
                    "rule": "doi",
                    "is_main": 1,
                }
            )


def match_title_phase(golden_rows, works, rules, assigned_work, golden_main, matches):
    """Assign works to golden rows with matching title, first author and year."""
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        if golden["golden_id"] in golden_main:
            continue
        gtitle = title_key(golden.get("title"), rules)
        if not gtitle:
            continue
        candidates = []
        for work in works:
            wid = work["work_id"]
            if wid in assigned_work:
                continue
            if title_key(work.get("title"), rules) != gtitle:
                continue
            if not first_author_matches(golden.get("first_author"), first_author_name(work)):
                continue
            if not year_allowed(golden["year"], work.get("publication_year"), rules):
                continue
            candidates.append(work)
        chosen = choose_candidate(golden, candidates)
        if chosen:
            wid = chosen["work_id"]
            assigned_work.add(wid)
            golden_main[golden["golden_id"]] = chosen
            matches.append(
                {
                    "golden_id": golden["golden_id"],
                    "work_id": wid,
                    "rule": "title",
                    "is_main": 1,
                }
            )


def link_versions(golden_rows, works, rules, assigned_work, golden_main, matches):
    """Link other DOI versions of matched works to the same golden row."""
    if not rules.get("group_versions"):
        return set()
    version_ids = set()
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        main = golden_main.get(golden["golden_id"])
        if not main:
            continue
        gtitle = clean_title(golden.get("title"))
        main_doi = clean_doi(main.get("doi"))
        if not gtitle or not main_doi:
            continue
        for work in sorted(works, key=lambda item: item["work_id"]):
            wid = work["work_id"]
            if wid in assigned_work or wid in version_ids:
                continue
            if clean_title(work.get("title")) != gtitle:
                continue
            if not first_author_matches(golden.get("first_author"), first_author_name(work)):
                continue
            work_doi = clean_doi(work.get("doi"))
            if not work_doi or work_doi == main_doi:
                continue
            version_ids.add(wid)
            matches.append(
                {
                    "golden_id": golden["golden_id"],
                    "work_id": wid,
                    "rule": "version",
                    "is_main": 0,
                }
            )
    return version_ids


def link_neighbour_versions(works, neighbours, rules, assigned_work, version_ids):
    """Mark other DOI versions of neighbour-list works as linked versions."""
    if not rules.get("group_versions"):
        return set()
    linked = set()
    for row in neighbours:
        ntitle = clean_title(row.get("title"))
        if not ntitle:
            continue
        group = []
        for work in sorted(works, key=lambda item: item["work_id"]):
            wid = work["work_id"]
            if wid in assigned_work or wid in version_ids or wid in linked:
                continue
            if clean_title(work.get("title")) != ntitle:
                continue
            if not first_author_matches(row.get("first_author"), first_author_name(work)):
                continue
            if clean_doi(work.get("doi")):
                group.append(work)
        if len(group) < 2:
            continue
        ordered = sorted(
            group,
            key=lambda item: (item.get("publication_year") != row.get("year"), item["work_id"]),
        )
        main_doi = clean_doi(ordered[0].get("doi"))
        for work in ordered[1:]:
            work_doi = clean_doi(work.get("doi"))
            if work_doi and work_doi != main_doi:
                linked.add(work["work_id"])
    return linked


def find_doubtful(golden_rows, works, rules, golden_main, blocked_work, findings):
    """Report unmatched golden rows that have similar or same-title candidate works."""
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        if golden["golden_id"] in golden_main:
            continue
        gtitle = title_key(golden.get("title"), rules)
        if not gtitle:
            continue
        candidates = []
        for work in works:
            wid = work["work_id"]
            if wid in blocked_work:
                continue
            wtitle = title_key(work.get("title"), rules)
            if not wtitle:
                continue
            same_title = wtitle == gtitle
            similarity = SequenceMatcher(None, gtitle, wtitle).ratio()
            same_author = first_author_matches(
                golden.get("first_author"), first_author_name(work)
            )
            ok_year = year_allowed(golden["year"], work.get("publication_year"), rules)
            if (same_title and (not same_author or not ok_year)) or similarity >= 0.85:
                candidates.append((similarity, work))
        if candidates:
            best_sim, best_work = max(
                candidates,
                key=lambda item: (
                    item[0],
                    -abs(int(golden["year"]) - int(item[1].get("publication_year") or 0)),
                    item[1]["work_id"],
                ),
            )
            findings.append(
                {
                    "problem": "doubtful",
                    "golden_id": golden["golden_id"],
                    "work_id": best_work["work_id"],
                    "related_work_id": None,
                    "detail": f"similarity={best_sim:.2f}",
                    "year": golden["year"],
                }
            )


def work_has_accepted_ror(work, all_kept_ids, rors):
    """Check whether his own author entry on a work carries an accepted ROR."""
    own_rors = set()
    for entry in work.get("authorships", []):
        if entry.get("author_id") in all_kept_ids:
            if entry.get("ror_id"):
                own_rors.add(clean_ror(entry["ror_id"]))
    return bool(own_rors & rors), own_rors


def has_own_kept_entry(work, all_kept_ids):
    """Check whether a work has an authorship entry with one of his kept IDs."""
    return any(
        entry.get("author_id") in all_kept_ids
        for entry in work.get("authorships", [])
    )


def name_is_target(name, affiliation="", other_names=()):
    """Check whether an author name is Karsten Berns under the shared name rule."""
    return is_karsten_berns(name, affiliation=affiliation, other_names=other_names)


def saved_arxiv_entries():
    """Return saved arXiv metadata entries from disk without network access."""
    try:
        from .enrich import load_arxiv_entries
        return load_arxiv_entries()
    except Exception:
        return {}


def golden_arxiv_ids(golden, entries):
    """Return arXiv IDs matching a golden row by DOI or cleaned title and first author."""
    found = set()
    doi = clean_doi(golden.get("doi") or "")
    match_obj = re.match(r"^10\.48550/arxiv\.(.+)$", doi)
    if match_obj:
        found.add(re.sub(r"v\d+$", "", match_obj.group(1)))
    goal_title = clean_title(golden.get("title"))
    if goal_title:
        for key, entry in (entries or {}).items():
            if clean_title(entry.get("title")) != goal_title:
                continue
            first = str(entry.get("authors") or "").split(";")[0].strip()
            if first_author_matches(golden.get("first_author"), first):
                value = entry.get("arxiv_id") or key
                found.add(re.sub(r"v\d+$", "", str(value)))
    return found


def merged_with_other_version(golden, works, entries):
    """Check whether another work by the same first author lists the golden arXiv ID."""
    arxiv_ids = golden_arxiv_ids(golden, entries)
    if not arxiv_ids:
        return False
    for work in works:
        if not first_author_matches(golden.get("first_author"), first_author_name(work)):
            continue
        work_ids = {item for item in str(work.get("arxiv_ids") or "").split(",") if item}
        if work_ids & arxiv_ids:
            return True
    return False


def split_record_match(golden, inactive_works, rules):
    """Find an inactive smaller-record work matching a golden row."""
    gdoi = doi_key(golden.get("doi"), rules)
    gtitle = title_key(golden.get("title"), rules)
    for work in sorted(inactive_works, key=lambda item: item["work_id"]):
        if gdoi and doi_key(work.get("doi"), rules) == gdoi:
            return work
        if (
            gtitle
            and title_key(work.get("title"), rules) == gtitle
            and first_author_matches(golden.get("first_author"), first_author_name(work))
            and year_allowed(golden["year"], work.get("publication_year"), rules)
        ):
            return work
    return None


def add_missing_and_match_problems(
    golden_rows,
    works_by_id,
    all_works,
    active_works,
    active_ids,
    all_record_ids,
    golden_main,
    lookups_by_golden,
    all_kept_ids,
    rules,
    findings,
    arxiv_entries=None,
):
    """Add wrong-year, wrong-university and missing findings for golden rows."""
    rors = accepted_rors(rules)
    inactive_works = [work for work in all_works if work["work_id"] in all_record_ids - active_ids]
    for golden in sorted(golden_rows, key=lambda row: row["golden_id"]):
        gid = golden["golden_id"]
        main = golden_main.get(gid)
        if main:
            if main.get("publication_year") != golden["year"]:
                findings.append(
                    {
                        "problem": "wrong_year",
                        "golden_id": gid,
                        "work_id": main["work_id"],
                        "related_work_id": None,
                        "detail": f"golden_year={golden['year']}; openalex_year={main.get('publication_year')}",
                        "year": golden["year"],
                    }
                )
            ok, own_rors = work_has_accepted_ror(main, all_kept_ids, rors)
            if not ok:
                findings.append(
                    {
                        "problem": "wrong_university",
                        "golden_id": gid,
                        "work_id": main["work_id"],
                        "related_work_id": None,
                        "detail": "rors=" + ",".join(sorted(own_rors)),
                        "year": golden["year"],
                    }
                )
            continue
        lookup = None
        for item in sorted(
            lookups_by_golden.get(gid, []),
            key=lambda entry: (entry.get("corpus") != "default", entry.get("lookup_id", 0)),
        ):
            if item.get("found") and item.get("work_id"):
                lookup = item
                break
        lookup_work_id = lookup["work_id"] if lookup else None
        lookup_corpus = lookup.get("corpus") if lookup else None
        if not rules.get("all_author_records"):
            split_work = split_record_match(golden, inactive_works, rules)
            if split_work is None and lookup_work_id in (all_record_ids - active_ids):
                split_work = works_by_id.get(lookup_work_id)
            if split_work is not None:
                findings.append(
                    {
                        "problem": "missing_split_record",
                        "golden_id": gid,
                        "work_id": split_work["work_id"],
                        "related_work_id": None,
                        "detail": "only in a smaller author record",
                        "year": golden["year"],
                    }
                )
                continue
        if lookup_work_id and lookup_work_id in all_record_ids:
            continue
        if lookup_work_id:
            lookup_work = works_by_id.get(lookup_work_id)
            linked = bool(lookup_work and has_own_kept_entry(lookup_work, all_kept_ids))
            work_author_names = [
                entry.get("author_name") or ""
                for entry in (lookup_work or {}).get("authorships", [])
            ]
            name_present = bool(
                lookup_work
                and any(
                    name_is_target(
                        entry.get("author_name"),
                        affiliation=" ".join(
                            [entry.get("institution_name") or "", entry.get("ror_id") or ""]
                        ),
                        other_names=work_author_names,
                    )
                    for entry in lookup_work.get("authorships", [])
                )
            )
            if lookup_corpus == "all" and linked:
                missing_problem = "missing_outside_default_search"
            elif name_present and not linked:
                missing_problem = "missing_name_not_linked"
            else:
                missing_problem = "missing_other_author"
            findings.append(
                {
                    "problem": missing_problem,
                    "golden_id": gid,
                    "work_id": lookup_work_id,
                    "related_work_id": None,
                    "detail": f"corpus={lookup_corpus}",
                    "year": golden["year"],
                }
            )
            if lookup_work and lookup_work.get("publication_year") != golden["year"]:
                findings.append(
                    {
                        "problem": "wrong_year",
                        "golden_id": gid,
                        "work_id": lookup_work_id,
                        "related_work_id": None,
                        "detail": (
                            f"golden_year={golden['year']}; "
                            f"openalex_year={lookup_work.get('publication_year')}"
                        ),
                        "year": golden["year"],
                    }
                )
            if lookup_work and has_own_kept_entry(lookup_work, all_kept_ids):
                ok, own_rors = work_has_accepted_ror(lookup_work, all_kept_ids, rors)
                if not ok:
                    findings.append(
                        {
                            "problem": "wrong_university",
                            "golden_id": gid,
                            "work_id": lookup_work_id,
                            "related_work_id": None,
                            "detail": "rors=" + ",".join(sorted(own_rors)),
                            "year": golden["year"],
                        }
                    )
        else:
            if merged_with_other_version(golden, all_works, arxiv_entries or {}):
                problem = "missing_merged_with_other_version"
                detail = "arXiv entry is among locations of another work by the same first author"
            else:
                problem = "missing_not_in_openalex"
                detail = ""
            findings.append(
                {
                    "problem": problem,
                    "golden_id": gid,
                    "work_id": None,
                    "related_work_id": None,
                    "detail": detail,
                    "year": golden["year"],
                }
            )


def neighbour_match(work, neighbours):
    """Return the lab neighbour row that matches a work, if any."""
    wtitle = clean_title(work.get("title"))
    wauthor = first_author_name(work)
    for row in neighbours:
        if clean_title(row.get("title")) == wtitle and first_author_matches(
            row.get("first_author"), wauthor
        ):
            return row
    return None


def add_extra_and_duplicate_problems(
    works_by_id,
    active_works,
    golden_main,
    version_ids,
    neighbours,
    all_kept_ids,
    rules,
    findings,
):
    """Add extra, duplicate, old-ROR and non-paper findings for active works."""
    main_ids = {work["work_id"] for work in golden_main.values()}
    matched_ids = main_ids | version_ids
    active_by_year = [
        work
        for work in active_works
        if work.get("publication_year") in (2023, 2024, 2025)
    ]
    for work in sorted(active_by_year, key=lambda item: item["work_id"]):
        wid = work["work_id"]
        wtype = (work.get("type") or "").lower()
        if wtype in ("dataset", "book"):
            findings.append(
                {
                    "problem": "not_a_paper",
                    "golden_id": None,
                    "work_id": wid,
                    "related_work_id": None,
                    "detail": f"type={wtype}",
                    "year": work.get("publication_year"),
                }
            )
        else:
            neighbour = neighbour_match(work, neighbours)
            if wid not in matched_ids and not neighbour:
                findings.append(
                    {
                        "problem": "extra",
                        "golden_id": None,
                        "work_id": wid,
                        "related_work_id": None,
                        "detail": "",
                        "year": work.get("publication_year"),
                    }
                )
            if (
                wid not in matched_ids
                and neighbour
                and work.get("publication_year") != neighbour.get("year")
            ):
                findings.append(
                    {
                        "problem": "wrong_year",
                        "golden_id": None,
                        "work_id": wid,
                        "related_work_id": None,
                        "detail": (
                            f"lab_year={neighbour.get('year')}; "
                            f"openalex_year={work.get('publication_year')}; "
                            "source=lab_neighbour"
                        ),
                        "year": work.get("publication_year"),
                    }
                )
        own_rors = set()
        for entry in work.get("authorships", []):
            if entry.get("author_id") in all_kept_ids:
                if entry.get("ror_id"):
                    own_rors.add(clean_ror(entry["ror_id"]))
        if clean_ror(OLD_ROR) in own_rors and clean_ror(NEW_ROR) not in own_rors:
            findings.append(
                {
                    "problem": "old_ror_only",
                    "golden_id": None,
                    "work_id": wid,
                    "related_work_id": None,
                    "detail": "old ROR only",
                    "year": work.get("publication_year"),
                }
            )

    papers = [
        work
        for work in active_by_year
        if (work.get("type") or "").lower() not in ("dataset", "book")
    ]
    seen_pairs = set()
    by_doi = {}
    for work in papers:
        doi = clean_doi(work.get("doi"))
        if doi:
            by_doi.setdefault(doi, []).append(work)
    for doi, group in by_doi.items():
        ordered = sorted(group, key=lambda item: item["work_id"])
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                pair = (ordered[i]["work_id"], ordered[j]["work_id"])
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    findings.append(
                        {
                            "problem": "duplicate",
                            "golden_id": None,
                            "work_id": pair[0],
                            "related_work_id": pair[1],
                            "detail": f"same DOI {doi}",
                            "year": ordered[i].get("publication_year"),
                        }
                    )
    by_fields = {}
    for work in papers:
        key = (
            clean_title(work.get("title")),
            clean_name(first_author_name(work)),
            work.get("publication_year"),
            clean_venue(work.get("venue")),
        )
        if not key[0]:
            continue
        by_fields.setdefault(key, []).append(work)
    for key, group in by_fields.items():
        if len(group) < 2:
            continue
        if not any(not clean_doi(work.get("doi")) for work in group):
            continue
        ordered = sorted(group, key=lambda item: item["work_id"])
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                pair = (ordered[i]["work_id"], ordered[j]["work_id"])
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                findings.append(
                    {
                        "problem": "duplicate",
                        "golden_id": None,
                        "work_id": pair[0],
                        "related_work_id": pair[1],
                        "detail": "same title, first author, year and venue",
                        "year": ordered[i].get("publication_year"),
                    }
                )


def unique_findings(findings):
    """Remove repeated findings for the same problem and paper pair."""
    seen = set()
    result = []
    for item in findings:
        key = (
            item.get("problem"),
            item.get("golden_id"),
            item.get("work_id"),
            item.get("related_work_id"),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def analyze(
    golden_rows,
    works_by_id,
    works_by_record,
    kept_ids,
    all_kept_ids,
    neighbours,
    lookups_by_golden,
    rules,
    year_filter=None,
):
    """Run matching and problem detection for one rule set."""
    active_ids = active_work_ids(rules, kept_ids, works_by_record)
    active_works = [
        works_by_id[wid] for wid in sorted(active_ids) if wid in works_by_id
    ]
    all_record_ids = set()
    for author_id in kept_ids:
        all_record_ids.update(works_by_record.get(author_id, set()))
    all_record_works = [
        works_by_id[wid] for wid in sorted(all_record_ids) if wid in works_by_id
    ]
    all_works = [works_by_id[wid] for wid in sorted(works_by_id)]
    assigned_work = set()
    golden_main = {}
    matches = []
    match_doi_phase(golden_rows, active_works, rules, assigned_work, golden_main, matches)
    match_title_phase(golden_rows, active_works, rules, assigned_work, golden_main, matches)
    version_ids = link_versions(
        golden_rows, active_works, rules, assigned_work, golden_main, matches
    )
    version_ids |= link_neighbour_versions(
        active_works, neighbours, rules, assigned_work, version_ids
    )
    findings = []
    blocked_work = set(assigned_work) | version_ids
    find_doubtful(golden_rows, active_works, rules, golden_main, blocked_work, findings)
    add_missing_and_match_problems(
        golden_rows,
        works_by_id,
        all_works,
        active_works,
        active_ids,
        all_record_ids,
        golden_main,
        lookups_by_golden,
        all_kept_ids,
        rules,
        findings,
        saved_arxiv_entries(),
    )
    add_extra_and_duplicate_problems(
        works_by_id,
        active_works,
        golden_main,
        version_ids,
        neighbours,
        all_kept_ids,
        rules,
        findings,
    )
    findings = unique_findings(findings)
    if year_filter:
        allowed = set(int(item) for item in year_filter)
        findings = [item for item in findings if item.get("year") in allowed]
    return matches, findings
