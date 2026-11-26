"""Settings from a .env file, for values such as SEC_USER_AGENT that should not be typed into every shell."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(*paths: Path) -> None:
    """Set each KEY=VALUE line of the files (default: ./.env, then the project root's .env) that the environment does not
    already set, so a value exported in the shell always wins. Blank lines and # comments are skipped, a leading `export`
    is allowed, and matching quotes around a value are removed. A missing or unreadable file is skipped."""
    for path in paths or (Path.cwd() / ".env", PROJECT_ROOT / ".env"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().removeprefix("export ").strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)
