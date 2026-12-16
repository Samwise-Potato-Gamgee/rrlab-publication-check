"""Check that API keys from .env do not appear in project files."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("OPENALEX_API_KEY", "DEEPSEEK_API_KEY")


def project_files():
    """Yield project files that are not excluded from the search."""
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [name for name in dirnames if name != "envs"]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path == ROOT / ".env":
                continue
            yield path


def find_key_files(keys):
    """Return project files containing any non-empty key."""
    hits = []
    for path in project_files():
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if any(value and value.encode("utf-8") in data for value in keys):
            hits.append(path.relative_to(ROOT).as_posix())
    return sorted(hits)


def main():
    """Load keys from .env and print which files contain them."""
    load_dotenv(ROOT / ".env")
    keys = [os.getenv(name) or "" for name in KEYS]
    hits = find_key_files(keys)
    if hits:
        for name in hits:
            print(name)
    else:
        print("no keys found")


if __name__ == "__main__":
    main()
