"""Offline checks for paging, DOI cleaning, title cleaning, ROR rules and a small sample."""
import json
from pathlib import Path

from rrlab_check import agent, clean, config, database, fetch, grades, match, report

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class FakeResponse:
    """Fake response object returning one JSON payload."""

    def __init__(self, data):
        """Store the response payload."""
        self.status_code = 200
        self.data = data

    def json(self):
        """Return the stored JSON payload."""
        return self.data


class FakeSession:
    """Fake HTTP session serving three cursor pages."""

    def __init__(self):
        """Set up three fixed pages and a cursor request log."""
        self.cursors = []
        self.pages = {
            "*": {"results": [{"id": "W1"}], "meta": {"count": 3, "next_cursor": "c2", "cost_usd": 0}},
            "c2": {"results": [{"id": "W2"}], "meta": {"count": 3, "next_cursor": "c3", "cost_usd": 0}},
            "c3": {"results": [{"id": "W3"}], "meta": {"count": 3, "next_cursor": None, "cost_usd": 0}},
        }

    def get(self, url, params=None, headers=None, timeout=None):
        """Return the page for the requested cursor."""
        cursor = (params or {}).get("cursor")
        self.cursors.append(cursor)
        return FakeResponse(self.pages[cursor])


def make_db(tmp_path):
    """Create an empty test database with the project schema."""
    conn = database.connect(tmp_path / "test.db")
    conn.executescript(database.SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def run_single_pair(golden_title, work_title):
    """Run full-rule matching for one synthetic title pair."""
    golden = {
        "golden_id": 1,
        "title": golden_title,
        "first_author": "Muster",
        "year": 2024,
        "venue": "Test",
        "doi": "",
        "type": "article",
        "link": "",
        "note": "",
    }
    work = {
        "work_id": "https://openalex.org/W1",
        "doi": "",
        "title": work_title,
        "publication_year": 2024,
        "publication_date": "",
        "type": "article",
        "venue": "Test",
        "authorships": [
            {"author_id": "https://openalex.org/A1", "author_name": "Max Muster", "position": 0, "institution_name": "RPTU", "ror_id": config.NEW_ROR},
            {"author_id": "https://openalex.org/A2", "author_name": "Karsten Berns", "position": 1, "institution_name": "RPTU", "ror_id": config.NEW_ROR},
        ],
    }
    return match.analyze(
        [golden],
        {work["work_id"]: work},
        {"https://openalex.org/A2": {work["work_id"]}},
        ["https://openalex.org/A2"],
        {"https://openalex.org/A2"},
        [],
        {},
        match.RULE_SETS["full"],
    )


def test_all_result_pages_loaded(tmp_path):
    """Check that cursor paging loads all three fake result pages."""
    fetch.OPENALEX_COST = 0.0
    session = FakeSession()
    pages = fetch.fetch_pages(session, "https://example.test/works", {}, {}, tmp_path, "fake")
    assert len(pages) == 3
    assert [item["results"][0]["id"] for item in pages] == ["W1", "W2", "W3"]
    assert session.cursors == ["*", "c2", "c3"]
    assert len(list(tmp_path.glob("fake_page*.json"))) == 3


def test_doi_variants_stored_as_one_paper(tmp_path):
    """Check that DOI spelling variants are stored as one Crossref paper."""
    base = json.loads((FIXTURES / "crossref_sample.json").read_text(encoding="utf-8"))
    variants = [
        "10.1007/978-3-031-44851-5_2",
        "HTTPS://DOI.ORG/10.1007/978-3-031-44851-5_2",
        " http://dx.doi.org/10.1007/978-3-031-44851-5_2 ",
    ]
    raw_dir = tmp_path / "crossref"
    raw_dir.mkdir()
    for index, value in enumerate(variants, start=1):
        data = json.loads(json.dumps(base))
        data["message"]["DOI"] = value
        (raw_dir / f"doi_variant_{index}.json").write_text(json.dumps(data), encoding="utf-8")
    assert clean.clean_doi(variants[1]) == "10.1007/978-3-031-44851-5_2"
    conn = make_db(tmp_path)
    database.load_crossref(conn, raw_dir)
    conn.commit()
    rows = list(conn.execute("SELECT lookup_key, doi FROM crossref_works"))
    conn.close()
    assert len(rows) == 1
    assert rows[0]["doi"] == "10.1007/978-3-031-44851-5_2"


def test_title_variants_match_and_different_titles_do_not():
    """Check that title variants match while unrelated titles do not."""
    pairs = [
        ("Überblick über Robotik", "Uberblick uber Robotik"),
        ("Reﬂex Control", "Reflex Control"),
        ("Human–Robot Interaction", "Human—Robot Interaction"),
        ("“You Scare Me” in Robotik", '"You Scare Me" in Robotik'),
        ("ROBOT NAVIGATION", "Robot Navigation"),
    ]
    for golden_title, work_title in pairs:
        matches, _ = run_single_pair(golden_title, work_title)
        assert len(matches) == 1
        assert matches[0]["rule"] == "title"
    matches, findings = run_single_pair("Robot Navigation in Forests", "Quantum Chemistry of Molecules")
    assert matches == []
    assert all(item["problem"] != "doubtful" for item in findings)


def test_old_and_new_ror_same_university():
    """Check that old and new ROR IDs count as the same university only."""
    full = match.RULE_SETS["full"]
    simple = match.RULE_SETS["simple"]
    old = clean.clean_ror(config.OLD_ROR)
    new = clean.clean_ror(config.NEW_ROR)
    other = "https://ror.org/03w2j5y17"
    rors = match.accepted_rors(full)
    assert old in rors
    assert new in rors
    assert other not in rors
    assert match.accepted_rors(simple) == {new}
    work_old = {"authorships": [{"author_id": "https://openalex.org/A2", "ror_id": config.OLD_ROR}]}
    work_new = {"authorships": [{"author_id": "https://openalex.org/A2", "ror_id": config.NEW_ROR}]}
    work_other = {"authorships": [{"author_id": "https://openalex.org/A2", "ror_id": other}]}
    kept = {"https://openalex.org/A2"}
    assert match.work_has_accepted_ror(work_old, kept, rors)[0] is True
    assert match.work_has_accepted_ror(work_new, kept, rors)[0] is True
    assert match.work_has_accepted_ror(work_other, kept, rors)[0] is False


def test_sample_golden_matches_missing_and_extra(tmp_path):
    """Check sample golden rows against expected matches, missing and extra works."""
    db_path = tmp_path / "fixture.db"
    database.rebuild(
        db_path=db_path,
        raw_dir=FIXTURES / "raw",
        golden_path=FIXTURES / "golden_sample.csv",
        neighbours_path=FIXTURES / "neighbours_empty.csv",
    )
    conn = database.connect(db_path)
    inputs = report.load_analysis_inputs(conn)
    matches, findings = report.run_rule_set(match.RULE_SETS["full"], inputs)
    conn.close()
    golden_rows, _, works_by_id, _, _, _, _ = inputs
    by_author = {row["first_author"]: row for row in golden_rows}
    main_by_golden = {
        item["golden_id"]: item["work_id"] for item in matches if item["is_main"] == 1
    }
    assert len(golden_rows) == 4
    assert main_by_golden.get(by_author["Sivak"]["golden_id"]) == "https://openalex.org/W4390533663"
    assert main_by_golden.get(by_author["Vonwirth"]["golden_id"]) == "https://openalex.org/W4292852813"
    assert main_by_golden.get(by_author["Kremer"]["golden_id"]) == "https://openalex.org/W4395098035"
    assert main_by_golden.get(by_author["Deoli"]["golden_id"]) is None
    assert len(main_by_golden) == 3
    missing = [item for item in findings if item["problem"] == "missing_not_in_openalex"]
    assert [item["golden_id"] for item in missing] == [by_author["Deoli"]["golden_id"]]
    extra = [item for item in findings if item["problem"] == "extra"]
    assert sorted(item["work_id"] for item in extra) == ["https://openalex.org/W4362659283"]
    wrong_year = {
        (item["golden_id"], works_by_id[item["work_id"]]["publication_year"])
        for item in findings
        if item["problem"] == "wrong_year"
    }
    assert wrong_year == {
        (by_author["Vonwirth"]["golden_id"], 2022),
        (by_author["Kremer"]["golden_id"], 2024),
    }


def test_neighbour_versions_are_linked():
    """Check that a second DOI version of a neighbour paper is linked, not extra."""
    neighbour = {"title": "Same Paper.", "first_author": "Muster", "year": 2026}
    works = []
    for index, doi in enumerate(("https://doi.org/10.1000/a", "https://doi.org/10.1000/b"), start=1):
        works.append(
            {
                "work_id": f"https://openalex.org/W{index}",
                "doi": doi,
                "title": "Same Paper",
                "publication_year": 2024,
                "publication_date": "",
                "type": "article",
                "venue": "Test",
                "authorships": [
                    {"author_id": "https://openalex.org/A1", "author_name": "Max Muster", "position": 0, "institution_name": "RPTU", "ror_id": config.NEW_ROR},
                    {"author_id": "https://openalex.org/A2", "author_name": "Karsten Berns", "position": 1, "institution_name": "RPTU", "ror_id": config.NEW_ROR},
                ],
            }
        )
    full = match.link_neighbour_versions(
        works, [neighbour], match.RULE_SETS["full"], set(), set()
    )
    simple = match.link_neighbour_versions(
        works, [neighbour], match.RULE_SETS["simple"], set(), set()
    )
    assert full == {"https://openalex.org/W2"}
    assert simple == set()
    works_by_id = {work["work_id"]: work for work in works}
    _, findings = match.analyze(
        [],
        works_by_id,
        {"https://openalex.org/A2": set(works_by_id)},
        ["https://openalex.org/A2"],
        {"https://openalex.org/A2"},
        [neighbour],
        {},
        match.RULE_SETS["full"],
    )
    assert all(item["problem"] != "extra" for item in findings)


def test_invented_evidence_becomes_unsure():
    """Check that unknown or unfit fact IDs are downgraded to unsure."""
    case = {"case_id": "case_x", "problem": "wrong_year"}
    facts = [
        {"id": "C1", "kind": "date", "source": "crossref", "text": "Crossref issued year: 2024"},
        {"id": "C2", "kind": "author", "source": "crossref", "text": "Crossref author 1: Someone"},
    ]
    good = {
        "verdict": "openalex_right",
        "reason": "Crossref gives 2024.",
        "evidence": ["C1"],
    }
    bad = {
        "verdict": "openalex_right",
        "reason": "Crossref gives 2024.",
        "evidence": ["C9"],
    }
    wrong_kind = {
        "verdict": "openalex_right",
        "reason": "Crossref gives 2024.",
        "evidence": ["C2"],
    }
    assert agent.validate_answer(good, case, facts)["verdict"] == "openalex_right"
    result = agent.validate_answer(bad, case, facts)
    assert result["verdict"] == "unsure"
    assert result["note"] == "evidence check failed: unknown fact ID C9"
    result = agent.validate_answer(wrong_kind, case, facts)
    assert result["verdict"] == "unsure"
    assert "evidence kind does not fit openalex_right" in result["note"]


def test_agent_input_has_only_allowed_fields(tmp_path):
    """Check that answer columns are removed before a case reaches the agent."""
    columns = list(agent.ALLOWED_FIELDS) + [
        "note",
        "my_verdict",
        "my_comment",
        "correct_verdict",
        "how_built",
    ]
    values = ["" for _ in columns]
    values[columns.index("case_id")] = "real_1"
    values[columns.index("problem")] = "extra"
    values[columns.index("correct_verdict")] = "wrong_author"
    values[columns.index("how_built")] = "private"
    path = tmp_path / "case_with_answers.csv"
    path.write_text(
        ",".join(columns) + "\n" + ",".join(values) + "\n",
        encoding="utf-8",
    )
    rows = agent.read_visible_rows(path)
    assert len(rows) == 1
    assert set(rows[0]) == set(agent.ALLOWED_FIELDS)
    raw = dict(rows[0])
    raw.update({"correct_verdict": "wrong_author", "how_built": "private", "my_verdict": "lab_right"})
    result = agent.build_agent_input(raw, "case_anon")
    assert set(result) == set(agent.ALLOWED_FIELDS)
    assert result["case_id"] == "case_anon"
    assert "correct_verdict" not in result
    assert "how_built" not in result
    assert "my_verdict" not in result


def test_name_rule_ignores_titles_and_checks_affiliation():
    """Check the shared name rule with titles, similar names and initials."""
    assert grades.is_karsten_name("Dr. Karsten Berns")
    assert grades.is_karsten_name("Prof. Dr. Karsten Berns")
    assert not grades.is_karsten_name("Karsten Körkemeyer")
    assert grades.is_karsten_name("K. Berns", affiliation="RPTU in Kaiserslautern")
    assert not grades.is_karsten_name("K. Berns", affiliation="University of Bonn")
    assert grades.is_karsten_name("K. Berns", other_names=["Karsten Berns"])


def test_every_model_input_has_lab_list_fact():
    """Check that every collected model input includes a fact from the lab list."""
    class FakeTools:
        """Minimal fake tools returning fixed lookups."""

        def crossref_summary(self, doi):
            """Return a missing Crossref summary."""
            return {"found": False, "doi": doi}

        def openalex_summary(self, work_id, case_input):
            """Return a missing OpenAlex summary."""
            return {"found": False, "work_id": work_id}

        def search_openalex(self, title, case_input):
            """Return no OpenAlex search results."""
            return []

        def search_lab_list(self, title, case_input):
            """Return one matching lab list entry."""
            return [{"title": title, "first_author": "Muster", "year": 2024, "venue": "Venue", "source": "lab", "similarity": 1.0}]

    tools = FakeTools()
    for case in ({"title": "First Paper", "doi": "10.1/a"}, {"title": "Second Paper", "doi": ""}):
        facts, _ = agent.collect_case_facts(case, tools)
        messages = agent.build_initial_messages(case, facts)
        user_text = messages[1]["content"]
        assert any(fact.get("source") == "lab_list" for fact in facts)
        assert "[L1]" in user_text


def test_grades_do_not_treat_openalex_as_independent():
    """Check that OpenAlex plus publisher data without the lab list stays medium."""
    grade, reason = grades.confidence_grade(False, True, True, True)
    assert grade == "medium"
    assert "not on the lab list" in reason
    assert grades.confidence_grade(True, False, True, True)[0] == "strong"
    assert grades.confidence_grade(True, False, False, False)[0] == "medium"
    assert grades.confidence_grade(False, True, False, False)[0] == "open"


def write_test_csv(path, columns, rows):
    """Write a small CSV file with the given columns and rows."""
    import csv

    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def build_site_case(tmp_path, monkeypatch, unconfirmed_extra=False):
    """Create a small database and result files for the site check."""
    import shutil

    conn = make_db(tmp_path)
    conn.execute(
        "INSERT INTO golden VALUES (1, 'Paper One.', 'Muster', 2023, 'Venue', '10.1/a', 'article', '', '')"
    )
    conn.execute(
        "INSERT INTO golden VALUES (2, 'Paper Two.', 'Muster', 2024, 'Venue', '', 'article', '', '')"
    )
    conn.execute(
        "INSERT INTO golden VALUES (3, 'Paper Three.', 'Muster', 2025, 'Venue', '', 'article', '', '')"
    )
    works = [
        ("https://openalex.org/W1", "https://doi.org/10.1/a", "Paper One", 2023),
        ("https://openalex.org/W2", "https://doi.org/10.1/b", "Paper Two", 2024),
        ("https://openalex.org/W4", "https://doi.org/10.1/c", "Extra Paper", 2025),
    ]
    if unconfirmed_extra:
        works.append(("https://openalex.org/W5", "https://doi.org/10.1/extra2", "Other Extra", 2025))
    conn.executemany(
        "INSERT INTO openalex_works VALUES (?, ?, ?, ?, '', 'article', 'Venue', 'openalex', '', '')",
        works,
    )
    conn.executemany(
        "INSERT INTO authorships (work_id, author_id, author_name, position, institution_name, ror_id) VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("https://openalex.org/W1", "A1", "Max Muster", 0, "Partner Lab", "https://ror.org/abc"),
            ("https://openalex.org/W1", "A2", "Karsten Berns", 1, "RPTU", config.NEW_ROR),
            ("https://openalex.org/W2", "A3", "Max Muster", 0, "Partner Lab", "https://ror.org/abc"),
            ("https://openalex.org/W4", "A4", "Max Muster", 0, "Partner Lab", "https://ror.org/abc"),
        ],
    )
    conn.executemany(
        "INSERT INTO matches (rule_set, golden_id, work_id, rule, is_main) VALUES (?, ?, ?, ?, ?)",
        [
            ("full", 1, "https://openalex.org/W1", "doi", 1),
            ("full", 2, "https://openalex.org/W2", "title", 1),
            ("simple", 1, "https://openalex.org/W1", "doi", 1),
        ],
    )
    findings = [
        ("full", "missing_not_in_openalex", 3, None, None, ""),
        ("full", "extra", None, "https://openalex.org/W4", None, ""),
    ]
    if unconfirmed_extra:
        findings.append(("full", "extra", None, "https://openalex.org/W5", None, ""))
    conn.executemany(
        "INSERT INTO findings (rule_set, problem, golden_id, work_id, related_work_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
        findings,
    )
    conn.executemany(
        "INSERT INTO crossref_works VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("doi:10.1/a", "doi", "10.1/a", "10.1/a", "Paper One", "Max Muster; Karsten Berns", '["", ""]', "Venue", "article", 2023, None, None, 1),
            ("doi:10.1/c", "doi", "10.1/c", "10.1/c", "Extra Paper", "Max Muster; Karsten Berns", '["", ""]', "Venue", "article", 2025, None, None, 1),
            ("bib:golden_3", "bib", "golden_3", "10.1/d", "Paper Three", "Max Muster; Karsten Berns", '["", ""]', "Venue", "article", 2025, None, None, 1),
        ],
    )
    conn.commit()
    results_dir = tmp_path / "results"
    data_dir = tmp_path / "data"
    run_dir = results_dir / "runs" / "qwen3-8b_v1"
    logs_dir = run_dir / "agent_logs"
    logs_dir.mkdir(parents=True)
    data_dir.mkdir()
    write_test_csv(
        results_dir / "cases_to_judge.csv",
        ["case_id", "problem", "title", "first_author", "lab_year", "openalex_year", "crossref_years", "venue", "doi", "openalex_url", "other_authors"],
        [{"case_id": "real_1", "problem": "wrong_year", "title": "Paper Two.", "first_author": "Muster", "lab_year": "2024", "openalex_year": "2023", "crossref_years": "2024", "venue": "Venue", "doi": "10.1/b", "openalex_url": "https://openalex.org/W2", "other_authors": ""}],
    )
    write_test_csv(
        data_dir / "reference_verdicts.csv",
        ["case_id", "title", "first_author", "problem", "my_verdict", "my_comment", "how_sure", "proof"],
        [{"case_id": "real_1", "title": "Paper Two.", "first_author": "Muster", "problem": "wrong_year", "my_verdict": "openalex_right", "my_comment": "Checked.", "how_sure": "sure", "proof": "publisher"}],
    )
    write_test_csv(
        data_dir / "trap_cases.csv",
        ["case_id", "title", "first_author", "problem", "correct_verdict"],
        [{"case_id": "trap_1", "title": "Extra Paper.", "first_author": "Muster", "problem": "wrong_year", "correct_verdict": "openalex_right"}],
    )
    answer_columns = ["case_id", "source", "source_case_id", "problem", "title", "first_author", "lab_year", "openalex_year", "crossref_years", "venue", "doi", "openalex_url", "other_authors", "verdict", "reason", "evidence", "note"]
    write_test_csv(
        run_dir / "agent_answers.csv",
        answer_columns,
        [
            {"case_id": "anon_real", "source": "real", "source_case_id": "real_1", "problem": "wrong_year", "title": "Paper Two.", "first_author": "Muster", "lab_year": "2024", "openalex_year": "2023", "crossref_years": "2024", "venue": "Venue", "doi": "10.1/b", "openalex_url": "https://openalex.org/W2", "other_authors": "", "verdict": "openalex_right", "reason": "Crossref gives 2024.", "evidence": '["C1"]', "note": ""},
            {"case_id": "anon_trap", "source": "trap", "source_case_id": "trap_1", "problem": "wrong_year", "title": "Extra Paper.", "first_author": "Muster", "lab_year": "2024", "openalex_year": "2023", "crossref_years": "2024", "venue": "Venue", "doi": "10.1/c", "openalex_url": "https://openalex.org/W4", "other_authors": "", "verdict": "openalex_right", "reason": "Crossref gives 2024.", "evidence": '["C1"]', "note": ""},
        ],
    )
    (run_dir / "run_meta.json").write_text(json.dumps({"model": "qwen3-8b_v1"}), encoding="utf-8")
    (logs_dir / "anon_real.json").write_text(
        json.dumps({"facts": [{"id": "C1", "text": "Crossref issued year: 2024", "kind": "date", "source": "crossref"}]}),
        encoding="utf-8",
    )
    write_test_csv(data_dir / "audit_log.csv", ["date", "what", "why", "who"], [])
    (results_dir / "test_proof.md").write_text(
        "| Bug | Test that should catch it | Caught | Other tests that also failed |\n"
        "| --- | --- | --- | --- |\n"
        "| 1: sample | test_sample | yes | none |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    from rrlab_check import site

    data = site.build_site_data(conn)
    expected = {
        "all-lab": conn.execute("SELECT COUNT(*) FROM golden").fetchone()[0],
        "found-simple": conn.execute("SELECT COUNT(*) FROM matches WHERE rule_set = 'simple' AND is_main = 1").fetchone()[0],
        "found-full": conn.execute("SELECT COUNT(*) FROM matches WHERE rule_set = 'full' AND is_main = 1").fetchone()[0],
        "missing": conn.execute("SELECT COUNT(*) FROM golden g WHERE NOT EXISTS (SELECT 1 FROM matches m WHERE m.rule_set = 'full' AND m.is_main = 1 AND m.golden_id = g.golden_id)").fetchone()[0],
        "extra-confirmed": conn.execute("SELECT COUNT(*) FROM findings f JOIN crossref_works c ON c.lookup_kind = 'doi' AND c.doi = (SELECT substr(doi, 17) FROM openalex_works w WHERE w.work_id = f.work_id) WHERE f.rule_set = 'full' AND f.problem = 'extra' AND c.found = 1").fetchone()[0],
    }
    conn.close()
    root = Path(__file__).resolve().parent.parent
    docs = tmp_path / "docs"
    (docs / "vendor").mkdir(parents=True)
    shutil.copy2(root / "docs" / "site.css", docs / "site.css")
    shutil.copy2(root / "docs" / "site.js", docs / "site.js")
    shutil.copy2(root / "docs" / "vendor" / "echarts.min.js", docs / "vendor" / "echarts.min.js")
    index_path = docs / "index.html"
    index_path.write_text(site.page_html(data), encoding="utf-8")
    return index_path, expected


def test_site_numbers_filter_details_review_and_export(tmp_path, monkeypatch):
    """Check page counts, filtering, details, review saving and export in Chrome."""
    import csv
    from playwright.sync_api import sync_playwright

    import pytest

    index_path, expected = build_site_case(tmp_path, monkeypatch)
    html = index_path.read_text(encoding="utf-8")
    payload = html.split('<script id="page-data" type="application/json">')[1].split("</script>")[0]
    page_data = json.loads(payload)
    assert page_data["counts"]["lab_papers"] == expected["all-lab"]
    assert page_data["counts"]["found_simple"] == expected["found-simple"]
    assert page_data["counts"]["found_full"] == expected["found-full"]
    assert page_data["counts"]["missing"] == expected["missing"]
    assert page_data["counts"]["extra_confirmed"] == expected["extra-confirmed"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        requests = []
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(index_path.as_uri(), wait_until="load")
        page.wait_for_selector("#count-buttons .count-button")
        counts = page.eval_on_selector_all(
            "#count-buttons .count-button",
            "nodes => Object.fromEntries(nodes.map(node => [node.dataset.filter, Number(node.querySelector('.count-number').textContent)]))",
        )
        assert counts == expected
        visible = page.inner_text("body")
        assert "missing_" not in visible
        assert "&#x" not in visible
        page.click('#count-buttons .count-button[data-filter="found-full"]')
        assert page.locator(".paper-row").count() == expected["found-full"]
        page.locator(".paper-row .open-details").first.click()
        assert page.locator(".detail-row:not([hidden])").count() == 1
        page.click("#show-all-papers")
        assert page.locator(".paper-row").count() == len(page_data["papers"])
        assert page.inner_text("#active-filter") == "No filter"
        card = page.locator(".review-card").first
        assert not card.evaluate("node => node.open")
        card.locator("summary").click()
        card.locator(".approve").click()
        assert "Saved: Approved" in card.locator(".review-decision").inner_text()
        page.click('.review-filter[data-filter="wrong"]')
        assert page.locator(".review-card").count() == 0
        page.click('.review-filter[data-filter="passed"]')
        assert page.locator(".review-card").count() == 0
        page.click('.review-filter[data-filter="right"]')
        assert page.locator(".review-card").count() == 1
        page.click('.review-filter[data-filter="all"]')
        with page.expect_download() as download_info:
            page.click("#export-review")
        download = download_info.value
        path = download.path()
        rows = list(csv.DictReader(open(path, newline="", encoding="utf-8")))
        assert rows[0]["run"] == "qwen3-8b_v1"
        assert rows[0]["decision"] == "Approved"
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(150)
        width_ok = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert width_ok
        assert all(not url.startswith(("http://", "https://")) for url in requests)
        assert errors == []
        browser.close()


def test_page_has_all_lab_and_extra_papers_and_k_berns_affiliation(tmp_path, monkeypatch):
    """Check page paper count includes every extra paper and K. Berns affiliation is accepted."""
    from rrlab_check import grades

    index_path, expected = build_site_case(tmp_path, monkeypatch, unconfirmed_extra=True)
    html = index_path.read_text(encoding="utf-8")
    payload = html.split('<script id="page-data" type="application/json">')[1].split("</script>")[0]
    page_data = json.loads(payload)
    assert len(page_data["papers"]) == expected["all-lab"] + 2
    assert page_data["counts"]["extra_papers"] == 2
    affiliation = "Technical University of Kaiserslautern,Robotics Research Lab,Germany"
    assert grades.is_karsten_name("K. Berns", affiliation=affiliation)
    assert grades.names_karsten("K. Berns", affiliations=[affiliation])
