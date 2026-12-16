-- Tables for authors, works, authorships, golden rows, neighbours, Crossref, matches and findings.

CREATE TABLE author_records (
    record_id INTEGER PRIMARY KEY AUTOINCREMENT,
    openalex_id TEXT NOT NULL UNIQUE,
    display_name TEXT,
    works_count INTEGER,
    kept INTEGER NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE openalex_works (
    work_id TEXT PRIMARY KEY,
    doi TEXT,
    title TEXT,
    publication_year INTEGER,
    publication_date TEXT,
    type TEXT,
    venue TEXT,
    source TEXT NOT NULL,
    raw_file TEXT,
    arxiv_ids TEXT
);

CREATE TABLE authorships (
    authorship_id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL REFERENCES openalex_works(work_id),
    author_id TEXT,
    author_name TEXT,
    raw_author_name TEXT,
    position INTEGER NOT NULL,
    institution_name TEXT,
    ror_id TEXT
);

CREATE TABLE work_records (
    work_id TEXT NOT NULL REFERENCES openalex_works(work_id),
    author_record_id TEXT NOT NULL,
    PRIMARY KEY (work_id, author_record_id)
);

CREATE TABLE golden (
    golden_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    first_author TEXT,
    year INTEGER NOT NULL,
    venue TEXT,
    doi TEXT,
    type TEXT,
    link TEXT,
    note TEXT
);

CREATE TABLE lab_neighbours (
    neighbour_id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    first_author TEXT,
    year INTEGER NOT NULL
);

CREATE TABLE crossref_works (
    lookup_key TEXT PRIMARY KEY,
    lookup_kind TEXT NOT NULL,
    lookup_value TEXT,
    doi TEXT,
    title TEXT,
    authors TEXT,
    author_affiliations TEXT,
    container_title TEXT,
    type TEXT,
    issued_year INTEGER,
    print_year INTEGER,
    online_year INTEGER,
    found INTEGER NOT NULL
);

CREATE TABLE openalex_lookups (
    lookup_id INTEGER PRIMARY KEY AUTOINCREMENT,
    golden_id INTEGER NOT NULL REFERENCES golden(golden_id),
    query_kind TEXT NOT NULL,
    query_value TEXT,
    corpus TEXT NOT NULL,
    found INTEGER NOT NULL,
    work_id TEXT,
    raw_file TEXT
);

CREATE TABLE matches (
    match_id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_set TEXT NOT NULL,
    golden_id INTEGER NOT NULL REFERENCES golden(golden_id),
    work_id TEXT NOT NULL REFERENCES openalex_works(work_id),
    rule TEXT NOT NULL,
    is_main INTEGER NOT NULL,
    UNIQUE (rule_set, golden_id, work_id)
);

CREATE TABLE findings (
    finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_set TEXT NOT NULL,
    problem TEXT NOT NULL,
    golden_id INTEGER REFERENCES golden(golden_id),
    work_id TEXT,
    related_work_id TEXT,
    detail TEXT
);

CREATE INDEX idx_works_year ON openalex_works(publication_year);
CREATE INDEX idx_authorships_work ON authorships(work_id);
CREATE INDEX idx_matches_rule_set ON matches(rule_set);
CREATE INDEX idx_findings_rule_set ON findings(rule_set, problem);
