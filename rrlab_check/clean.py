"""Clean-up and normalisation helpers for DOIs, titles, names, ROR IDs and works."""
import html
import re
import unicodedata

from .config import NEW_ROR, OLD_ROR


def clean_doi(doi):
    """Return a lower-case bare DOI without URL prefixes or spaces."""
    if doi is None:
        return ""
    text = str(doi).strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def simple_doi(doi):
    """Remove only a leading https://doi.org/ prefix from a DOI."""
    text = doi or ""
    prefix = "https://doi.org/"
    if text.startswith(prefix):
        return text[len(prefix):]
    return text


def simple_title(title):
    """Lower-case a title, trim outer spaces and remove one final full stop."""
    text = (title or "").lower().strip()
    if text.endswith("."):
        text = text[:-1]
    return text.strip()


def decode_entities(text):
    """Decode HTML entities repeatedly so double-encoded text is also plain."""
    value = "" if text is None else str(text)
    for _ in range(4):
        decoded = html.unescape(value)
        if decoded == value:
            return value
        value = decoded
    return value


def clean_title(title):
    """Return a normalised title with entities decoded, accents removed and punctuation spaced."""
    if title is None:
        return ""
    text = decode_entities(title)
    text = unicodedata.normalize("NFKC", text)
    text = text.casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    chars = [ch if ch.isalnum() else " " for ch in text]
    return " ".join("".join(chars).split())


def clean_name(name):
    """Return a normalised name for author comparisons."""
    return clean_title(name)


HONORIFIC_TOKENS = {
    "dr", "prof", "professor", "doctor", "ing", "dipl", "dipling",
    "rer", "nat", "habil", "med", "phil",
}


def strip_honorifics(name):
    """Remove leading academic titles before comparing a person name."""
    tokens = clean_name(name).split()
    while tokens and tokens[0] in HONORIFIC_TOKENS:
        tokens = tokens[1:]
    return " ".join(tokens)


def kaiserslautern_affiliation(*values):
    """Check whether affiliation text or ROR IDs point to Kaiserslautern."""
    text = " ".join(str(value or "") for value in values)
    lowered = text.lower()
    rors = {clean_ror(OLD_ROR), clean_ror(NEW_ROR)}
    if any(ror and ror in lowered for ror in rors):
        return True
    cleaned = clean_name(text)
    return "kaiserslautern" in cleaned or "rptu" in cleaned


def is_karsten_berns(name, affiliation="", other_names=()):
    """Decide whether a name is Karsten Berns, accepting K. Berns only with a Kaiserslautern link."""
    cleaned = strip_honorifics(name)
    tokens = tuple(cleaned.split())
    if tokens in {("karsten", "berns"), ("berns", "karsten")}:
        return True
    if tokens in {("k", "berns"), ("berns", "k")}:
        if kaiserslautern_affiliation(affiliation):
            return True
        for other in other_names or ():
            other_tokens = tuple(strip_honorifics(other).split())
            if other_tokens in {("karsten", "berns"), ("berns", "karsten")}:
                return True
    return False


def clean_ror(ror):
    """Return a lower-case ROR URL without a trailing slash."""
    if ror is None:
        return ""
    return str(ror).strip().lower().rstrip("/")


def clean_venue(venue):
    """Return a normalised venue name."""
    return clean_title(venue)


def first_author_matches(golden_author, openalex_name):
    """Check whether the golden first author appears as tokens in an OpenAlex name."""
    golden = clean_name(golden_author)
    full = clean_name(openalex_name)
    if not golden or not full:
        return False
    return f" {golden} " in f" {full} "


def work_venue(raw):
    """Extract the best available venue name from an OpenAlex work."""
    primary = raw.get("primary_location") or {}
    source = primary.get("source") or {}
    if source.get("display_name"):
        return source["display_name"]
    for location in raw.get("locations") or []:
        src = (location or {}).get("source") or {}
        if src.get("display_name"):
            return src["display_name"]
    return ""


def normalize_work(raw):
    """Turn a raw OpenAlex work into a small dictionary used by matching and storage."""
    authorships = []
    for position, item in enumerate(raw.get("authorships") or []):
        author = item.get("author") or {}
        institutions = item.get("institutions") or []
        if not institutions:
            authorships.append(
                {
                    "author_id": author.get("id"),
                    "author_name": author.get("display_name") or "",
                    "raw_author_name": item.get("raw_author_name") or author.get("display_name") or "",
                    "position": position,
                    "institution_name": "",
                    "ror_id": "",
                }
            )
        for inst in institutions:
            authorships.append(
                {
                    "author_id": author.get("id"),
                    "author_name": author.get("display_name") or "",
                    "raw_author_name": item.get("raw_author_name") or author.get("display_name") or "",
                    "position": position,
                    "institution_name": inst.get("display_name") or "",
                    "ror_id": clean_ror(inst.get("ror")),
                }
            )
    return {
        "work_id": raw.get("id"),
        "doi": raw.get("doi") or "",
        "title": decode_entities(raw.get("title") or ""),
        "publication_year": raw.get("publication_year"),
        "publication_date": raw.get("publication_date") or "",
        "type": raw.get("type") or "",
        "venue": decode_entities(work_venue(raw)),
        "arxiv_ids": ",".join(arxiv_ids_from_raw(raw)),
        "authorships": authorships,
    }


def arxiv_ids_from_raw(raw):
    """Return normalized arXiv IDs found in an OpenAlex work's locations."""
    found = set()
    for location in raw.get("locations") or []:
        location = location or {}
        for value in (
            location.get("landing_page_url") or "",
            location.get("doi") or "",
            (location.get("source") or {}).get("display_name") or "",
        ):
            text = str(value)
            match = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", text, re.I)
            if not match:
                match = re.search(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", text, re.I)
            if match:
                found.add(re.sub(r"v\d+$", "", match.group(1), flags=re.I))
    return sorted(found)


def first_author_name(work):
    """Return the first author display name of a normalised work."""
    if not work.get("authorships"):
        return ""
    ordered = sorted(work["authorships"], key=lambda item: item["position"])
    return ordered[0]["author_name"]


def first_author_id(work):
    """Return the first author OpenAlex ID of a normalised work."""
    if not work.get("authorships"):
        return ""
    ordered = sorted(work["authorships"], key=lambda item: item["position"])
    return ordered[0]["author_id"] or ""
