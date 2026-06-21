from __future__ import annotations

import os
from pathlib import Path


DEFAULT_FRIDAY_ROOT = Path("C:/FRIDAY OPT")
DEFAULT_ENV_FILE = DEFAULT_FRIDAY_ROOT / ".env"


def load_environment(env_file: Path | str | None = None) -> Path:
    """
    Loads FRIDAY's local .env file without adding a third-party dependency.

    Real environment variables win over values from the file, so temporary
    PowerShell overrides still work.
    """

    selected = Path(
        env_file
        or os.getenv("FRIDAY_ENV_FILE")
        or DEFAULT_ENV_FILE
    )

    if not selected.exists():
        return selected

    for raw_line in selected.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")

        if key and key not in os.environ:
            os.environ[key] = value

    return selected


def env_path(name: str, default: Path | str) -> Path:
    load_environment()
    return Path(os.getenv(name, str(default)))


def env_int(name: str, default: int) -> int:
    load_environment()
    raw_value = os.getenv(name)
    if raw_value is None:
        return default

    try:
        return int(raw_value)
    except ValueError:
        return default
