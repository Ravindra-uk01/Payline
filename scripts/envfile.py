"""Tiny .env reader shared by the scripts (no extra dependency).

Real environment variables always win over the file, so a deploy that sets a
variable is never overridden by a stray local file.
"""

import os
import sys
import urllib.parse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    for key, value in read_env_file(path).items():
        os.environ.setdefault(key, value)


def checked_base_url(value: str) -> str:
    """Return the base URL without a trailing slash, or exit with a clear message."""
    parts = urllib.parse.urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or "<" in value or ">" in value:
        sys.exit(f"Invalid --base-url {value!r}. Use the full address, e.g. https://payline-xxxx.onrender.com "
                 "or http://localhost:8000 (no < > placeholders).")
    return value.strip().rstrip("/")
