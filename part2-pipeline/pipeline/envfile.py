"""Read KEY=value lines from a local `.env` file into the environment.

Small on purpose (no dependency). A variable that is already set in the environment wins over the file, so a
value typed in the terminal always overrides it. The file is never printed, logged or committed (see .gitignore).
"""
import os
from pathlib import Path


def parse(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            values[key] = value
    return values


def load(path=None, environ=None):
    """Load `.env` from the project folder (or `path`). Returns the names it set, never the values."""
    path = Path(path) if path else Path(__file__).resolve().parent.parent / ".env"
    environ = os.environ if environ is None else environ
    if not path.is_file():
        return []
    applied = []
    for key, value in parse(path.read_text(encoding="utf-8-sig")).items():
        if value and not environ.get(key):
            environ[key] = value
            applied.append(key)
    return applied
