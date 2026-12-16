"""Tiny .env reader shared by the scripts (no extra dependency).

Real environment variables always win over the file, so a deploy that sets a
variable is never overridden by a stray local file.
"""

import os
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
