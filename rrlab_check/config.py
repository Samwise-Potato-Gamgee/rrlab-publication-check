"""Paths, target years, institution IDs and request limits for the project."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
OPENALEX_RAW_DIR = RAW_DIR / "openalex"
CROSSREF_RAW_DIR = RAW_DIR / "crossref"
DB_PATH = DATA_DIR / "publications.db"
GOLDEN_PATH = DATA_DIR / "golden_list.csv"
NEIGHBOURS_PATH = DATA_DIR / "lab_list_neighbours.csv"
RESULTS_DIR = ROOT / "results"

AUTHOR_SEARCH_TERM = "Karsten Berns"
WANTED_AUTHOR_NAMES = {"karsten berns", "k berns"}
AFFILIATION_KEYWORDS = (
    "kaiserslautern",
    "karlsruhe institute of technology",
    "forschungszentrum informatik",
    "fzi",
)
OLD_ROR = "https://ror.org/04zrf7b53"
NEW_ROR = "https://ror.org/01qrts582"
TARGET_YEARS = (2023, 2024, 2025)
FETCH_YEARS = (2022, 2023, 2024, 2025, 2026)
ALLOWED_YEARS = (2022, 2023, 2024, 2025, 2026)

OPENALEX_BASE = "https://api.openalex.org"
CROSSREF_BASE = "https://api.crossref.org"
REQUEST_TIMEOUT = 30
MAX_RETRIES = 5
MAX_COST_USD = 0.20
CROSSREF_DELAY = 1.0

SANITY_MAIN_COUNT = 63
SANITY_ALL_COUNT = 69
SANITY_TOLERANCE = 10

RULE_NAMES = (
    "all_author_records",
    "clean_doi",
    "clean_title",
    "year_tolerance",
    "same_university",
    "group_versions",
)
