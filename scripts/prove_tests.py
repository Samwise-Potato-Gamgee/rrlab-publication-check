"""Prove each pytest check catches one deliberate bug in a temporary copy."""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUGS = [
    {
        "name": "stop after the first page",
        "test": "test_all_result_pages_loaded",
        "file": "rrlab_check/fetch.py",
        "old": '        next_cursor = (data.get("meta") or {}).get("next_cursor")\n        if not next_cursor:\n            break',
        "new": "        break",
    },
    {
        "name": "remove the DOI clean-up",
        "test": "test_doi_variants_stored_as_one_paper",
        "file": "rrlab_check/clean.py",
        "old": r'''    text = str(doi).strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"\s+", "", text)
    return text''',
        "new": '    return str(doi) if doi is not None else ""',
    },
    {
        "name": "remove the title clean-up",
        "test": "test_title_variants_match_and_different_titles_do_not",
        "file": "rrlab_check/clean.py",
        "old": '''    text = decode_entities(title)
    text = unicodedata.normalize("NFKC", text)
    text = text.casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    chars = [ch if ch.isalnum() else " " for ch in text]
    return " ".join("".join(chars).split())''',
        "new": '    return str(title) if title is not None else ""',
    },
    {
        "name": "accept only the new ROR ID",
        "test": "test_old_and_new_ror_same_university",
        "file": "rrlab_check/match.py",
        "old": '''    if rules.get("same_university"):
        return {clean_ror(OLD_ROR), clean_ror(NEW_ROR)}
    return {clean_ror(NEW_ROR)}''',
        "new": "    return {clean_ror(NEW_ROR)}",
    },
    {
        "name": "remove the year tolerance",
        "test": "test_sample_golden_matches_missing_and_extra",
        "file": "rrlab_check/match.py",
        "old": '''    if rules.get("year_tolerance"):
        return diff <= 1
    return diff == 0''',
        "new": "    return diff == 0",
    },
    {
        "name": "remove the evidence check",
        "test": "test_invented_evidence_becomes_unsure",
        "file": "rrlab_check/agent.py",
        "old": '''    by_id = {fact.get("id"): fact for fact in facts}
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
        return base''',
        "new": "    pass",
    },
    {
        "name": "pass on all columns",
        "test": "test_agent_input_has_only_allowed_fields",
        "file": "rrlab_check/agent.py",
        "old": '''    result = {
        field: decode_entities(case.get(field, ""))
        for field in ALLOWED_FIELDS
        if field != "case_id"
    }''',
        "new": '''    result = {
        field: decode_entities(case.get(field, ""))
        for field in case
        if field != "case_id"
    }''',
    },
    {
        "name": "show the simple count as the full result",
        "test": "test_site_numbers_filter_details_review_and_export",
        "file": "rrlab_check/grades.py",
        "old": '        "found_full": sum(1 for paper in lab_papers if paper["full_found"]),',
        "new": '        "found_full": sum(1 for paper in lab_papers if paper["simple_found"]),',
    },
    {
        "name": "count OpenAlex as an independent source",
        "test": "test_grades_do_not_treat_openalex_as_independent",
        "file": "rrlab_check/grades.py",
        "old": '''    if has_lab and publisher_found and publisher_names:
        return "strong", "On the lab list and confirmed by publisher data, which names Karsten Berns."''',
        "new": '''    if (has_lab or has_openalex) and publisher_found and publisher_names:
        return "strong", "On the lab list and confirmed by publisher data, which names Karsten Berns."''',
    },
    {
        "name": "do not ignore titles such as Dr.",
        "test": "test_name_rule_ignores_titles_and_checks_affiliation",
        "file": "rrlab_check/clean.py",
        "old": "    cleaned = strip_honorifics(name)",
        "new": "    cleaned = clean_name(name)",
    },
    {
        "name": "leave out the lab list lookup",
        "test": "test_every_model_input_has_lab_list_fact",
        "file": "rrlab_check/agent.py",
        "old": '        ("search_lab_list", tools.search_lab_list(case_input.get("title") or "", case_input)),\n',
        "new": "",
    },
    {
        "name": "drop unconfirmed extras and use the old name check",
        "test": "test_page_has_all_lab_and_extra_papers_and_k_berns_affiliation",
        "changes": [
            {
                "file": "rrlab_check/grades.py",
                "old": '        paper = extra_paper(conn, work, work_findings, entries)\n        papers.append(paper)\n    return papers',
                "new": '        paper = extra_paper(conn, work, work_findings, entries)\n        if paper["confirmed_extra"]:\n            papers.append(paper)\n    return papers',
            },
            {
                "file": "rrlab_check/grades.py",
                "old": '''    aff_list = affiliations if isinstance(affiliations, list) else []
    for index, name in enumerate(names):
        aff = aff_list[index] if index < len(aff_list) else affiliation
        if is_karsten_name(name, affiliation=aff, other_names=names):
            return True''',
                "new": '''    for name in names:
        if is_karsten_name(name, other_names=names):
            return True''',
            },
        ],
    },
]


def copy_project(destination):
    """Copy the package and tests needed by pytest into a temporary folder."""
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache")
    shutil.copytree(ROOT / "rrlab_check", destination / "rrlab_check", ignore=ignore)
    shutil.copytree(ROOT / "tests", destination / "tests", ignore=ignore)
    shutil.copytree(
        ROOT / "docs",
        destination / "docs",
        ignore=shutil.ignore_patterns("index.html", "__pycache__"),
    )


def bug_changes(bug):
    """Return the list of file edits that make one deliberate bug."""
    if "changes" in bug:
        return bug["changes"]
    return [{"file": bug["file"], "old": bug["old"], "new": bug["new"]}]


def check_replacements():
    """Check that every replacement text exists exactly once in the real source."""
    for bug in BUGS:
        for change in bug_changes(bug):
            source = (ROOT / change["file"]).read_text(encoding="utf-8")
            count = source.count(change["old"])
            if count != 1:
                raise SystemExit(
                    f"Expected exactly one match in {change['file']} for '{bug['name']}', found {count}"
                )


def apply_bug(workdir, bug):
    """Apply one deliberate bug to a copied source file."""
    for change in bug_changes(bug):
        path = workdir / change["file"]
        source = path.read_text(encoding="utf-8")
        count = source.count(change["old"])
        if count != 1:
            raise SystemExit(
                f"Expected exactly one match in copied {change['file']} for '{bug['name']}', found {count}"
            )
        path.write_text(source.replace(change["old"], change["new"], 1), encoding="utf-8")


def run_pytest(workdir, xml_path):
    """Run pytest in a temporary project copy and return the process result."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(workdir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("OPENALEX_API_KEY", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            f"--junitxml={xml_path}",
            "tests/test_checks.py",
        ],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def parse_results(xml_path):
    """Read per-test outcomes and assertion-failure status from a junit report."""
    if not xml_path.exists():
        return {}
    tree = ET.parse(xml_path)
    results = {}
    for case in tree.iter("testcase"):
        name = case.attrib.get("name", "")
        failure = case.find("failure")
        error = case.find("error")
        skipped = case.find("skipped")
        if error is not None:
            message = (error.attrib.get("message", "") or "") + " " + (error.text or "")
            results[name] = ("error", message)
        elif failure is not None:
            message = (failure.attrib.get("message", "") or "") + " " + (failure.text or "")
            is_assertion = "assert" in message.lower() or "AssertionError" in message
            results[name] = ("assertion" if is_assertion else "failure", message)
        elif skipped is not None:
            results[name] = ("skipped", "")
        else:
            results[name] = ("passed", "")
    return results


def run_case(bug=None):
    """Run the test suite in a fresh copy, optionally with one bug applied."""
    with tempfile.TemporaryDirectory() as temp_dir:
        workdir = Path(temp_dir) / "work"
        copy_project(workdir)
        if bug:
            apply_bug(workdir, bug)
        xml_path = Path(temp_dir) / "result.xml"
        process = run_pytest(workdir, xml_path)
        return process, parse_results(xml_path)


def write_report(rows):
    """Write the bug-proof table to results/test_proof.md."""
    results_dir = ROOT / "results"
    results_dir.mkdir(exist_ok=True)
    lines = [
        "| Bug | Test that should catch it | Caught | Other tests that also failed |",
        "| --- | --- | --- | --- |",
    ]
    for index, name, test_name, caught, others in rows:
        other_text = ", ".join(others) if others else "none"
        lines.append(
            f"| {index}: {name} | {test_name} | {'yes' if caught else 'no'} | {other_text} |"
        )
    (results_dir / "test_proof.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    """Run the clean baseline, then each bug, and exit nonzero if any bug escapes."""
    check_replacements()
    baseline_process, baseline_results = run_case()
    baseline_ok = bool(baseline_results) and all(
        status == "passed" for name, (status, _) in baseline_results.items()
    )
    if not baseline_ok:
        print(baseline_process.stdout)
        print(baseline_process.stderr)
        raise SystemExit("Baseline tests did not all pass")
    rows = []
    all_caught = True
    for index, bug in enumerate(BUGS, start=1):
        process, results = run_case(bug)
        target_status = results.get(bug["test"], ("missing", ""))[0]
        caught = target_status == "assertion"
        others = sorted(
            name
            for name, (status, _) in results.items()
            if name != bug["test"] and status not in ("passed", "skipped")
        )
        rows.append((index, bug["name"], bug["test"], caught, others))
        if not caught:
            all_caught = False
            print(f"Bug {index} not caught by {bug['test']}: {target_status}")
            print(process.stdout)
            print(process.stderr)
    write_report(rows)
    print(f"Wrote {ROOT / 'results' / 'test_proof.md'}")
    if not all_caught:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
